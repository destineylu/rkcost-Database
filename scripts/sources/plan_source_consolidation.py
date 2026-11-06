"""Consolidation plan from the scan (read-only): which old-folder files have the same content (SHA-256) in the new folder.

Rules: content identical in the new folder -> the new-folder file is kept and the old path maps to it; content only in
the old folder -> kept; same name but different content -> both kept; nothing is decided by name, folder or size.

A folder of the old tree that is referenced as a folder (e.g. a contract folder opened from 历史合同) and would be left
empty maps to the same folder in the new tree; if the new tree has no such folder, its files stay (not candidates).

Usage: python scripts/sources/plan_source_consolidation.py <scan folder> [<references folder>]
Writes path_map.csv / path_map.json (old relative path -> kept new relative path, SHA-256) and cleanup_candidates.csv.
"""
import csv, json, sys
from collections import defaultdict
from pathlib import Path, PurePosixPath


def main(scan):
    rows = list(csv.DictReader(open(scan / 'files.csv', encoding='utf-8-sig')))
    new_by_sha = defaultdict(list)
    for r in rows:
        if r['side'] == 'new':
            new_by_sha[r['sha256']].append(r)
    mapping = []
    for r in rows:
        if r['side'] != 'old' or r['sha256'] not in new_by_sha:
            continue
        options = new_by_sha[r['sha256']]
        same_path = [o for o in options if o['relative_path'].casefold() == r['relative_path'].casefold()]
        same_name = [o for o in options if o['name'].casefold() == r['name'].casefold()]
        parent = PurePosixPath(r['relative_path']).parent.as_posix().casefold()
        same_folder = [o for o in same_name if PurePosixPath(o['relative_path']).parent.as_posix().casefold() == parent]
        if same_path:
            target, match = same_path[0], 'same_path'
        elif same_folder:
            target, match = same_folder[0], 'same_folder_same_name'
        elif same_name:
            target, match = sorted(same_name, key=lambda o: o['relative_path'])[0], 'same_name_other_folder'
        else:
            target, match = sorted(options, key=lambda o: o['relative_path'])[0], 'same_content_other_name'
        mapping.append({'old_relative_path': r['relative_path'], 'new_relative_path': target['relative_path'], 'sha256': r['sha256'],
                        'bytes': int(r['bytes']), 'match': match, 'kind': r['kind'], 'new_copies_of_content': len(options)})
    # Folders: which old folders would be left without any file, and where a folder reference then goes.
    old_files = [r['relative_path'] for r in rows if r['side'] == 'old']
    new_folders = {str(PurePosixPath(r['relative_path']).parent).casefold() for r in rows if r['side'] == 'new'}
    new_folders |= {'/'.join(f.split('/')[:i]) for f in list(new_folders) for i in range(1, f.count('/') + 1)}
    removed = {m['old_relative_path'] for m in mapping}
    remaining = defaultdict(int)
    for f in old_files:
        if f not in removed:
            parts = f.split('/')
            for i in range(1, len(parts)):
                remaining['/'.join(parts[:i]).casefold()] += 1
    referenced_folders = set()
    if len(sys.argv) > 2:
        for r in csv.DictReader(open(Path(sys.argv[2]) / 'references.csv', encoding='utf-8-sig')):
            if r['side'] == 'old' and r['target'] == 'folder':
                referenced_folders.add(r['relative_path'].casefold())
    folder_map, kept_for_folder = {}, set()
    emptied = {'/'.join(f.split('/')[:i]).casefold() for f in removed for i in range(1, f.count('/') + 1)} - set(remaining)
    for folder in sorted(emptied):
        if folder in new_folders:
            folder_map[folder] = next(r['relative_path'].rsplit('/', 1)[0] for r in rows if r['side'] == 'new'
                                      and r['relative_path'].casefold().startswith(folder + '/'))[:len(folder)]
        elif folder in referenced_folders:
            kept_for_folder.add(folder)
    if kept_for_folder:
        keep = {m['old_relative_path'] for m in mapping if any(m['old_relative_path'].casefold().startswith(f + '/') for f in kept_for_folder)}
        mapping = [m for m in mapping if m['old_relative_path'] not in keep]
        print('kept because their referenced folder has no counterpart in the new tree:', len(keep), sorted(kept_for_folder)[:10])
    fields = ['old_relative_path', 'new_relative_path', 'sha256', 'bytes', 'match', 'kind', 'new_copies_of_content']
    with open(scan / 'path_map.csv', 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(mapping)
    (scan / 'path_map.json').write_text(json.dumps({'schema': 'source-consolidation-map-v1', 'old_root': '融科/融科', 'new_root': '融科/融科2025-2026合同成本',
                                                    'entries': {m['old_relative_path']: {'new': m['new_relative_path'], 'sha256': m['sha256']} for m in mapping},
                                                    'folders': folder_map},
                                                   ensure_ascii=False, indent=0), encoding='utf-8')
    with open(scan / 'cleanup_candidates.csv', 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=['relative_path', 'sha256', 'bytes', 'kind', 'kept_as', 'match'])
        w.writeheader()
        for m in mapping:
            w.writerow({'relative_path': m['old_relative_path'], 'sha256': m['sha256'], 'bytes': m['bytes'], 'kind': m['kind'],
                        'kept_as': m['new_relative_path'], 'match': m['match']})
    counts = defaultdict(lambda: [0, 0])
    for m in mapping:
        counts[m['match']][0] += 1
        counts[m['match']][1] += m['bytes']
    with open(scan / 'folder_map.csv', 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.writer(f)
        w.writerow(['old_folder', 'new_folder'])
        w.writerows(sorted(folder_map.items()))
    print(json.dumps({'emptied_old_folders': len(emptied), 'folder_map': len(folder_map), 'emptied_without_counterpart_unreferenced': len(emptied) - len(folder_map) - len(kept_for_folder),
                      'mapped_files': len(mapping), 'bytes': sum(m['bytes'] for m in mapping), 'by_match': counts}, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main(Path(sys.argv[1]))
