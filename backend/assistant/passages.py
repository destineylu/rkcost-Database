"""Full-text passage index over the original documents: Word, Excel and the PDF text layer.

Before this index the assistant could only find an original by its file name and then read it
page by page; a clause such as 质保金比例 or 付款方式 was out of reach unless the model guessed the
file. Each document is cut into passages that keep their location (Word character offset, PDF
page, Excel sheet and row), so a hit can be cited and read further with read_file.

Like analysis-vectors this is a disposable cache: it holds document text and locations only,
never prices, approvals or grants, and can be deleted and rebuilt at any time. Who may see a
passage is decided when searching, from the asking user's file ledger, so a revoked grant takes
effect at once. Files are keyed by content hash: duplicate copies are read once, and an edited
file is read again on the next build.

Chinese has no spaces, so the text is indexed as overlapping character pairs (bigrams) and a
search term becomes a phrase of its pairs: BM25 ranking with substring-exact matching. The file
name and folder are indexed with every passage, so "望京 质保金" finds the clause in that
project's contract even though the page never repeats the project name.
"""
import hashlib
import re
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

from django.conf import settings

SCHEMA = 'passages-v3'
NAMES_SEP = '|'  # between the paths of one content's copies (never part of a Windows path)
LOCK = threading.RLock()
SUFFIXES = ('.docx', '.doc', '.pdf', '.xlsx', '.xlsm', '.xls')
PASSAGE_CHARS = 600
OVERLAP_CHARS = 100
MAX_FILE_BYTES = 60 * 1024 * 1024
MAX_SHEET_ROWS = 4000
MAX_PDF_PAGES = 400
CJK = re.compile(r'[㐀-鿿豈-﫿]+|[A-Za-z]+|\d+(?:\.\d+)?')


def index_path():
    root = Path(getattr(settings, 'PASSAGE_INDEX_DIR', None) or Path(settings.WORKBENCH_ROOT) / 'passage-index')
    root.mkdir(parents=True, exist_ok=True)
    return root / 'passages.sqlite3'


def grams(text):
    """Space-separated index tokens: CJK character pairs, lower-cased latin words, numbers."""
    out = []
    for run in CJK.findall(str(text or '')):
        if '㐀' <= run[0] <= '﫿':
            out += [run] if len(run) == 1 else [run[i:i + 2] for i in range(len(run) - 1)]
        else:
            out.append(run.lower())
    return ' '.join(out)


def term_query(term):
    """One search term as an FTS5 phrase; None when it has nothing searchable."""
    tokens = grams(term).split()
    if not tokens:
        return None
    return '"' + ' '.join(t.replace('"', '') for t in tokens) + '"'


def connect(path=None):
    db = sqlite3.connect(path or index_path(), timeout=30)
    db.executescript('''
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS files (sha TEXT PRIMARY KEY, path TEXT NOT NULL, suffix TEXT, size INTEGER,
            status TEXT, chars INTEGER DEFAULT 0, passages INTEGER DEFAULT 0, seconds REAL, indexed_at REAL,
            heads TEXT NOT NULL DEFAULT '', mtime_ns INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS passages (id INTEGER PRIMARY KEY, sha TEXT NOT NULL, loc TEXT, sheet TEXT,
            start INTEGER, text TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS passages_sha ON passages(sha);
        CREATE VIRTUAL TABLE IF NOT EXISTS passage_terms USING fts5(body, head, content='', contentless_delete=1,
            tokenize='unicode61', columnsize=1);
    ''')
    return db


def allowed_paths(rows):
    """Content hash -> path to show, for the ledger rows a user may see (no disk access)."""
    allowed = {}
    for row in rows:
        if row.get('sha256') and row.get('suffix') in SUFFIXES:
            allowed.setdefault(row['sha256'], row['display_path'])
    return allowed


