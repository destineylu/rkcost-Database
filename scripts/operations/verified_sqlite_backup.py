"""Back up a SQLite database through the online backup API (source opened read-only) and prove the copy is identical:
integrity_check, and a SHA256 over every table's rows in rowid order must match the source.

Usage: python scripts/operations/verified_sqlite_backup.py <source.sqlite3> <new-backup.sqlite3>
Writes <new-backup>.manifest.json; refuses to overwrite an existing file."""
import hashlib, json, sqlite3, sys
from pathlib import Path


def content_digest(path):
    db = sqlite3.connect(f'file:{Path(path).as_posix()}?mode=ro', uri=True)
    h = hashlib.sha256()
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    schema = [r[0] for r in db.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type, name")]
    h.update(json.dumps(schema, ensure_ascii=False).encode('utf8'))
    rows = 0
    for t in tables:
        h.update(t.encode('utf8'))
        for row in db.execute(f'SELECT * FROM "{t}" ORDER BY rowid' if t != 'django_session' else f'SELECT * FROM "{t}" ORDER BY session_key'):
            h.update(repr(row).encode('utf8'))
            rows += 1
    integrity = db.execute('PRAGMA integrity_check').fetchone()[0]
    db.close()
    return h.hexdigest(), rows, integrity


def file_sha(path):
    with open(path, 'rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


if __name__ == "__main__":
    source, target = Path(sys.argv[1]), Path(sys.argv[2])
    assert not target.exists(), f'{target} exists; refusing to overwrite'
    target.parent.mkdir(parents=True, exist_ok=True)
    before = content_digest(source)
    src = sqlite3.connect(f'file:{source.as_posix()}?mode=ro', uri=True)
    dst = sqlite3.connect(target)
    src.backup(dst)
    dst.close(); src.close()
    after_source = content_digest(source)
    copy = content_digest(target)
    report = {'source': str(source), 'target': str(target), 'source_content_sha256': before[0], 'copy_content_sha256': copy[0],
              'rows': copy[1], 'copy_integrity': copy[2], 'source_unchanged_during_backup': before == after_source,
              'identical': before[0] == copy[0] and before[1] == copy[1], 'copy_file_sha256': file_sha(target), 'copy_bytes': target.stat().st_size}
    Path(str(target) + '.manifest.json').write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding='utf8')
    print(json.dumps(report, ensure_ascii=False, indent=1))
