"""Read-only inventory of a directory tree: every file with size, link count, file id and modification time.

Never follows junctions or symbolic links (they are listed as such). Writes <out>.csv and prints totals per top-level
folder, counting each physical file once (by file id) so hard links are not counted twice.

Usage: python scripts/sources/inventory_tree.py <root> <out.csv>
"""
import csv, json, os, stat, sys
from collections import defaultdict
from pathlib import Path


def walk(root):
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError as exc:
            yield ('error', current, None, str(exc)[:120])
            continue
        for e in entries:
            try:
                st = os.stat(e.path, follow_symlinks=False)   # DirEntry.stat has no link count or file id on Windows
            except OSError as exc:
                yield ('error', e.path, None, str(exc)[:120])
                continue
            reparse = bool(getattr(st, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
            if reparse or e.is_symlink():
                yield ('link', e.path, st, os.readlink(e.path) if e.is_symlink() else 'reparse point')
            elif e.is_dir(follow_symlinks=False):
                stack.append(e.path)
            else:
                yield ('file', e.path, st, '')


def main(root, out):
    root = os.path.normpath(root)
    totals = defaultdict(lambda: {'files': 0, 'bytes': 0, 'unique_bytes': 0})
    seen = set()
    special = []
    with open(out, 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.writer(f)
        w.writerow(['relative_path', 'bytes', 'nlink', 'file_id', 'mtime_ns', 'read_only'])
        for kind, path, st, note in walk(str(root)):
            rel = path[len(str(root)):].lstrip("\/")   # not relpath: a file named NUL confuses it
            if kind != 'file':
                special.append((kind, rel, note))
                continue
            top = rel.split(os.sep, 1)[0] if os.sep in rel else '(root files)'
            fid = (st.st_dev, st.st_ino)
            totals[top]['files'] += 1
            totals[top]['bytes'] += st.st_size
            if fid not in seen:
                seen.add(fid)
                totals[top]['unique_bytes'] += st.st_size
            w.writerow([rel, st.st_size, st.st_nlink, f'{st.st_dev}:{st.st_ino}', st.st_mtime_ns, not st.st_mode & stat.S_IWRITE])
    summary = {'root': str(root), 'files': sum(t['files'] for t in totals.values()), 'bytes': sum(t['bytes'] for t in totals.values()),
               'unique_bytes': sum(t['unique_bytes'] for t in totals.values()), 'links_and_errors': special[:50], 'links_and_errors_n': len(special),
               'by_top': dict(sorted(totals.items(), key=lambda kv: -kv[1]['bytes']))}
    Path(str(out) + '.summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps({k: v for k, v in summary.items() if k != 'by_top'}, ensure_ascii=False, indent=1))
    for k, v in list(summary['by_top'].items())[:25]:
        print(f"{v['bytes'] / 1e9:8.2f} GB {v['files']:8d} files  {k}")


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