def permitted_paths(actor, rows, actions):
    """allowed_paths for the ledger rows on which the actor holds every one of `actions`.

    With document permissions on (backend/workbench/document_access.py) each file is checked by
    path AND content hash, so a grant on one project's copy never opens another project's copy.
    Without them, the ledger rows are already the legacy SourceGrant scope.
    """
    from backend.workbench import document_access as access
    if not access.enabled():
        return allowed_paths(rows)
    policy = access.Policy(actor)
    if policy.admin:
        return allowed_paths(rows)
    if not policy.user:
        return {}
    pairs = {(access.canonical_path(o.original_path), o.asset.sha256) for o in policy.occurrences(actions[0])
             if all(policy.allows(action, o) for action in actions[1:])}
    return allowed_paths([r for r in rows if (access.canonical_path(r['path']), r.get('sha256')) in pairs])


def has_phrase(term, *texts):
    """The term's characters appear consecutively in one of the texts, the way FTS matched them."""
    wanted = ' ' + grams(term) + ' '
    return wanted.strip() != '' and any(wanted in ' ' + grams(text) + ' ' for text in texts)


# --- reading documents -------------------------------------------------------------------------

def units(path):
    """(location label, sheet, start, text) per natural unit, using the assistant's own readers so a
    passage's start is exactly what read_file takes to continue from it."""
    from . import tools
    suffix = path.suffix.lower()
    if suffix in ('.docx', '.doc'):
        text = tools.docx_text(path) if suffix == '.docx' else tools.doc_text(path)
        yield '正文', '', 1, text
    elif suffix == '.pdf':
        import pypdfium2
        document = pypdfium2.PdfDocument(str(path))
        try:
            for index in range(min(len(document), MAX_PDF_PAGES)):
                text = document[index].get_textpage().get_text_range().strip()
                if text:
                    yield f'第 {index + 1} 页', '', index + 1, text
        finally:
            document.close()
    elif suffix == '.xls':
        import xlrd
        book = xlrd.open_workbook(str(path), on_demand=True)
        for sheet in book.sheets():
            rows = []
            for r in range(min(sheet.nrows, MAX_SHEET_ROWS)):
                cells = [str(c.value).strip() for c in sheet.row(r) if str(c.value).strip()]
                if cells:
                    rows.append((r + 1, ' | '.join(cells)))
            yield from sheet_units(sheet.name, rows)
    else:
        import openpyxl
        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            for sheet in book.worksheets:
                rows = []
                for number, values in enumerate(sheet.iter_rows(max_row=MAX_SHEET_ROWS, values_only=True), 1):
                    cells = [str(v).strip() for v in values if v is not None and str(v).strip()]
                    if cells:
                        rows.append((number, ' | '.join(cells)))
                yield from sheet_units(sheet.title, rows)
        finally:
            book.close()


def sheet_units(name, rows):
    """A sheet as row groups of about one passage, each starting at its first row number."""
    group, size = [], 0
    for number, line in rows:
        group.append((number, line))
        size += len(line)
        if size >= PASSAGE_CHARS:
            yield f'工作表 {name} 第 {group[0][0]}-{group[-1][0]} 行', name, group[0][0], '\n'.join(f'{n}: {t}' for n, t in group)
            group, size = [], 0
    if group:
        yield f'工作表 {name} 第 {group[0][0]}-{group[-1][0]} 行', name, group[0][0], '\n'.join(f'{n}: {t}' for n, t in group)


