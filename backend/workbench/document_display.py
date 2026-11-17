"""Presentation only: never use these labels for reading, identity or authorization."""
import ntpath
import re
from pathlib import PureWindowsPath
from django.conf import settings

def filename(path):
    # ntpath deliberately recognizes both slash spellings on every host OS.
    value=ntpath.basename(str(path).rstrip('/\\'))
    value=re.sub(r'[\x00-\x1f\x7f]','',value).strip()
    return value if value not in ('','.','..') else '未命名资料'

def location(path):
    """Known-root-relative label, safe relative spelling, or filename only."""
    from backend.ingestion.source_paths import legacy_roots
    value=PureWindowsPath(str(path))
    roots=list(legacy_roots())
    roots.extend(str(root) for root in [getattr(settings,'SOURCE_HOME',None),
        getattr(settings,'WORKBENCH_ROOT',None)] if root)
    matches=[]
    for root in roots:
        parts=PureWindowsPath(str(root)).parts
        if parts and tuple(p.casefold() for p in value.parts[:len(parts)])==tuple(p.casefold() for p in parts):
            matches.append((len(parts),value.parts[len(parts):]))
    if matches:
        parts=max(matches,key=lambda item:item[0])[1]
    elif not value.is_absolute() and not value.drive and not value.root:
        parts=value.parts
    else:
        return filename(path)
    if not parts or any(p in ('.','..') or ':' in p for p in parts):
        return filename(path)
    return '/'.join(re.sub(r'[\x00-\x1f\x7f]','',p) for p in parts)

def folder(path):
    return ntpath.dirname(location(path)).replace('\\','/')
