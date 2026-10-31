"""Content-addressed local storage; originals are read only, archives never extracted.

Requires application-exclusive write access to the controlled directory. Path checks
are defense in depth, not a replacement for OS permissions against hostile writers.
"""
import hashlib
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import tempfile
import zipfile


class IngestionError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def safe_relative(value):
    if not isinstance(value, str) or not value or '\x00' in value:
        raise IngestionError('unsafe_path')
    normalized = value.replace('\\', '/')
    parts = normalized.split('/')
    if PureWindowsPath(value).drive or normalized.startswith('/'):
        raise IngestionError('unsafe_path')
    for part in parts:
        if not part or part in ['.', '..'] or ':' in part or part.rstrip(' .') != part:
            raise IngestionError('unsafe_path')
        if re.match(r'^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)', part, re.I):
            raise IngestionError('unsafe_path')
    return parts


def reject_links(path):
    """Reject symlinks and Windows junction/reparse points in every ancestor."""
    for item in [path, *path.parents]:
        if item.exists() or item.is_symlink():
            info = item.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                raise IngestionError('linked_path')


def beneath(root, relative):
    root = Path(root).absolute()
    candidate = root.joinpath(*safe_relative(relative))
    reject_links(candidate)
    if not candidate.resolve().is_relative_to(root.resolve()):
        raise IngestionError('unsafe_path')
    return candidate


def digest_stream(stream):
    digest, size = hashlib.sha256(), 0
    while chunk := stream.read(1024 * 1024):
        digest.update(chunk); size += len(chunk)
    return digest.hexdigest(), size


def detect_format(path):
    with path.open('rb') as stream:
        head = stream.read(1024)
    if head.startswith(bytes.fromhex('d0cf11e0a1b11ae1')):
        import olefile
        try:
            with olefile.OleFileIO(str(path), write_mode=False) as ole:
                if ole.exists('EncryptedPackage'):
                    raise IngestionError('encrypted_archive')
                excel = ole.exists('Workbook') or ole.exists('Book')
                word = ole.exists('WordDocument')
                if excel == word:
                    raise IngestionError('ambiguous_ole_format')
                return '.xls' if excel else '.doc'
        except (OSError, ValueError, TypeError):
            raise IngestionError('corrupt_ole') from None
    if head.startswith(b'%PDF-'):
        with path.open('rb') as stream:
            stream.seek(max(0, path.stat().st_size - 4096))
            if b'%%EOF' in stream.read():
                return '.pdf'  # Signature only, not page/render validation.
    if head.startswith(b'PK'):
        try:
            with zipfile.ZipFile(path) as archive:
                entries = archive.infolist()
                if len(entries) > 10000 or sum(i.file_size for i in entries) > 512 * 1024 * 1024:
                    raise IngestionError('archive_limit')
                for info in entries:
                    safe_relative(info.filename.rstrip('/'))
                    if stat.S_ISLNK(info.external_attr >> 16):
                        raise IngestionError('archive_link')
                    if info.flag_bits & 1:
                        raise IngestionError('encrypted_archive')
                    if info.file_size / max(info.compress_size, 1) > 300:
                        raise IngestionError('archive_limit')
                if archive.testzip() is not None:
                    raise IngestionError('corrupt_archive')
                names = set(archive.namelist())
                if '[Content_Types].xml' in names and 'xl/workbook.xml' in names:
                    return '.xlsm' if 'xl/vbaProject.bin' in names else '.xlsx'
                if '[Content_Types].xml' in names and 'word/document.xml' in names:
                    return '.docx'
                return '.zip'
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
            raise IngestionError('corrupt_archive') from None
    raise IngestionError('unsupported_or_corrupt_format')


class LocalStorage:
    MAX_FILE_BYTES = 256 * 1024 * 1024

    def __init__(self, root):
        self.root = Path(root).absolute()
        reject_links(self.root)
        self.root.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def key(sha256):
        if not isinstance(sha256, str) or not re.fullmatch('[0-9a-f]{64}', sha256):
            raise IngestionError('invalid_hash')
        return f'objects/{sha256[:2]}/{sha256}'

    def open_verified(self, key, sha256, size):
        if key != self.key(sha256):
            raise IngestionError('invalid_storage_key')
        path = beneath(self.root, key)
        try:
            stream = path.open('rb')
        except FileNotFoundError:
            raise IngestionError('controlled_copy_missing') from None
        if digest_stream(stream) != (sha256, size):
            stream.close()
            raise IngestionError('controlled_copy_corrupt')
        stream.seek(0)
        return stream  # Hash/read share one handle; caller must close.

    def ingest(self, source_root, record):
        sha, expected_size = record['sha256'], record['bytes']
        key = self.key(sha)
        if type(expected_size) is not int or not 0 < expected_size <= self.MAX_FILE_BYTES:
            raise IngestionError('file_size_limit')
        source = beneath(source_root, record['path'])
        if source.resolve().is_relative_to(self.root.resolve()):
            raise IngestionError('controlled_copy_is_not_original')
        if not source.is_file():
            raise IngestionError('source_missing')
        # No .resolve() writes or writes to the original source tree.
        stage_dir = beneath(self.root, 'staging')
        stage_dir.mkdir(exist_ok=True)
        stage = None
        try:
            with source.open('rb') as original, tempfile.NamedTemporaryFile(dir=stage_dir, delete=False) as target:
                stage = Path(target.name)
                digest, size = hashlib.sha256(), 0
                while chunk := original.read(1024 * 1024):
                    size += len(chunk)
                    if size > self.MAX_FILE_BYTES:
                        raise IngestionError('file_size_limit')
                    digest.update(chunk); target.write(chunk)
                target.flush(); os.fsync(target.fileno())
            if (digest.hexdigest(), size) != (sha, expected_size):
                raise IngestionError('source_fingerprint_mismatch')
            extension = detect_format(stage)
            if extension != record['extension'].lower():
                raise IngestionError('format_extension_mismatch')
            destination = beneath(self.root, key)
            destination.parent.mkdir(parents=True, exist_ok=True)
            # Atomic, exclusive publication with hard link on the same local volume.
            # Existing corrupt content is never overwritten or silently repaired.
            try:
                os.link(stage, destination)
            except FileExistsError:
                pass
            with self.open_verified(key, sha, size):
                pass
            return key, extension
        finally:
            if stage is not None and stage.exists():
                stage.unlink()  # Only our exact temporary file inside the checked root.
