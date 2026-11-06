"""Remove the rehearsal's own hard links (tmp/source-dedup/rehearsal/{mirror,runtime,quarantine}) without touching the
real files or their attributes.

A hard link shares the file's attributes, so a read-only original makes every one of its names read-only, and an
ordinary delete of the rehearsal name fails. Clearing the attribute would change the real file. Instead each name is
removed with SetFileInformationByHandle(FileDispositionInfoEx) and FILE_DISPOSITION_FLAG_IGNORE_READONLY_ATTRIBUTE
(Windows 10 1809+): only that name goes; the file, its other names and its attributes stay as they are.

A name is removed only if it is a link to a file that still has another name inside the real source folder or the
8899 runtime (same file id), so a real file can never lose its last name. Without --apply nothing is changed.

Usage: python scripts/sources/remove_rehearsal_links.py [--apply]
"""
import ctypes, json, os, stat, sys
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REHEARSAL = ROOT / 'tmp' / 'source-dedup' / 'rehearsal'
REAL_ROOTS = (ROOT / '融科', ROOT / 'tmp' / 'uiux' / 'runtime')

DELETE, SYNCHRONIZE = 0x00010000, 0x00100000
FILE_SHARE_ALL = 0x7
OPEN_EXISTING = 3
FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
FileDispositionInfoEx = 21
FLAGS = 0x1 | 0x2 | 0x10      # DELETE | POSIX_SEMANTICS | IGNORE_READONLY_ATTRIBUTE
kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
kernel32.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
INVALID = wintypes.HANDLE(-1).value


def remove_name(path):
    handle = kernel32.CreateFileW(str(path), DELETE | SYNCHRONIZE, FILE_SHARE_ALL, None, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT, None)
    if handle == INVALID:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        flags = wintypes.DWORD(FLAGS)
        if not kernel32.SetFileInformationByHandle(handle, FileDispositionInfoEx, ctypes.byref(flags), ctypes.sizeof(flags)):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel32.CloseHandle(handle)


def file_id(path):
    st = os.stat(path, follow_symlinks=False)
    return st.st_dev, st.st_ino


def main(apply):
    real = {}
    for root in REAL_ROOTS:
        for p in root.rglob('*'):
            if p.is_file() and not p.is_symlink():
                real.setdefault(file_id(p), p)
    plan, refuse, own = [], [], []
    for sub in ('mirror', 'runtime', 'quarantine'):
        base = REHEARSAL / sub
        if base.exists():
            for p in base.rglob('*'):
                if p.is_file():
                    st = os.stat(p, follow_symlinks=False)
                    if (st.st_dev, st.st_ino) in real and st.st_nlink >= 2:
                        plan.append(p)
                    elif sub == 'runtime' and st.st_nlink == 1:
                        own.append(p)      # written by the rehearsal itself (e.g. a heartbeat replaced in place): not a real file
                    else:
                        refuse.append(p)
    readonly = sum(1 for p in plan if not os.stat(p).st_mode & stat.S_IWRITE)
    out = {'links': len(plan), 'read_only_links': readonly, 'rehearsal_own_files': [str(p) for p in own], 'refused_not_a_second_name_of_a_real_file': [str(p) for p in refuse[:20]], 'applied': apply}
    if apply and not refuse:
        before = {str(real[file_id(p)]): (os.stat(real[file_id(p)]).st_mode, os.stat(real[file_id(p)]).st_nlink) for p in plan}
        for p in plan:
            remove_name(p)
        for p in own:
            p.unlink()
        changed = [k for k, (mode, nlink) in before.items() if os.stat(k).st_mode != mode]
        out.update(removed=len(plan), real_files_with_changed_attributes=changed[:20], real_files_missing=[k for k in before if not os.path.isfile(k)][:20])
        for d in sorted((d for d in REHEARSAL.rglob('*') if d.is_dir()), key=lambda d: len(d.parts), reverse=True):
            try:
                d.rmdir()
            except OSError:
                pass
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main('--apply' in sys.argv)
