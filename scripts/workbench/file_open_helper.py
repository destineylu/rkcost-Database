"""Interactive Windows desktop helper for the local 8899 workbench.

Run under the logged-in user's desktop session (not the session-0 web server).
Only opens regular whitelisted documents that the web server has authorized and
queued. It never executes scripts or arbitrary command lines.
"""
import ctypes
import hashlib
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / 'tmp' / 'uiux' / 'runtime'
QUEUE = RUNTIME / 'desktop-opener'
REQUESTS = QUEUE / 'requests'
HEARTBEAT = QUEUE / 'heartbeat.json'
RESULTS = QUEUE / 'results'
LOG = QUEUE / 'opener.log'
PROTOCOL = 2
ALLOWED = frozenset({
    '.pdf', '.xls', '.xlsx', '.xlsm', '.doc', '.docx', '.rtf',
    '.png', '.jpg', '.jpeg', '.dwg', '.dxf', '.zip', '.rar', '.7z',
    '.gbq6', '.gbq7', '.eml', '.msg',
})


def session_id():
    session = ctypes.c_ulong()
    if not ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session)):
        raise OSError('Cannot identify Windows session')
    return session.value


def note(message):
    QUEUE.mkdir(parents=True, exist_ok=True)
    with LOG.open('a', encoding='utf-8') as stream:
        stream.write(time.strftime('%Y-%m-%d %H:%M:%S ') + message + '\n')


def pulse(session):
    temp = HEARTBEAT.with_suffix('.tmp')
    temp.write_text(json.dumps({'session': session, 'time': time.time(), 'protocol': PROTOCOL}), encoding='utf-8')
    os.replace(temp, HEARTBEAT)


def process(request_file):
    # Pop each request once; failed/expired requests are never automatically retried.
    processing = request_file.with_suffix('.processing')
    outcome = None
    detail = ''
    try:
        request_file.replace(processing)
        item = json.loads(processing.read_text(encoding='utf-8'))
        path = Path(item['path']).resolve(strict=True)
        sha = item['sha']
        created = float(item['created'])
        if abs(time.time() - created) > 90:
            raise ValueError('Expired file-open request')
        if item.get('kind') == 'directory':
            root = (ROOT / '融科').resolve(strict=True)
            if path == root or not path.is_relative_to(root) or not path.is_dir():
                raise ValueError('Directory is outside original source storage')
            os.startfile(str(path))
            note('FOLDER_OPEN_REQUESTED ' + path.name)
        else:
            if item.get('kind', 'file') != 'file':
                raise ValueError('Unsupported open request type')
            if path.suffix.lower() not in ALLOWED or not isinstance(sha, str) or len(sha) != 64:
                raise ValueError('Unsupported file type or digest')
            allowed_roots = [ROOT / '融科', RUNTIME]
            if not any(path.is_relative_to(root.resolve()) for root in allowed_roots):
                raise ValueError('File is outside the approved data roots')
            with path.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != sha:
                    raise ValueError('Original file content has changed')
            os.startfile(str(path))
            note('OPEN_REQUESTED ' + path.name)
        outcome = 'accepted'
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        outcome = 'failed'
        detail = type(exc).__name__ + ': ' + str(exc)[:250]
        note('OPEN_FAILED ' + detail)
    finally:
        if len(request_file.stem) == 32 and all(char in '0123456789abcdef' for char in request_file.stem):
            try:
                RESULTS.mkdir(parents=True, exist_ok=True)
                result = RESULTS / (request_file.stem + '.json')
                staging = result.with_suffix('.tmp')
                staging.write_text(json.dumps({'status': outcome or 'failed',
                                               'detail': detail, 'time': time.time()}), encoding='utf-8')
                staging.replace(result)
            except OSError as exc:
                note('ACK_FAILED ' + str(exc)[:250])
        processing.unlink(missing_ok=True)


def main():
    if os.name != 'nt':
        raise RuntimeError('This helper only runs on Windows')
    session = session_id()
    if session == 0:
        raise RuntimeError('Start the helper from an interactive Windows desktop, not a service')
    import msvcrt
    QUEUE.mkdir(parents=True, exist_ok=True)
    REQUESTS.mkdir(exist_ok=True)
    RESULTS.mkdir(exist_ok=True)
    lock = (QUEUE / 'desktop-helper.lock').open('a+b')
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        note('A desktop helper is already running')
        return
    note('START desktop helper in session ' + str(session) + ' protocol ' + str(PROTOCOL))
    try:
        last_cleanup = 0
        while True:
            pulse(session)
            for request_file in list(REQUESTS.glob('*.json'))[:20]:
                process(request_file)
            if time.time() - last_cleanup > 120:
                last_cleanup = time.time()
                for receipt in RESULTS.glob('*.json'):
                    try:
                        if time.time() - receipt.stat().st_mtime > 3600:
                            receipt.unlink(missing_ok=True)
                    except OSError:
                        pass
            time.sleep(0.8)
    finally:
        try:
            HEARTBEAT.unlink(missing_ok=True)
        except OSError:
            pass


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        try:
            note('FATAL ' + type(exc).__name__ + ': ' + str(exc))
        except OSError:
            pass
        sys.exit(1)
