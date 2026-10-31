"""Delete the user-approved low-risk group from docs/data-sources/cleanup-inventory.json.

Approved by the user on 2026-10-28 ("Delete low-risk items"). Writes a manifest before
deleting and records the outcome in docs/data-sources/deletion-log.json.
"""
import json
import os
import shutil
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INVENTORY = ROOT / 'docs' / 'data-sources' / 'cleanup-inventory.json'
LOG = ROOT / 'docs' / 'data-sources' / 'deletion-log.json'
# Still read by the running code, or kept as an isolated demo configuration.
KEEP = {'runtime/registry/business-phase', 'runtime/ui-quote-restore', 'tmp/uiux'}
# Emptied but kept: a test and a rehearsal settings module expect these folders to exist.
EMPTY_ONLY = {'tmp/operations-hardening', 'tmp/enterprise-rehearsal'}
PROTECTED = [ROOT / '融科', ROOT / 'runtime' / 'registry' / 'registry.sqlite3', ROOT / 'runtime' / 'registry' / 'evidence',
             ROOT / 'backend', ROOT / 'tests', ROOT / 'scripts', ROOT / 'db', ROOT / '.venv', ROOT / 'docs']


def on_error(func, path, exc):
    # Read-only files (e.g. inside virtual environments) must be made writable first.
    os.chmod(path, stat.S_IWRITE)
    func(path)


def guarded(path):
    resolved = path.resolve()
    if not resolved.is_relative_to(ROOT.resolve()) or resolved == ROOT.resolve():
        raise SystemExit(f'refused outside project: {path}')
    for protected in PROTECTED:
        p = protected.resolve()
        if resolved == p or resolved.is_relative_to(p) or p.is_relative_to(resolved):
            raise SystemExit(f'refused protected path: {path}')
    return resolved


def main():
    inventory = json.loads(INVENTORY.read_text(encoding='utf-8'))
    selected = [r for r in inventory['items']
                if r['recommendation'].startswith('可删除') and r['risk'] in ('低', '无')
                and '*' not in r['path'] and r['path'] not in KEEP]
    for row in selected:
        guarded(ROOT / row['path'])
    log = {'approved_by_user': '2026-10-28 “Delete low-risk items”', 'started_utc': datetime.now(timezone.utc).isoformat(),
           'planned': [{'path': r['path'], 'mb': r['mb'], 'category': r['category']} for r in selected],
           'planned_mb': round(sum(r['mb'] for r in selected), 1), 'deleted': [], 'failed': [], 'kept': sorted(KEEP)}
    LOG.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding='utf-8')
    if '--dry-run' in sys.argv:
        print(json.dumps({'items': len(selected), 'planned_mb': log['planned_mb']}))
        return
    for row in selected:
        path = guarded(ROOT / row['path'])
        try:
            if not path.exists():
                log['deleted'].append({'path': row['path'], 'note': 'already absent'}); continue
            if row['path'] in EMPTY_ONLY:
                for child in path.iterdir():
                    shutil.rmtree(child, onerror=on_error) if child.is_dir() and not child.is_symlink() else child.unlink()
            elif path.is_dir() and not path.is_symlink():
                shutil.rmtree(path, onerror=on_error)
            else:
                path.unlink()
            log['deleted'].append({'path': row['path'], 'mb': row['mb']})
        except OSError as exc:
            log['failed'].append({'path': row['path'], 'error': f'{type(exc).__name__}: {exc}'})
        LOG.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding='utf-8')
    log['finished_utc'] = datetime.now(timezone.utc).isoformat()
    log['deleted_mb'] = round(sum(d.get('mb', 0) for d in log['deleted']), 1)
    LOG.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps({'deleted': len(log['deleted']), 'failed': len(log['failed']), 'deleted_mb': log['deleted_mb']}))


if __name__ == '__main__':
    main()
