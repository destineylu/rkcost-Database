"""Write the reviewable lists of the consolidation into one folder (CSV, UTF-8 with BOM for Excel).

safe_cleanup_candidates.csv  old-folder files whose identical content (SHA-256) sits at the SAME relative path in the new folder
review_cleanup_candidates.csv old-folder files whose identical content sits elsewhere in the new folder (folder context changes)
cannot_clean.csv             every other file with the reason
candidate_references.csv     every database / ledger reference to a cleanup candidate, and where it resolves after cleanup
reference_locations.csv      reference counts per database table/column or ledger file
plus the scan's files.csv, duplicate_groups.csv, old_only.csv, new_only.csv, same_name_different_content.csv, path_map.csv,
folder_map.csv and summary.json.

Usage: python scripts/sources/export_source_lists.py <scan folder> <references folder> <output folder>
"""
import csv, json, shutil, sys
from collections import Counter
from pathlib import Path


def read(path):
    return list(csv.DictReader(open(path, encoding='utf-8-sig')))


def write(path, rows, fields):
    with open(path, 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        w.writeheader()
        w.writerows(rows)


def main(scan, refs, out):
    out.mkdir(parents=True, exist_ok=True)
    for name in ('files.csv', 'duplicate_groups.csv', 'old_only.csv', 'new_only.csv', 'same_name_different_content.csv', 'path_map.csv',
                 'folder_map.csv', 'summary.json', 'unreadable.csv'):
        shutil.copy2(scan / name, out / name)
    files = read(scan / 'files.csv')
    mapping = {m['old_relative_path']: m for m in read(scan / 'path_map.csv')}
    safe = [m for m in mapping.values() if m['match'] == 'same_path']
    review = [m for m in mapping.values() if m['match'] != 'same_path']
    fields = ['old_relative_path', 'new_relative_path', 'sha256', 'bytes', 'kind', 'match']
    write(out / 'safe_cleanup_candidates.csv', safe, fields)
    write(out / 'review_cleanup_candidates.csv', review, fields)
    cannot = []
    for r in files:
        if r['side'] == 'new':
            reason = '新目录文件：作为保留原件' if r['fingerprint'] != 'computed-differs-from-saved' else '新目录文件：内容与入库指纹不一致（入库后被修改），需人工核对'
        elif r['relative_path'] in mapping:
            continue
        elif r['copies'] != '1':
            reason = '旧目录独有内容（旧目录内有多份相同副本，均未在新目录出现）：保留'
        else:
            reason = '旧目录独有资料：新目录没有相同内容，必须保留'
        cannot.append({**r, 'reason': reason})
    write(out / 'cannot_clean.csv', cannot, ['side', 'relative_path', 'kind', 'bytes', 'sha256', 'reason'])
    candidates = {m.casefold(): v for m, v in mapping.items()}
    locations = Counter()
    rows = []
    for r in read(refs / 'references.csv'):
        locations[(r['source'], r['table_or_file'], r['column'], r['side'])] += 1
        if r['side'] == 'old' and r['relative_path'].casefold() in candidates:
            m = candidates[r['relative_path'].casefold()]
            rows.append({**r, 'resolves_to_after_cleanup': '融科/融科2025-2026合同成本/' + m['new_relative_path'],
                         'how': '兼容映射（存储路径不改写）', 'candidate_class': 'safe' if m['match'] == 'same_path' else 'review'})
    write(out / 'candidate_references.csv', rows, ['source', 'table_or_file', 'column', 'rowid', 'relative_path', 'sha256', 'resolves_to_after_cleanup',
                                                    'how', 'candidate_class'])
    write(out / 'reference_locations.csv', [{'source': k[0], 'table_or_file': k[1], 'column': k[2], 'side': k[3], 'references': n}
                                            for k, n in locations.most_common()], ['source', 'table_or_file', 'column', 'side', 'references'])
    total = lambda items: {'files': len(items), 'bytes': sum(int(i['bytes']) for i in items)}
    summary = {'safe_cleanup': total(safe), 'review_cleanup': total(review),
               'cannot_clean_old': total([c for c in cannot if c['side'] == 'old']), 'kept_new': total([c for c in cannot if c['side'] == 'new']),
               'candidate_references': len(rows), 'candidate_references_by_class': Counter(r['candidate_class'] for r in rows)}
    (out / 'export_summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
