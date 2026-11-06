"""Read-only content comparison of the old program tree with the current one (inventories from inventory_tree.py).

A file of the old tree is 'same_path' (identical content at the same relative path), 'same_content_elsewhere'
(identical content somewhere else in the current tree), 'modified' (same path, different content) or 'unique'.
Only files whose size occurs in the current tree are hashed; a size that does not occur cannot be the same content.

Usage: python scripts/sources/compare_trees.py <old root> <old.csv> <new root> <new.csv> <out folder>
"""
import csv, hashlib, json, os, sys
from collections import Counter, defaultdict
from pathlib import Path


def sha(path):
    with open(path, 'rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def main(old_root, old_csv, new_root, new_csv, out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    old = list(csv.DictReader(open(old_csv, encoding='utf-8-sig')))
    new = list(csv.DictReader(open(new_csv, encoding='utf-8-sig')))
    new_by_size = defaultdict(list)
    new_by_path = {}
    for r in new:
        new_by_size[r['bytes']].append(r)
        new_by_path[r['relative_path'].casefold()] = r
    cache = {}

    def digest(root, rel):
        key = (root, rel)
        if key not in cache:
            try:
                cache[key] = sha(os.path.join(root, rel))
            except OSError as exc:
                cache[key] = 'unreadable:' + type(exc).__name__
        return cache[key]

    results = []
    for i, r in enumerate(old):
        size, rel = r['bytes'], r['relative_path']
        twin = new_by_path.get(rel.casefold())
        status, match = 'unique', ''
        candidates = new_by_size.get(size, [])
        if candidates:
            h = digest(old_root, rel)
            if twin is not None and twin['bytes'] == size and digest(new_root, twin['relative_path']) == h:
                status, match = 'same_path', twin['relative_path']
            else:
                for c in candidates:
                    if digest(new_root, c['relative_path']) == h:
                        status, match = 'same_content_elsewhere', c['relative_path']
                        break
        if status == 'unique' and twin is not None:
            status = 'modified'
            match = twin['relative_path']
        results.append({'relative_path': rel, 'bytes': int(size), 'status': status, 'current_copy': match,
                        'sha256': cache.get((old_root, rel), '')})
        if i % 5000 == 0:
            print(json.dumps({'processed': i, 'of': len(old)}), flush=True)
    with open(out / 'old_vs_current.csv', 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=['relative_path', 'bytes', 'status', 'current_copy', 'sha256'])
        w.writeheader()
        w.writerows(results)
    by = defaultdict(lambda: Counter())
    for r in results:
        parts = r['relative_path'].split('\\')
        area = '\\'.join(parts[:2]) if len(parts) > 2 else parts[0]
        by[area][r['status'] + '_files'] += 1
        by[area][r['status'] + '_bytes'] += r['bytes']
    totals = Counter()
    for r in results:
        totals[r['status'] + '_files'] += 1
        totals[r['status'] + '_bytes'] += r['bytes']
    summary = {'totals': totals, 'by_area': {k: dict(v) for k, v in sorted(by.items(), key=lambda kv: -sum(x for n, x in kv[1].items() if n.endswith('_bytes')))}}
    (out / 'old_vs_current_summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps(totals, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main(*sys.argv[1:6])
