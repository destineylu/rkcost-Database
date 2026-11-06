"""Cleanup rehearsal on a hard-linked mirror (tmp/source-dedup/rehearsal); the real 融科 folders are never written.

  setup       mirror 融科 and the preview runtime with hard links, copy the preview database and the path map
  verify      recompute SHA-256 of every cleanup candidate and of the file it maps to (real files)
  quarantine  move each candidate's link out of the mirror into rehearsal/quarantine (same relative path) + manifest
  resolve     resolve every scanned reference through backend.ingestion.source_paths: exists and SHA-256 matches
  restore     move every quarantined link back from the manifest and check the mirror equals the original tree
  consistency compare the mirror with the real tree (names, and that each mirror name is a link to the real file)
  relink      recreate missing mirror links from the real files (adds a link; never changes a real file)

Usage: python scripts/sources/rehearse_source_cleanup.py <step> [<scan folder> <references folder>]
"""
import csv, hashlib, json, os, shutil, sqlite3, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REHEARSAL = ROOT / 'tmp' / 'source-dedup' / 'rehearsal'
MIRROR = REHEARSAL / 'mirror' / '融科'
QUARANTINE = REHEARSAL / 'quarantine' / '融科' / '融科'
MANIFEST = REHEARSAL / 'quarantine-manifest.json'
SOURCE = ROOT / '融科'


