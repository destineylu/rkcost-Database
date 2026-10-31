import hashlib
import posixpath
import re
import stat
import xml.etree.ElementTree as ET
import zipfile
from backend.ingestion.storage import IngestionError, safe_relative

REL = 'http://schemas.openxmlformats.org/package/2006/relationships'


class Package:
    MAX_XML_BYTES = 16 * 1024 * 1024

    def __init__(self, stream):
        self.archive = zipfile.ZipFile(stream)
        self.parts = {}
        infos = self.archive.infolist()
        if len(infos) > 10000 or sum(i.file_size for i in infos) > 512 * 1024 * 1024:
            raise IngestionError('archive_limit')
        names = []
        for item in infos:
            safe_relative(item.filename.rstrip('/'))
            if stat.S_ISLNK(item.external_attr >> 16) or item.flag_bits & 1:
                raise IngestionError('unsafe_archive')
            if item.file_size / max(1, item.compress_size) > 300:
                raise IngestionError('archive_limit')
            names.append(item.filename)
        if len(names) != len(set(names)):
            raise IngestionError('duplicate_package_part')
        self.names = set(names)

    def close(self):
        self.archive.close()

    def xml(self, name):
        if name not in self.names:
            raise IngestionError('missing_package_part')
        if self.archive.getinfo(name).file_size > self.MAX_XML_BYTES:
            raise IngestionError('xml_size_limit')
        data = self.archive.read(name)
        try:
            text = data.decode('utf-16' if data.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig')
        except UnicodeError:
            raise IngestionError('xml_encoding_unsupported') from None
        if re.search(r'<!\s*(DOCTYPE|ENTITY)', text, re.I):
            raise IngestionError('unsafe_xml_declaration')
        try:
            root = ET.fromstring(text)
        except ET.ParseError:
            raise IngestionError('invalid_xml') from None
        self.parts[name] = {'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data)}
        return root

    def relationships(self, owner):
        name = posixpath.join(posixpath.dirname(owner), '_rels', posixpath.basename(owner) + '.rels')
        result = {}
        if name not in self.names:
            return result
        root = self.xml(name)
        if root.tag != '{' + REL + '}Relationships':
            raise IngestionError('unsupported_relationship_namespace')
        for relation in root:
            if relation.get('Id') in result:
                raise IngestionError('duplicate_relationship')
            result[relation.get('Id')] = dict(relation.attrib)
        return result

    def target(self, owner, relation):
        if relation.get('TargetMode', 'Internal') != 'Internal':
            raise IngestionError('external_part_not_followed')
        value = relation.get('Target', '')
        if '\\' in value or ':' in value or '#' in value or '%' in value or '?' in value:
            raise IngestionError('unsafe_relationship_target')
        name = posixpath.normpath(value.lstrip('/') if value.startswith('/') else posixpath.join(posixpath.dirname(owner), value))
        safe_relative(name)
        if name not in self.names:
            raise IngestionError('missing_relationship_target')
        return name


def fragment(element):
    return ET.tostring(element, encoding='unicode')
