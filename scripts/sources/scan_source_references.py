"""Read-only inventory of every reference to an original file under 融科 in the databases and runtime ledgers.

Scans every text column of every table (JSON included) of the given SQLite databases, and every .json/.jsonl/.csv
ledger under the given folders, for paths into 融科 (the legacy D:\\程序\\database\\融科 prefix, this project's
own <project>\\融科, or a relative '融科/...' path). Each reference is resolved to the folder side and relative path.

Usage: python scripts/sources/scan_source_references.py <scan folder from scan_source_duplicates.py> <output folder>
           --db name=path ... --ledger name=folder ...
Writes references.csv (one row per table/column/row/path), reference_summary.json.
"""
import argparse, csv, json, re, sqlite3
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# A path into 融科 as stored: absolute with either project prefix, any slash style (JSON doubles backslashes), or relative.
PATH = re.compile(r'融科(?:\\\\|\\|/)+(融科2025-2026合同成本|融科|框架协议)(?:\\\\|\\|/)+')
KNOWN = {}   # side -> {first segment (casefolded): [known relative paths, longest first]}
SIDE = {'融科': 'old', '融科2025-2026合同成本': 'new', '框架协议': 'framework'}


def references_in(text):
    for m in PATH.finditer(text):
        side = SIDE[m.group(1)]
        rest = re.sub(r'(\\\\|\\|/)+', '/', text[m.end():m.end() + 400])
        folded = rest.casefold()
        first = re.split(r'[/"\r\n\t]', folded, maxsplit=1)[0]
        best = next((k for k in KNOWN.get(side, {}).get(first, ()) if folded.startswith(k)
                     and (len(folded) == len(k) or not (folded[len(k)].isalnum() or folded[len(k)] in '._-（）()'))), None)
        if best is not None:
            yield side, rest[:len(best)]
        else:
            yield side, re.split(r'["\r\n\t]', rest, 1)[0][:160] + '?'   # not a known file or folder


def scan_db(name, path, emit):
    db = sqlite3.connect(f'file:{Path(path).as_posix()}?mode=ro', uri=True)
    for rowid, root, rel in db.execute('SELECT rowid, original_root, relative_path FROM core_nativeexcelsource'):
        for side, found in references_in(root.rstrip('\\/') + '\\' + rel):
            emit(name, 'core_nativeexcelsource', 'original_root+relative_path', rowid, side, found)
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    for table in tables:
        cols = [r[1] for r in db.execute(f'PRAGMA table_info("{table}")') if (r[2] or '').upper() in ('TEXT', 'VARCHAR', '') or 'CHAR' in (r[2] or '').upper()]
        for col in cols:
            escaped = '%\\u878d\\u79d1%'   # JSONField stores 融科 as \u878d\u79d1
            for rowid, value in db.execute(f'SELECT rowid, "{col}" FROM "{table}" WHERE "{col}" LIKE \'%融科%\' OR "{col}" LIKE ?', (escaped,)):
                text = str(value)
                if '\\u' in text:
                    try:
                        text = json.dumps(json.loads(text), ensure_ascii=False)
                    except ValueError:
                        pass
                for side, rel in references_in(text):
                    emit(name, table, col, rowid, side, rel)


def scan_ledgers(name, folder, emit):
    for path in Path(folder).rglob('*'):
        if path.suffix.lower() not in ('.json', '.jsonl', '.csv') or not path.is_file() or path.stat().st_size > 300 * 1024 * 1024:
            continue
        try:
            text = path.read_text(encoding='utf-8-sig', errors='replace')
        except OSError:
            continue
        if '融科' not in text:
            continue
        for side, rel in references_in(text):
            emit(name, str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path), '', 0, side, rel)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('scan', type=Path)
    ap.add_argument('out', type=Path)
    ap.add_argument('--db', action='append', default=[])
    ap.add_argument('--ledger', action='append', default=[])
    args = ap.parse_args()
    files = {}
    with open(args.scan / 'files.csv', encoding='utf-8-sig') as f:
        for r in csv.DictReader(f):
            files[(r['side'], r['relative_path'].casefold())] = r
    for (side, rel) in files:
        parts = rel.split('/')
        for i in range(1, len(parts) + 1):
            KNOWN.setdefault(side, {}).setdefault(parts[0], set()).add('/'.join(parts[:i]))
    for side in KNOWN:
        for first in KNOWN[side]:
            KNOWN[side][first] = sorted(KNOWN[side][first], key=len, reverse=True)
    candidates = set()
    if (args.scan / 'cleanup_candidates.csv').exists():
        with open(args.scan / 'cleanup_candidates.csv', encoding='utf-8-sig') as f:
            candidates = {r['relative_path'].casefold() for r in csv.DictReader(f)}
    rows = []
    seen = set()

    def emit(source, table, col, rowid, side, rel):
        key = (source, table, col, rowid, side, rel)
        if key in seen:
            return
        seen.add(key)
        f = files.get((side, rel.casefold()))
        kind = 'file' if f else ('framework' if side == 'framework' else 'missing' if rel.endswith('?') else 'folder')
        rows.append({'source': source, 'table_or_file': table, 'column': col, 'rowid': rowid, 'side': side, 'relative_path': rel, 'target': kind,
                     'sha256': f['sha256'] if f else '', 'content_in_new': f['content_in_new'] if f else '',
                     'cleanup_candidate': side == 'old' and rel.casefold() in candidates})

    for item in args.db:
        name, path = item.split('=', 1)
        scan_db(name, path, emit)
    for item in args.ledger:
        name, folder = item.split('=', 1)
        scan_ledgers(name, folder, emit)
    args.out.mkdir(parents=True, exist_ok=True)
    fields = ['source', 'table_or_file', 'column', 'rowid', 'side', 'relative_path', 'target', 'sha256', 'content_in_new', 'cleanup_candidate']
    with open(args.out / 'references.csv', 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    summary = {'references': len(rows), 'by_source_side': Counter(f"{r['source']}:{r['side']}" for r in rows),
               'by_target': Counter(r['target'] for r in rows),
               'old_side_file_refs': sum(r['side'] == 'old' and r['target'] == 'file' for r in rows),
               'distinct_old_files_referenced': len({r['relative_path'].casefold() for r in rows if r['side'] == 'old' and r['target'] == 'file'}),
               'refs_to_cleanup_candidates': sum(r['cleanup_candidate'] for r in rows),
               'distinct_candidates_referenced': len({r['relative_path'].casefold() for r in rows if r['cleanup_candidate']}),
               'by_location': Counter(f"{r['source']}:{r['table_or_file']}.{r['column']}" for r in rows if r['side'] == 'old').most_common(60),
               'missing_examples': [(r['source'], r['table_or_file'], r['relative_path'][:100]) for r in rows if r['target'] == 'missing'][:15]}
    (args.out / 'reference_summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps({k: v for k, v in summary.items() if k != 'by_location'}, ensure_ascii=False, indent=1))
    print('\n'.join(f'{n:7d}  {k}' for k, n in summary['by_location']))


if __name__ == '__main__':
    main()