def sha256(path):
    with open(path, 'rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def link_tree(src, dst):
    count = 0
    for dirpath, _, names in os.walk(src):
        target = dst / Path(dirpath).relative_to(src)
        target.mkdir(parents=True, exist_ok=True)
        for name in names:
            os.link(Path(dirpath) / name, target / name)
            count += 1
    return count


def candidates(scan):
    rows = list(csv.DictReader(open(scan / 'cleanup_candidates.csv', encoding='utf-8-sig')))
    # SOURCE_CLEANUP_CLASS=safe limits the run to identical content at the same relative path (the 2,021 safe files).
    if os.environ.get('SOURCE_CLEANUP_CLASS') == 'safe':
        rows = [r for r in rows if r['match'] == 'same_path']
    return rows


def setup(scan, refs):
    assert not REHEARSAL.exists(), f'{REHEARSAL} exists'
    REHEARSAL.mkdir(parents=True)
    out = {'mirror_files': link_tree(SOURCE, MIRROR), 'runtime_files': link_tree(ROOT / 'tmp/uiux/runtime', REHEARSAL / 'runtime')}
    src = sqlite3.connect(f'file:{(ROOT / "tmp/uiux/registry-preview.sqlite3").as_posix()}?mode=ro', uri=True)
    dst = sqlite3.connect(REHEARSAL / 'registry.sqlite3')
    src.backup(dst)
    dst.close(); src.close()
    shutil.copy2(scan / 'path_map.json', REHEARSAL / 'path_map.json')
    return out


def verify(scan, refs):
    bad = []
    for c in candidates(scan):
        old, new = SOURCE / '融科' / c['relative_path'], SOURCE / '融科2025-2026合同成本' / c['kept_as']
        a, b = sha256(old), sha256(new)
        if not (a == b == c['sha256']):
            bad.append({'relative_path': c['relative_path'], 'old': a, 'kept': b, 'expected': c['sha256']})
    return {'candidates': len(candidates(scan)), 'sha256_rechecked': 2 * len(candidates(scan)), 'mismatches': bad}


def consistency(scan=None, refs=None):
    real = {p.relative_to(SOURCE).as_posix(): p for p in SOURCE.rglob('*') if p.is_file()}
    mirror = {p.relative_to(MIRROR).as_posix(): p for p in MIRROR.rglob('*') if p.is_file()}
    not_linked = [k for k in real.keys() & mirror.keys() if not os.path.samefile(real[k], mirror[k])]
    return {'real': len(real), 'mirror': len(mirror), 'missing_in_mirror': sorted(real.keys() - mirror.keys()),
            'extra_in_mirror': sorted(mirror.keys() - real.keys()), 'not_a_link_to_the_real_file': sorted(not_linked)}


def relink(scan, refs):
    gaps = consistency()
    assert not gaps['extra_in_mirror'] and not gaps['not_a_link_to_the_real_file'], gaps
    for rel in gaps['missing_in_mirror']:
        target = MIRROR / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        os.link(SOURCE / rel, target)
    after = consistency()
    return {'relinked': gaps['missing_in_mirror'], 'consistent_after': not (after['missing_in_mirror'] or after['extra_in_mirror'] or after['not_a_link_to_the_real_file'])}


def quarantine(scan, refs):
    assert not MANIFEST.exists(), 'already quarantined'
    # Refuse to rehearse on a mirror that is not exactly the real tree: a missing name would hide a failure.
    gaps = consistency()
    assert not (gaps['missing_in_mirror'] or gaps['extra_in_mirror'] or gaps['not_a_link_to_the_real_file']), 'mirror differs from the real tree; run relink'
    plan = {c['relative_path'] for c in candidates(scan)}
    old_only = {r['relative_path'] for r in csv.DictReader(open(scan / 'files.csv', encoding='utf-8-sig')) if r['side'] == 'old' and r['content_in_new'] != 'True'}
    assert not plan & old_only, 'a cleanup candidate is old-only content'
    moved = []
    nonempty_before = {d for d in (MIRROR / '融科').rglob('*') if d.is_dir() and any(d.iterdir())}
    for c in candidates(scan):
        src, dst = MIRROR / '融科' / c['relative_path'], QUARANTINE / c['relative_path']
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.replace(src, dst)
        moved.append({'relative_path': c['relative_path'], 'sha256': c['sha256'], 'bytes': int(c['bytes']), 'kept_as': c['kept_as']})
    # Folders left empty by the move go too (deepest first), so a stored folder path falls through to the map.
    removed_dirs = []
    for d in sorted(nonempty_before, key=lambda d: len(d.parts), reverse=True):
        if d.is_dir() and not any(d.iterdir()):
            d.rmdir()
            removed_dirs.append(str(d.relative_to(MIRROR / '融科')))
    MANIFEST.write_text(json.dumps({'files': moved, 'removed_empty_folders': removed_dirs}, ensure_ascii=False, indent=0), encoding='utf-8')
    return {'moved': len(moved), 'bytes': sum(m['bytes'] for m in moved), 'removed_empty_folders': len(removed_dirs)}


def resolve(scan, refs):
    os.environ['DJANGO_SETTINGS_MODULE'] = 'backend.settings_source_rehearsal'
    sys.path.insert(0, str(ROOT))
    import django
    django.setup()
    from backend.ingestion import source_paths
    assert source_paths.SOURCE_HOME == MIRROR, source_paths.SOURCE_HOME
    files = {(r['side'], r['relative_path'].casefold()): r['sha256'] for r in csv.DictReader(open(scan / 'files.csv', encoding='utf-8-sig'))}
    folder = {'old': '融科', 'new': '融科2025-2026合同成本'}
    out = {'references': 0, 'files_ok': 0, 'folders_ok': 0, 'redirected': 0, 'failures': []}
    hashes = {}
    checked = set()
    for r in csv.DictReader(open(refs / 'references.csv', encoding='utf-8-sig')):
        if r['side'] not in folder:
            continue
        out['references'] += 1
        key = (r['side'], r['relative_path'])
        if key in checked:
            out['files_ok' if r['target'] == 'file' else 'folders_ok'] += 1
            continue
        stored = '\\'.join([r'D:\程序\database\融科', folder[r['side']], *r['relative_path'].split('/')])
        local = source_paths.local_original(stored)
        project_form = source_paths.local_original('\\'.join([str(ROOT / '融科'), folder[r['side']], *r['relative_path'].split('/')]))
        ok = local == project_form
        if r['target'] == 'file':
            if local not in hashes:
                hashes[local] = sha256(local) if local.is_file() else None
            ok = ok and hashes[local] == files[(r['side'], r['relative_path'].casefold())]
        else:
            ok = ok and local.is_dir() and any(local.iterdir())
        if not ok:
            out['failures'].append({'side': r['side'], 'relative_path': r['relative_path'], 'target': r['target'], 'resolved': str(local)})
            continue
        checked.add(key)
        out['redirected'] += folder['new'] in local.parts and r['side'] == 'old'
        out['files_ok' if r['target'] == 'file' else 'folders_ok'] += 1
    out['failures'] = out['failures'][:20]
    return out


def restore(scan, refs):
    manifest = json.loads(MANIFEST.read_text(encoding='utf-8'))
    moved = manifest['files']
    for d in manifest['removed_empty_folders']:
        (MIRROR / '融科' / d).mkdir(parents=True, exist_ok=True)
    bad = []
    for m in moved:
        src, dst = QUARANTINE / m['relative_path'], MIRROR / '融科' / m['relative_path']
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.replace(src, dst)
        if sha256(dst) != m['sha256']:
            bad.append(m['relative_path'])
    MANIFEST.rename(MANIFEST.with_suffix('.restored.json'))
    original = sorted(str(p.relative_to(SOURCE)) for p in SOURCE.rglob('*') if p.is_file())
    mirror = sorted(str(p.relative_to(MIRROR)) for p in MIRROR.rglob('*') if p.is_file())
    original_dirs = sorted(str(p.relative_to(SOURCE)) for p in SOURCE.rglob('*') if p.is_dir())
    mirror_dirs = sorted(str(p.relative_to(MIRROR)) for p in MIRROR.rglob('*') if p.is_dir())
    left = [str(p) for p in QUARANTINE.rglob('*') if p.is_file()]
    return {'restored': len(moved), 'sha256_mismatch_after_restore': bad, 'mirror_equals_original_listing': original == mirror, 'folders_equal': original_dirs == mirror_dirs,
            'files': len(mirror), 'left_in_quarantine': len(left)}


if __name__ == '__main__':
    step = sys.argv[1]
    scan = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / 'tmp/source-dedup/scan'
    refs = Path(sys.argv[3]) if len(sys.argv) > 3 else ROOT / 'tmp/source-dedup/refs'
    result = globals()[step](scan, refs)
    (ROOT / 'tmp/source-dedup' / f'rehearsal-{step}.json').write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=1))
