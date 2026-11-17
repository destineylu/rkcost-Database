"""Resolve stored original-file paths to this project's own copy of the source folders.

Registry records were created when the project lived at D:\\程序\\database, so stored paths
point there. Those strings remain the identity of each occurrence and its grants and are
never rewritten. Only file access is redirected to <project>\\融科\\..., whose copy was
verified file-by-file against the registry SHA-256 values. Callers still verify the hash
of every file they read, so a mismatched copy fails closed.

Consolidation (source-consolidation-map-v1): when an old-folder file (融科\\融科\\...) was taken out because
the same content (same SHA-256) is kept in the new folder (融科\\融科2025-2026合同成本\\...), the stored path
still resolves: if the file is gone, the map gives the kept file. A path is only redirected when the original
is missing, so nothing changes while both copies exist. Stored paths, evidence and logs are never rewritten.
"""
import json
import ntpath
from functools import lru_cache
from pathlib import Path, PureWindowsPath
from django.conf import settings

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SOURCE_HOME = PROJECT_ROOT / '融科'
DEFAULT_LEGACY_ROOTS = (r'D:\程序\database\融科',)
OLD_FOLDER, NEW_FOLDER = '融科', '融科2025-2026合同成本'


def _source_home():
    try:
        return Path(getattr(settings, 'SOURCE_HOME', None) or DEFAULT_SOURCE_HOME)
    except Exception:   # settings not configured (plain scripts)
        return DEFAULT_SOURCE_HOME


SOURCE_HOME = _source_home()


def legacy_roots():
    # The project's own folder is a root too: rebuilt records store <project>\融科\... paths.
    return tuple(getattr(settings, 'LEGACY_SOURCE_ROOTS', DEFAULT_LEGACY_ROOTS)) + (str(DEFAULT_SOURCE_HOME),)


@lru_cache(maxsize=4)
def _consolidation(path, mtime):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if data.get('schema') != 'source-consolidation-map-v1':
        raise ValueError('unknown consolidation map')
    files = {k.replace('\\', '/').casefold(): v['new'] for k, v in data['entries'].items()}
    folders = {k.replace('\\', '/').casefold(): v for k, v in (data.get('folders') or {}).items()}
    return files, folders


def consolidation_map():
    """({old relative path: kept new relative path}, {old folder: new folder}) or empty maps."""
    # Default: <runtime>/source-consolidation/path_map.json, so the formal service and 8899 each read their own copy.
    path = getattr(settings, 'SOURCE_CONSOLIDATION_MAP', None)
    if not path and getattr(settings, 'WORKBENCH_ROOT', None):
        path = Path(settings.WORKBENCH_ROOT) / 'source-consolidation' / 'path_map.json'
    if not path or not Path(path).is_file():
        return {}, {}
    return _consolidation(str(path), Path(path).stat().st_mtime_ns)


def relative_original(path):
    """The path relative to 融科 (as a tuple of parts) when the stored path is under a known root, else None."""
    text = str(path)
    folded = text.replace('/', '\\').casefold()
    for root in legacy_roots():
        prefix = str(PureWindowsPath(root)).casefold().rstrip('\\') + '\\'
        if folded.startswith(prefix):
            return PureWindowsPath(text[len(prefix):]).parts
    # Relative spellings stored by some ledgers: 融科/融科/...
    parts = PureWindowsPath(text).parts
    if not PureWindowsPath(text).is_absolute() and len(parts) > 1 and parts[0] == '融科':
        return parts[1:]
    return None


def local_original(path, consolidated=True):
    """Map a stored original path to the project copy; other paths are returned unchanged.

    consolidated=False gives the path's own place in the source folders even when its file was consolidated away:
    use it for identity (one ledger row per stored path); the default is for reading or opening the file.
    """
    mapping = getattr(settings, 'NAS_SOURCE_PATH_MAP', None) if settings.configured else None
    if mapping and consolidated:
        entries = _nas_paths(str(mapping))
        target = entries.get(ntpath.normpath(str(path)).casefold())
        if target:
            return Path(target)
    parts = relative_original(path)
    if parts is None:
        return Path(str(path))
    home = SOURCE_HOME
    local = home.joinpath(*parts)
    if consolidated and parts and parts[0].casefold() == OLD_FOLDER.casefold() and not local.exists():
        files, folders = consolidation_map()
        rel = '/'.join(parts[1:]).casefold()
        kept = files.get(rel) or folders.get(rel)
        if kept:
            return home.joinpath(NEW_FOLDER, *kept.split('/'))
    return local


@lru_cache(maxsize=1)
def _nas_paths(path):
    # Mounted read-only, generated and hash-verified during migration.
    return json.loads(Path(path).read_text(encoding='utf-8'))


def is_legacy(path):
    return local_original(path) != Path(str(path))
