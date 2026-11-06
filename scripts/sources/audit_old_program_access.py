"""Run a check script with a Python audit hook that records every file open, directory listing, rename or delete
whose path is inside the old program folder D:\\程序\\database. Proves the workbench reads nothing from it.

Usage: python scripts/sources/audit_old_program_access.py <output json> <script.py> [script args...]
"""
import json, os, re, runpy, sys
from pathlib import Path

OLD = re.compile(r'(^|[\\/])程序[\\/]+database([\\/]|$)', re.I)
EVENTS = {'open', 'os.listdir', 'os.scandir', 'os.rename', 'os.remove', 'os.rmdir', 'os.mkdir', 'shutil.copyfile', 'shutil.rmtree', 'os.startfile',
          'subprocess.Popen', 'os.link', 'os.symlink', 'os.chmod'}
hits = []


def hook(event, args):
    if event not in EVENTS or not args:
        return
    target = args[0]
    if isinstance(target, (list, tuple)):
        target = ' '.join(map(str, target))
    if isinstance(target, bytes):
        target = target.decode('utf-8', 'replace')
    if isinstance(target, (str, os.PathLike)) and OLD.search(str(target).replace('/', '\\')):
        if len(hits) < 200:
            hits.append({'event': event, 'path': str(target)[:200]})


out = Path(sys.argv[1])
sys.addaudithook(hook)
sys.argv = sys.argv[2:]
error = None
try:
    runpy.run_path(sys.argv[0], run_name='__main__')
except SystemExit as exc:
    error = None if not exc.code else f'exit {exc.code}'
except Exception as exc:     # report, do not hide
    error = f'{type(exc).__name__}: {exc}'[:300]
out.write_text(json.dumps({'script': sys.argv, 'old_program_accesses': hits, 'count': len(hits), 'error': error}, ensure_ascii=False, indent=1),
               encoding='utf-8')
print(json.dumps({'old_program_accesses': len(hits), 'error': error, 'examples': hits[:5]}, ensure_ascii=False, indent=1))
