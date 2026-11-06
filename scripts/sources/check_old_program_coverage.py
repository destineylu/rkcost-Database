"""Read-only: is every file of the old program that the current program does not hold covered by a verified copy on E?

Uses the comparison from compare_trees.py. For each old file with status 'unique' or 'modified' the SHA-256 is taken
from the retirement manifest when size and mtime are unchanged, otherwise computed. A file is covered when its content
is in E:\\RongkeBackups-database\\retirement-20261030\\unique-files (same relative path, checked by SHA-256 on disk for
a sample and by manifest for all) or in a content-addressed object of either backup store (objects/<2>/<sha>).

Usage: python scripts/sources/check_old_program_coverage.py <compare folder> <old root> <out folder>
"""
import csv, hashlib, json, os, random, sys
from collections import Counter, defaultdict
from pathlib import Path

E_OLD = Path(r'E:\RongkeBackups-database')
E_NEW = Path(r'E:\RongkeBackups-cost-database')
UNIQUE = E_OLD / 'retirement-20261030'


def sha(path):
    with open(path, 'rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def main(compare, old_root, out):
    out = Path(out)
    rows = [r for r in csv.DictReader(open(Path(compare) / 'old_vs_current.csv', encoding='utf-8-sig')) if r['status'] in ('unique', 'modified')]
    manifest = {x['rel'].replace('/', '\\').casefold(): x for x in json.load(open(UNIQUE / 'unique-files-manifest.json', encoding='utf8'))}
    objects = {}
    for store in (E_OLD, E_NEW):
        for sub in (store / 'objects').iterdir():
            for f in sub.iterdir():
                objects[f.name] = f
    result = []
    for r in rows:
        rel = r['relative_path']
        p = Path(old_root) / rel
        st = os.stat(p)
        m = manifest.get(rel.casefold())
        if r['sha256']:
            digest, how = r['sha256'], 'computed'
        elif m and m['bytes'] == st.st_size and int(m['mtime']) == int(st.st_mtime):
            digest, how = m['sha256'], 'retirement manifest'
        else:
            digest, how = sha(p), 'computed'
        in_unique = bool(m) and m['sha256'] == digest
        in_objects = digest in objects
        result.append({'relative_path': rel, 'bytes': st.st_size, 'status': r['status'], 'sha256': digest, 'sha_source': how,
                       'in_retirement_unique_files': in_unique, 'in_backup_objects': in_objects, 'covered': in_unique or in_objects})
    # Spot-check the retirement copies on disk against their SHA-256.
    random.seed(1106)
    sample = random.sample([r for r in result if r['in_retirement_unique_files']], min(300, sum(r['in_retirement_unique_files'] for r in result)))
    bad = [r['relative_path'] for r in sample if sha(UNIQUE / 'unique-files' / r['relative_path']) != r['sha256']]
    fields = list(result[0]) if result else ['relative_path']
    with open(out / 'old_only_coverage.csv', 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(result)
    by = defaultdict(Counter)
    for r in result:
        parts = r['relative_path'].split('\\')
        area = '\\'.join(parts[:2]) if len(parts) > 2 else parts[0]
        by[area]['files'] += 1
        by[area]['bytes'] += r['bytes']
        by[area]['not_covered_files'] += not r['covered']
        by[area]['not_covered_bytes'] += 0 if r['covered'] else r['bytes']
    summary = {'old_only_files': len(result), 'old_only_bytes': sum(r['bytes'] for r in result),
               'covered_files': sum(r['covered'] for r in result), 'not_covered_files': sum(not r['covered'] for r in result),
               'not_covered_bytes': sum(r['bytes'] for r in result if not r['covered']),
               'sample_retirement_copies_checked': len(sample), 'sample_mismatches': bad[:20],
               'by_area': {k: dict(v) for k, v in sorted(by.items(), key=lambda kv: -kv[1]['bytes'])}}
    (out / 'old_only_coverage_summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps({k: v for k, v in summary.items() if k != 'by_area'}, ensure_ascii=False, indent=1))
    for k, v in list(summary['by_area'].items())[:30]:
        print(f"{v['bytes'] / 1e9:7.2f} GB {v['files']:6d} files, not covered {v['not_covered_files']:6d} ({v['not_covered_bytes'] / 1e9:.2f} GB)  {k}")


if __name__ == '__main__':
    main(*sys.argv[1:4])
