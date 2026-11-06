"""Classify the old-program files that have neither a copy in the current program nor in the E backups, and write the
retention decision used by delete_old_program.py. A file 'needs_backup' unless it is one of:
  * Python bytecode caches (__pycache__/*.pyc) and the pytest cache - regenerated automatically;
  * the old registry.sqlite3, whose content is identical row by row (content SHA-256 given below) to the database in the
    E snapshots and the pre-migration backups of the current program;
  * an older version of a file that exists, newer, at the same path in the current program (tests, .gitignore).

Usage: python scripts/sources/classify_old_program_remainder.py <coverage csv> <out json> <registry content sha256 ok: yes/no>
"""
import csv, json, sys
from collections import Counter

rows = [r for r in csv.DictReader(open(sys.argv[1], encoding='utf-8-sig')) if r['covered'] == 'False']
db_ok = sys.argv[3] == 'yes'
decided = []
for r in rows:
    p = r['relative_path'].replace('/', '\\')
    if p.endswith('.pyc') or p.startswith('.pytest_cache\\'):
        reason = '自动生成的缓存（Python 字节码、pytest 缓存），可重建'
    elif p == 'runtime\\registry\\registry.sqlite3' and db_ok:
        reason = '旧库内容与 E 盘快照及当前程序迁移前备份逐行一致（内容 SHA-256 d89cdb6a…）'
    elif r['status'] == 'modified' and (p.startswith('tests\\') or p == '.gitignore'):
        reason = '旧版本；当前程序同一路径有更新版本'
    else:
        reason = ''
    decided.append({**r, 'no_backup_needed_because': reason})
need = [d for d in decided if not d['no_backup_needed_because']]
out = {'remainder_files': len(rows), 'remainder_bytes': sum(int(r['bytes']) for r in rows), 'needs_backup_files': len(need),
       'needs_backup': [d['relative_path'] for d in need][:50], 'by_reason': Counter(d['no_backup_needed_because'] for d in decided)}
json.dump(out, open(sys.argv[2], 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
with open(sys.argv[2].replace('.json', '.csv'), 'w', newline='', encoding='utf-8-sig') as f:
    w = csv.DictWriter(f, fieldnames=['relative_path', 'bytes', 'status', 'no_backup_needed_because'], extrasaction='ignore')
    w.writeheader()
    w.writerows(decided)
print(json.dumps(out, ensure_ascii=False, indent=1))
