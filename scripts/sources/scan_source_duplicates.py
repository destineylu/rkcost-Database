"""Read-only scan of the two original folders: sizes, types, SHA-256 duplicates, same-name conflicts and unique files.

Reuses the saved fingerprints (runtime/registry/data-completion/source-inventory.json) when a file's size and
modification time are unchanged; any other file is hashed. Nothing is parsed, moved or written in the folders.

Usage: python scripts/sources/scan_source_duplicates.py <output folder>
Writes files.csv (every file), duplicate_groups.csv, old_only.csv, new_only.csv, same_name_different_content.csv,
unreadable.csv and summary.json.
"""
import csv, hashlib, json, os, sys
from collections import Counter, defaultdict
from pathlib import Path, PureWindowsPath

ROOT = Path(__file__).resolve().parents[2]
SOURCE_HOME = ROOT / '融科'
OLD, NEW = SOURCE_HOME / '融科', SOURCE_HOME / '融科2025-2026合同成本'
LEGACY = r'D:\程序\database\融科'
KINDS = {'.pdf': 'PDF', '.doc': 'Word', '.docx': 'Word', '.xls': 'Excel', '.xlsx': 'Excel', '.xlsm': 'Excel', '.dwg': 'CAD', '.dxf': 'CAD',
         '.jpg': '图片', '.jpeg': '图片', '.png': '图片', '.bmp': '图片', '.tif': '图片', '.tiff': '图片', '.gif': '图片',
         '.zip': '压缩包', '.rar': '压缩包', '.7z': '压缩包'}


def saved_fingerprints():
    found = {}
    inventory = ROOT / 'runtime/registry/data-completion/source-inventory.json'
    for r in json.loads(inventory.read_text(encoding='utf-8')):
        path = r['path']
        if path.casefold().startswith(LEGACY.casefold() + '\\'):
            path = str(SOURCE_HOME.joinpath(*PureWindowsPath(path[len(LEGACY) + 1:]).parts))
        found[path.casefold()] = r
    return found


def sha256(path):
    with open(path, 'rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def main(out):
    out.mkdir(parents=True, exist_ok=True)
    saved = saved_fingerprints()
    rows, unreadable = [], []
    reused = hashed = 0
    for side, base in (('old', OLD), ('new', NEW)):
        for dirpath, _, names in os.walk(base):
            for name in names:
                path = Path(dirpath) / name
                rel = path.relative_to(base).as_posix()
                try:
                    if path.is_symlink():
                        raise OSError('symbolic link')
                    stat = path.stat()
                    s = saved.get(str(path).casefold())
                    if s and s['bytes'] == stat.st_size and s['mtime_ns'] == stat.st_mtime_ns:
                        digest, source = s['sha256'], 'saved'
                        reused += 1
                    else:
                        digest, source = sha256(path), 'computed'
                        hashed += 1
                        if s and s['bytes'] == stat.st_size and s['sha256'] != digest:
                            source = 'computed-differs-from-saved'
                except OSError as exc:
                    unreadable.append({'side': side, 'relative_path': rel, 'error': type(exc).__name__ + ': ' + str(exc)[:120]})
                    continue
                suffix = path.suffix.lower()
                rows.append({'side': side, 'relative_path': rel, 'name': name, 'bytes': stat.st_size, 'sha256': digest, 'kind': KINDS.get(suffix, '其他'),
                             'suffix': suffix, 'fingerprint': source, 'mtime_ns': stat.st_mtime_ns})
    by_sha = defaultdict(list)
    for r in rows:
        by_sha[r['sha256']].append(r)
    sides = {sha: {r['side'] for r in items} for sha, items in by_sha.items()}
    for r in rows:
        r['copies'] = len(by_sha[r['sha256']])
        r['content_in_new'] = 'new' in sides[r['sha256']]
        r['content_in_old'] = 'old' in sides[r['sha256']]
    fields = ['side', 'relative_path', 'name', 'kind', 'suffix', 'bytes', 'sha256', 'fingerprint', 'copies', 'content_in_new', 'content_in_old', 'mtime_ns']
    write(out / 'files.csv', rows, fields)
    groups = []
    for sha, items in by_sha.items():
        if len(items) > 1:
            for r in items:
                groups.append({'sha256': sha, 'copies': len(items), 'bytes': r['bytes'], 'side': r['side'], 'relative_path': r['relative_path'],
                               'same_relative_path_in_other_side': any(o['relative_path'] == r['relative_path'] and o['side'] != r['side'] for o in items)})
    write(out / 'duplicate_groups.csv', sorted(groups, key=lambda g: (-g['bytes'], g['sha256'], g['side'], g['relative_path'])),
          ['sha256', 'copies', 'bytes', 'side', 'relative_path', 'same_relative_path_in_other_side'])
    write(out / 'old_only.csv', [r for r in rows if r['side'] == 'old' and not r['content_in_new']], fields)
    write(out / 'new_only.csv', [r for r in rows if r['side'] == 'new' and not r['content_in_old']], fields)
    by_name = defaultdict(list)
    for r in rows:
        by_name[r['name'].casefold()].append(r)
    conflicts = [r for items in by_name.values() if len({i['sha256'] for i in items}) > 1 for r in items]
    write(out / 'same_name_different_content.csv', sorted(conflicts, key=lambda r: (r['name'].casefold(), r['side'], r['relative_path'])), fields)
    write(out / 'unreadable.csv', unreadable, ['side', 'relative_path', 'error'])

    def total(items):
        items = list(items)
        return {'files': len(items), 'bytes': sum(r['bytes'] for r in items)}
    summary = {'old': total(r for r in rows if r['side'] == 'old'), 'new': total(r for r in rows if r['side'] == 'new'),
               'distinct_contents': len(by_sha), 'fingerprints_reused': reused, 'fingerprints_computed': hashed,
               'fingerprint_differs_from_saved': sum(r['fingerprint'] == 'computed-differs-from-saved' for r in rows),
               'unreadable': len(unreadable),
               'old_with_same_content_in_new': total(r for r in rows if r['side'] == 'old' and r['content_in_new']),
               'old_only': total(r for r in rows if r['side'] == 'old' and not r['content_in_new']),
               'new_only': total(r for r in rows if r['side'] == 'new' and not r['content_in_old']),
               'duplicate_groups': sum(1 for items in by_sha.values() if len(items) > 1),
               'redundant_copies': total(r for items in by_sha.values() for r in items[1:]),
               'duplicates_inside_old': sum(1 for items in by_sha.values() if sum(i['side'] == 'old' for i in items) > 1),
               'duplicates_inside_new': sum(1 for items in by_sha.values() if sum(i['side'] == 'new' for i in items) > 1),
               'old_same_path_same_content_in_new': sum(1 for r in rows if r['side'] == 'old' and any(o['side'] == 'new' and o['relative_path'] == r['relative_path'] for o in by_sha[r['sha256']])),
               'same_name_different_content_files': len(conflicts),
               'empty_files': sum(1 for r in rows if r['bytes'] == 0),
               'by_kind': {side: {k: total(r for r in rows if r['side'] == side and r['kind'] == k) for k in sorted({r['kind'] for r in rows})} for side in ('old', 'new')}}
    (out / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False, indent=1))


def write(path, rows, fields):
    with open(path, 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        w.writeheader()
        w.writerows(rows)


if __name__ == '__main__':
    main(Path(sys.argv[1]))
