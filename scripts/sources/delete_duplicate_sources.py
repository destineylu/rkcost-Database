"""Permanently delete the safe duplicate originals of the old source folder (融科\\融科) — DRY RUN unless told otherwise.

Each file listed in safe_cleanup_candidates.csv is deleted only when ALL of these hold at that moment:
  * its SHA-256 equals the list, and the kept file in 融科\\融科2025-2026合同成本 exists with the same SHA-256;
  * the path map (runtime/registry and tmp/uiux/runtime: source-consolidation/path_map.json) maps it to that kept file;
  * the file has no other name (link count 1), so deleting it really frees the space and no other folder loses it;
  * it is not old-only content (its content is in the new folder by construction of the list, re-checked here).
Folders of the old tree left empty afterwards are removed. Read-only files are deleted without changing attributes
(FILE_DISPOSITION_FLAG_IGNORE_READONLY_ATTRIBUTE). Every deletion is logged with path, size and SHA-256.

Usage:
  python scripts/sources/delete_duplicate_sources.py <safe_cleanup_candidates.csv>                 (dry run: check only)
  python scripts/sources/delete_duplicate_sources.py <list> --execute --confirm DELETE-SAFE-DUPLICATES   (really delete)
"""
import csv, hashlib, json, os, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OLD, NEW = ROOT / '融科' / '融科', ROOT / '融科' / '融科2025-2026合同成本'
MAPS = [ROOT / 'runtime/registry/source-consolidation/path_map.json', ROOT / 'tmp/uiux/runtime/source-consolidation/path_map.json']
CONFIRM = 'DELETE-SAFE-DUPLICATES'
sys.path.insert(0, str(Path(__file__).parent))
from remove_rehearsal_links import remove_name  # noqa: E402


def sha(path):
    with open(path, 'rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def main(listing, execute):
    rows = list(csv.DictReader(open(listing, encoding='utf-8-sig')))
    maps = []
    for m in MAPS:
        if not m.is_file():
            raise SystemExit(f'path map missing: {m}')
        maps.append({k.casefold(): v for k, v in json.loads(m.read_text(encoding='utf-8'))['entries'].items()})
    ok, refused = [], []
    for r in rows:
        rel, kept_rel, expected = r['old_relative_path'], r['new_relative_path'], r['sha256']
        old, kept = OLD / rel, NEW / kept_rel
        why = None
        if r.get('match') != 'same_path':
            why = 'not in the safe class'
        elif not old.is_file():
            why = 'already gone'
        elif not kept.is_file():
            why = 'kept file missing'
        elif os.stat(old).st_nlink != 1:
            why = f'has {os.stat(old).st_nlink} names (remove the rehearsal links first)'
        elif any((mp.get(rel.casefold()) or {}).get('new') != kept_rel or (mp.get(rel.casefold()) or {}).get('sha256') != expected for mp in maps):
            why = 'path map does not map it to the kept file'
        elif sha(old) != expected:
            why = 'content changed since the list'
        elif sha(kept) != expected:
            why = 'kept file content differs'
        (refused if why else ok).append({**r, 'reason': why or ''})
    out = {'mode': 'EXECUTE' if execute else 'DRY RUN', 'listed': len(rows), 'deletable': len(ok), 'deletable_bytes': sum(int(r['bytes']) for r in ok),
           'refused': len(refused), 'refused_reasons': {}, 'refused_examples': [(r['old_relative_path'], r['reason']) for r in refused[:10]]}
    for r in refused:
        out['refused_reasons'][r['reason']] = out['refused_reasons'].get(r['reason'], 0) + 1
    if execute:
        if refused:
            raise SystemExit('Refusing to delete: some listed files do not pass the checks. ' + json.dumps(out['refused_reasons'], ensure_ascii=False))
        log = ROOT / 'runtime/registry/source-consolidation' / f'deleted-{time.strftime("%Y%m%d-%H%M%S")}.jsonl'
        with open(log, 'a', encoding='utf-8') as f:
            for r in ok:
                remove_name(OLD / r['old_relative_path'])
                f.write(json.dumps({'deleted': r['old_relative_path'], 'bytes': int(r['bytes']), 'sha256': r['sha256'], 'kept_as': r['new_relative_path'],
                                    'time': time.strftime('%Y-%m-%dT%H:%M:%S')}, ensure_ascii=False) + '\n')
        emptied = []
        for d in sorted({(OLD / r['old_relative_path']).parent for r in ok} | {p for r in ok for p in (OLD / r['old_relative_path']).parents if OLD in p.parents},
                        key=lambda d: len(d.parts), reverse=True):
            if d.is_dir() and d != OLD and not any(d.iterdir()):
                d.rmdir()
                emptied.append(str(d.relative_to(OLD)))
        out.update(deleted=len(ok), removed_empty_folders=len(emptied), log=str(log))
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    args = sys.argv[1:]
    execute = '--execute' in args
    if execute and not ('--confirm' in args and args[args.index('--confirm') + 1:args.index('--confirm') + 2] == [CONFIRM]):
        raise SystemExit(f'--execute needs --confirm {CONFIRM}')
    main(args[0], execute)