def split(label, sheet, start, text):
    """Running text cut into overlapping passages at line or sentence ends; Word passages carry
    their character offset (read_file's start), pages and row groups keep their own start."""
    if sheet or label.startswith('第 ') or len(text) <= PASSAGE_CHARS + OVERLAP_CHARS:
        yield label, sheet, start, text
        return
    offset = 0
    while offset < len(text):
        end = min(len(text), offset + PASSAGE_CHARS)
        if end < len(text):
            cut = max(text.rfind('\n', offset + PASSAGE_CHARS // 2, end), text.rfind('。', offset + PASSAGE_CHARS // 2, end))
            end = cut + 1 if cut > 0 else end
        piece = text[offset:end]
        yield (f'{label} 第 {start + offset} 字起' if label == '正文' else label), sheet, start + offset, piece
        if end >= len(text):
            break
        offset = max(end - OVERLAP_CHARS, offset + 1)


def head_of(path):
    """What every passage of a file is also found by: its name and the last folders of its path."""
    parts = Path(path).parts
    return ' '.join(parts[-4:])


def names_of(paths):
    """Index text of the names of every copy of one content: the same contract template sits in
    many project folders, and each project's name must find it (search() then shows a user only
    the copy they may see)."""
    return grams(' '.join(head_of(p) for p in paths))


def index_file(db, sha, path, paths=()):
    began = time.monotonic()
    paths = sorted(set(map(str, paths or [path])))
    db.execute('DELETE FROM passage_terms WHERE rowid IN (SELECT id FROM passages WHERE sha=?)', (sha,))
    db.execute('DELETE FROM passages WHERE sha=?', (sha,))
    status, chars, count = 'ok', 0, 0
    try:
        # Never index bytes under a different recorded asset hash: a changed or
        # substituted original must not be presented as a verified contract.
        if path.suffix.lower() in ('.xlsx', '.xlsm', '.xls') and path.stat().st_size > MAX_FILE_BYTES:
            status = 'too_large'
        else:
            digest = hashlib.sha256()
            with path.open('rb') as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b''):
                    digest.update(chunk)
            if digest.hexdigest() != sha:
                status = 'hash_mismatch'
            else:
                head = names_of(paths)
                for unit in units(path):
                    for label, sheet, start, text in split(*unit):
                        text = text.strip()
                        if not text:
                            continue
                        cursor = db.execute('INSERT INTO passages (sha, loc, sheet, start, text) VALUES (?,?,?,?,?)',
                                            (sha, label, sheet, start, text))
                        db.execute('INSERT INTO passage_terms (rowid, body, head) VALUES (?,?,?)', (cursor.lastrowid, grams(text), head))
                        chars += len(text)
                        count += 1
            if not count and status == 'ok':
                status = 'no_text'
    except Exception as exc:  # one unreadable file must not stop the build
        status = 'error:' + type(exc).__name__
    stat = path.stat() if path.exists() else None
    db.execute('''INSERT OR REPLACE INTO files
                  (sha,path,suffix,size,status,chars,passages,seconds,indexed_at,heads,mtime_ns)
                  VALUES (?,?,?,?,?,?,?,?,?,?,?)''',
               (sha, str(path), path.suffix.lower(), stat.st_size if stat else 0, status, chars, count,
                round(time.monotonic() - began, 2), time.time(), NAMES_SEP.join(paths),
                stat.st_mtime_ns if stat else 0))
    return status


def rename(db, sha, paths):
    """A copy appeared or went away: re-index the names only, the text is unchanged."""
    head = names_of(paths)
    for pid, text in db.execute('SELECT id, text FROM passages WHERE sha=?', (sha,)).fetchall():
        db.execute('DELETE FROM passage_terms WHERE rowid=?', (pid,))
        db.execute('INSERT INTO passage_terms (rowid, body, head) VALUES (?,?,?)', (pid, grams(text), head))
    db.execute('UPDATE files SET heads=? WHERE sha=?', (NAMES_SEP.join(paths), sha))


def candidates(rows):
    """Content hash -> (one readable path, every listed path), from file-ledger rows."""
    chosen, names = {}, {}
    for row in rows:
        if row.get('suffix') not in SUFFIXES or Path(row['display_path']).name.startswith('~$'):
            continue  # ~$ files are Office lock files, not documents
        path = Path(row['display_path'] if Path(row['display_path']).exists() else row['path'])
        if not path.exists():
            continue
        sha = row.get('sha256') or hashlib.sha256(str(path).encode()).hexdigest()
        chosen.setdefault(sha, path)
        names.setdefault(sha, set()).add(str(row['display_path']))
    return {sha: (path, sorted(names[sha])) for sha, path in chosen.items()}


def drop_older_layout(path=None):
    """A disposable cache: an index written by an older layout is emptied and read again."""
    target = Path(path or index_path())
    if not target.exists():
        return
    with closing(sqlite3.connect(target, timeout=30)) as db:
        try:
            stored = db.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
        except sqlite3.OperationalError:
            return
        if stored and stored[0] != SCHEMA:
            db.executescript('DROP TABLE IF EXISTS passage_terms; DROP TABLE IF EXISTS passages; '
                             'DROP TABLE IF EXISTS files; DELETE FROM meta;')


def build(rows, *, limit=None, report=None, path=None):
    """Indexes the files of the given ledger rows that are new or changed; returns counts by status."""
    wanted = candidates(rows)
    counts = {}
    # One builder at a time; searches do not take this lock and keep reading (WAL) during a build.
    with LOCK:
        drop_older_layout(path)
    with LOCK, closing(connect(path)) as db:
        db.execute("INSERT OR IGNORE INTO meta VALUES ('schema', ?)", (SCHEMA,))
        done = {sha: (heads, size, mtime_ns, status) for sha, heads, size, mtime_ns, status
                in db.execute('SELECT sha, heads, size, mtime_ns, status FROM files')}
        renamed = 0
        todo = []
        for sha, (file_path, names) in wanted.items():
            old = done.get(sha)
            stat = file_path.stat()
            if old is None or (old[1], old[2]) != (stat.st_size, stat.st_mtime_ns) or old[3] == 'hash_mismatch':
                todo.append((sha, (file_path, names)))
            elif old[0] != NAMES_SEP.join(names):
                rename(db, sha, names)
                renamed += 1
        if limit:
            todo = todo[:limit]
        for number, (sha, (file_path, names)) in enumerate(todo, 1):
            status = index_file(db, sha, file_path, names)
            counts[status.split(':')[0]] = counts.get(status.split(':')[0], 0) + 1
            if number % 25 == 0:
                db.commit()
                if report:
                    report(number, len(todo), counts)
        db.commit()
    counts['already_indexed'] = len(set(done) & set(wanted)) - len([sha for sha, _ in todo if sha in done])
    if renamed:
        counts['renamed'] = renamed
    return counts


# --- searching ---------------------------------------------------------------------------------

def match_expression(q):
    """Terms joined with AND; synonyms (修复/修补…) of a term are OR-ed like the price search does."""
    from backend.ingestion.unified_prices import query_terms, term_variants
    groups = []
    for term in query_terms(q):
        phrases = [p for p in (term_query(v) for v in term_variants(term)) if p]
        if phrases:
            groups.append('(' + ' OR '.join(phrases) + ')')
    return groups


def snippet(text, q, width=160):
    from backend.ingestion.unified_prices import query_terms
    positions = [text.find(t) for t in query_terms(q) if t and text.find(t) >= 0]
    at = min(positions) if positions else 0
    begin = max(0, at - width // 3)
    return ('…' if begin else '') + text[begin:begin + width].replace('\n', ' ') + ('…' if begin + width < len(text) else '')


def wording(text, q):
    """The words around the first match, without spaces: equal for the same clause in two copies
    of a template even when the passages were cut at different places."""
    from backend.ingestion.unified_prices import query_terms
    flat = re.sub(r'\s+', '', text)
    positions = [flat.find(t) for t in query_terms(q) if t and flat.find(t) >= 0]
    at = min(positions) if positions else 0
    return flat[at:at + 50]


def search(q, allowed,*, suffixes=None, limit=10, per_file=2, any_term=False, path=None):
    """Passages matching q in files the caller may see.

    allowed maps content hash -> the path to show (from the user's file ledger). Ranking is BM25
    over passage text (weight 1) and file name/folder (weight 0.5). Returns (hits, info).

    No vector similarity: on 25 typical questions over this corpus, pure embedding search
    (bge-small-zh) returned passages with all the asked words 59 times in the top 5 against 102
    for BM25, and drifted to unrelated contracts (see docs/research/2026-11-12-AnythingLLM借鉴评估.md).
    """
    from backend.ingestion.unified_prices import query_terms, term_variants
    groups = match_expression(q)
    if not groups:
        return [], {'expression': '', 'matched_passages': 0}
    expression = (' OR ' if any_term else ' AND ').join(groups)
    terms = query_terms(q)
    variants = [term_variants(t) for t in terms if grams(t)]
    # Passages whose text has the words come first; a match on the file or folder name alone
    # (the name is indexed with every passage) only fills the remaining places.
    hits, names, per, matched, by_text = [], [], {}, 0, {}
    if not allowed:
        return [], {'expression': expression, 'matched_passages': 0}
    with closing(connect(path)) as db:
        # Scope to authorized content BEFORE ranking/limiting, otherwise 3,000 higher-
        # ranked results from other projects can crowd out every authorized hit.
        # Use a temporary table instead of a large IN(...) list (SQLite parameter limit).
        db.execute('CREATE TEMP TABLE search_authorized_shas(sha TEXT PRIMARY KEY)')
        db.executemany('INSERT OR IGNORE INTO search_authorized_shas VALUES (?)',
                       ((sha,) for sha in allowed))
        rows = db.execute('''SELECT p.id, p.sha, p.loc, p.sheet, p.start, p.text, f.suffix, bm25(passage_terms, 1.0, 0.5) AS rank
                             FROM passage_terms JOIN passages p ON p.id = passage_terms.rowid JOIN files f ON f.sha = p.sha
                             JOIN search_authorized_shas scoped ON scoped.sha = p.sha
                             WHERE passage_terms MATCH ? ORDER BY rank LIMIT 3000''', (expression,))
        for pid, sha, loc, sheet, start, text, suffix, rank in rows:
            if sha not in allowed or (suffixes and suffix not in suffixes):
                continue
            # The same content may exist in multiple project folders. Check each
            # authorized copy's own name independently; an unauthorized folder's
            # name must never create a match or be exposed in the response.
            authorized = allowed[sha]
            paths = [authorized] if isinstance(authorized, str) else list(authorized)
            matching_paths = []
            for own_path in paths:
                own_head = head_of(own_path)
                found = [any(has_phrase(v, text, own_head) for v in group) for group in variants]
                if any(found) if any_term else all(found):
                    matching_paths.append(own_path)
            if not matching_paths:
                continue
            shown_path = matching_paths[0]
            matched += 1
            name_only = not any(has_phrase(v, text) for group in variants for v in group)
            # The same contract template is reused across projects: one hit per wording, with the
            # other files that carry it, so one template cannot fill the whole result list.
            key = None if name_only else wording(text, q)
            same = by_text.get(key) if key else None
            if same is not None:
                if shown_path not in same['same_text_paths'] and shown_path != same['path']:
                    same['same_text_count'] += 1
                    if len(same['same_text_paths']) < 3:
                        same['same_text_paths'].append(shown_path)
                continue
            bucket = names if name_only else hits
            if per.get(sha, 0) >= per_file or len(bucket) >= limit:
                continue
            per[sha] = per.get(sha, 0) + 1
            hit = {'passage': pid, 'sha': sha, 'path': shown_path, 'loc': loc, 'sheet': sheet, 'start': start,
                   'text': text, 'snippet': snippet(text, q), 'score': round(-rank, 3), 'same_text_count': 0, 'same_text_paths': [],
                   'name_only': name_only}
            if key:
                by_text[key] = hit
            bucket.append(hit)
    hits = (hits + names)[:limit]
    return hits, {'expression': expression, 'matched_passages': matched}


def stats(path=None):
    with closing(connect(path)) as db:
        by_status = dict(db.execute("SELECT CASE WHEN status LIKE 'error:%' THEN 'error' ELSE status END, COUNT(*) FROM files GROUP BY 1"))
        passages = db.execute('SELECT COUNT(*), COALESCE(SUM(LENGTH(text)),0) FROM passages').fetchone()
    return {'files': by_status, 'passages': passages[0], 'chars': passages[1]}
