"""Resolve stored original-file paths to this project's own copy of the source folders.

Registry records were created when the project lived at D:\\程序\\database, so stored paths
point there. Those strings remain the identity of each occurrence and its grants and are
never rewritten. Only file access is redirected to <project>\\融科\\..., whose copy was
verified file-by-file against the registry SHA-256 values. Callers still verify the hash
of every file they read, so a mismatched copy fails closed.
"""
from pathlib import Path, PureWindowsPath
from django.conf import settings

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SOURCE_HOME = PROJECT_ROOT / '融科'
DEFAULT_LEGACY_ROOTS = (r'D:\程序\database\融科',)


def legacy_roots():
    return tuple(getattr(settings, 'LEGACY_SOURCE_ROOTS', DEFAULT_LEGACY_ROOTS))


def local_original(path):
    """Map a stored original path to the project copy; other paths are returned unchanged."""
    text = str(path)
    folded = text.replace('/', '\\').casefold()
    for root in legacy_roots():
        prefix = str(PureWindowsPath(root)).casefold().rstrip('\\') + '\\'
        if folded.startswith(prefix):
            return SOURCE_HOME.joinpath(*PureWindowsPath(text[len(prefix):]).parts)
    return Path(text)


def is_legacy(path):
    return local_original(path) != Path(str(path))
