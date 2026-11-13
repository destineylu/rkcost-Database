"""地域信息 (LOCATION-EVIDENCE-1): where suppliers are registered and where contracts are carried out.

Every place comes from an original document or from a person, never from a company name:

* 统一社会信用代码 (GB 32100-2015): characters 3-8 are the administrative division code of the registering
  authority. A code counts only when its check character is valid and it stands in the supplier's own party
  block of one of its contracts (the lines that start with the supplier's name, up to the other party).
* 地址/住所 in the same block, resolved by the division names written at its start (省/市/区).
* 工程地点/项目地点 lines of the contract, for the place the work was done.

The same code or address found for three or more suppliers is the other party's (融科's own), not theirs,
and is dropped. Each value keeps its file, SHA-256, paragraph and the words around it; it is a candidate
until a person confirms or rejects it. Files are read only when their SHA-256 matches the recorded one.
"""
import hashlib
import math
import json
import re
import zipfile
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree as ET

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

RULE = 'LOCATION-EVIDENCE-1'
GEO = Path(__file__).resolve().parent / 'resources' / 'geo'
USCC = re.compile(r'(?<![0-9A-Z])([0-9A-HJ-NPQRTUWXY]{2}\d{6}[0-9A-HJ-NPQRTUWXY]{9}[0-9A-HJ-NPQRTUWXY])(?![0-9A-Z])')
USCC_CHARS = '0123456789ABCDEFGHJKLMNPQRTUWXY'
USCC_WEIGHTS = (1, 3, 9, 27, 19, 26, 16, 17, 20, 29, 25, 13, 8, 24, 10, 30, 28)
OTHER_PARTY = re.compile(r'^\s*(?:甲\s*方|发\s*包\s*[人方]|委\s*托\s*[方人]|采\s*购\s*[方人]|买\s*方|招\s*标\s*人|业\s*主|建设单位)')
ADDRESS = re.compile(r'(?:注册地址|通讯地址|联系地址|办公地址|营业地址|地\s*址|住\s*所)\s*[:：]\s*(\S.{2,90})')
SITE = re.compile(r'(?:工程地点|项目地点|施工地点|服务地点|工程地址|项目地址|实施地点|履行地点)\s*[:：]\s*(\S.{2,90})')
CUT = re.compile(r'[，。；;,]|\s{2,}|电\s*话|邮\s*编|邮政编码|联系人|法定代表|传\s*真|开户|账\s*号|帐\s*号|统一社会|纳税人|乙\s*方|甲\s*方')
SHARED_LIMIT = 3
BLOCK_LINES = 9


def valid_uscc(code):
    code = (code or '').strip().upper()
    if len(code) != 18 or any(ch not in USCC_CHARS for ch in code):
        return False
    total = sum(USCC_CHARS.index(ch) * w for ch, w in zip(code[:17], USCC_WEIGHTS))
    return USCC_CHARS[(31 - total % 31) % 31] == code[17]


@lru_cache(maxsize=1)
def divisions():
    """GB/T 2260 code table (name, level, parent) by six-digit code, used to turn a credit code or an address into
    province/city/district names. Taken from the DataV GeoAtlas division list; its coordinates are never drawn on the
    map (map positions come only from the 天地图 boundary files, see boundary())."""
    rows = json.loads((GEO / 'divisions.json').read_text(encoding='utf-8'))
    return {str(r['adcode']): r for r in rows if r.get('level') in ('province', 'city', 'district')}


def place(code):
    """{code, level, province, city, district, lng, lat} for a six-digit code; an obsolete district code falls back
    to its city, then its province (the code still says which one). None when not even the province is known."""
    table = divisions()
    code = str(code or '')
    if not re.fullmatch(r'\d{6}', code):
        return None
    for candidate in (code, code[:4] + '00', code[:2] + '0000'):
        row = table.get(candidate)
        if row:
            break
    else:
        return None
    chain = [row]
    while chain[-1].get('parent') and str(chain[-1]['parent']) in table:
        chain.append(table[str(chain[-1]['parent'])])
    names = {r['level']: r['name'] for r in chain}
    return {'code': str(row['adcode']), 'level': row['level'], 'province': names.get('province', ''), 'city': names.get('city', ''),
            'district': names.get('district', ''), 'lng': row['lng'], 'lat': row['lat']}


def short(name):
    return re.sub(r'(省|市|特别行政区|壮族自治区|回族自治区|维吾尔自治区|自治区)$', '', name)


@lru_cache(maxsize=1)
def name_index():
    table = divisions()
    children = defaultdict(list)
    for row in table.values():
        children[str(row.get('parent'))].append(row)
    return [r for r in table.values() if r['level'] == 'province'], children


def from_address(text):
    """The division an address names at its start: '北京市海淀区…' -> 110108. Only a written province (or a
    city name that is unique in the country) starts a match; a bare district name is never resolved."""
    text = re.sub(r'\s+', '', text or '')
    provinces, children = name_index()
    found, rest = None, text
    for p in provinces:
        for form in (p['name'], short(p['name'])):
            if len(form) >= 2 and rest.startswith(form):
                found, rest = p, rest[len(form):]
                break
        if found:
            break
    if not found:
        cities = [c for p in provinces for c in children[str(p['adcode'])] if c['level'] == 'city']
        hits = [c for c in cities if rest.startswith(c['name']) and len(c['name']) >= 3]
        if len(hits) != 1:
            return None
        found, rest = hits[0], rest[len(hits[0]['name']):]
    for _ in range(2):
        nxt = None
        for child in children[str(found['adcode'])]:
            for form in (child['name'], short(child['name'])):
                if len(form) >= 2 and rest.startswith(form) and (form == child['name'] or len(form) >= 2 and child['level'] == 'city'):
                    nxt = child
                    rest = rest[len(form):]
                    break
            if nxt:
                break
        if not nxt:
            break
        found = nxt
    return place(found['adcode'])


def clip(value):
    value = re.split(CUT, value.strip(), maxsplit=1)[0]
    return value.strip(' ：:　')[:120]


# --- Reading originals -----------------------------------------------------------------------------
def readable(run):
    cjk = [c for c in run if '一' <= c <= '鿿']
    if len(cjk) < 3:
        return True
    common = 0
    for char in cjk:
        try:
            common += 0xB0 <= char.encode('gb2312')[0] <= 0xD7
        except UnicodeEncodeError:
            pass
    return common / len(cjk) >= 0.8


def paragraphs(path):
    """(locator, text, method) for every paragraph of a .docx or text run of a .doc; [] when unreadable."""
    lower = path.lower()
    try:
        if lower.endswith('.docx'):
            with zipfile.ZipFile(path) as archive:
                member = archive.getinfo('word/document.xml')
                if member.file_size > 12 * 1024 * 1024:
                    return []
                xml = ET.fromstring(archive.read(member))
            blocks = xml.findall('.//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p')
            return [('p:%d' % n, ''.join(p.itertext()), 'DOCX_PARAGRAPH') for n, p in enumerate(blocks, 1)]
        if lower.endswith('.doc'):
            with open(path, 'rb') as stream:
                text = stream.read(8 * 1024 * 1024).decode('utf-16le', errors='ignore')
            runs = re.split(r'[\r\n\x07\x0b\x0c\x00-\x06\x0e-\x1f]+', text)
            return [('line:%d' % n, run, 'DOC_TEXT_RUN') for n, run in enumerate(runs, 1)
                    if len(run.strip()) >= 4 and readable(run)]
    except (OSError, KeyError, zipfile.BadZipFile, ET.ParseError):
        return []
    return []


def digest(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def contract_files(row):
    from .history import local
    for source in row.sources:
        if source.get('extension') not in ('.doc', '.docx') or not source.get('sha256'):
            continue
        path = local(source.get('path', ''))
        try:
            if digest(path) != source['sha256']:
                continue
        except OSError:
            continue
        yield source, path


def party_blocks(lines, supplier_name):
    from .history import alias_key, clean_name
    key = alias_key(clean_name(supplier_name))
    if len(key) < 4:
        return
    for i, (_, text, _) in enumerate(lines):
        if key not in alias_key(clean_name(text)):
            continue
        block = [lines[i]]
        for item in lines[i + 1:i + BLOCK_LINES]:
            if OTHER_PARTY.search(item[1]):
                break
            block.append(item)
        yield block


def observe(row):
    """Location observations of one historical contract: its supplier's code/address and the work site."""
    found = []
    for source, path in contract_files(row):
        lines = paragraphs(path)
        if not lines:
            continue

        def evidence(locator, text, method):
            return {'path': source['path'], 'sha256': source['sha256'], 'locator': locator, 'snippet': re.sub(r'\s+', ' ', text.strip())[:180],
                    'method': method, 'rule': RULE}
        if row.supplier_id:
            for block in party_blocks(lines, row.supplier.name):
                for locator, text, method in block:
                    for code in USCC.findall(text.upper()):
                        if valid_uscc(code):
                            found.append(('supplier', 'uscc', code, place(code[2:8]), evidence(locator, text, method)))
                    for match in ADDRESS.finditer(text):
                        value = clip(match[1])
                        if len(value) >= 6:
                            found.append(('supplier', 'address', value, from_address(value), evidence(locator, text, method)))
        for locator, text, method in lines:
            for match in SITE.finditer(text):
                value = clip(match[1])
                if len(value) >= 4:
                    found.append(('site', 'site', value, from_address(value), evidence(locator, text, method)))
    return found


def key_of(subject, owner, source, value):
    return hashlib.sha256('|'.join([RULE, subject, str(owner), source, re.sub(r'\s+', '', value)]).encode()).hexdigest()


def scan(actor=None, rows=None):
    """Read the contract originals and record new candidates. Decided rows and earlier candidates stay as they are."""
    from .models import HistoricalContract, LocationEvidence
    rows = rows if rows is not None else HistoricalContract.objects.filter(state__in=('auto', 'confirmed')).select_related('supplier')
    observations = []
    for row in rows:
        for item in observe(row):
            observations.append((row, item))
    owners = defaultdict(set)
    for row, (subject, source, value, _, _) in observations:
        if subject == 'supplier':
            owners[(source, re.sub(r'\s+', '', value))].add(row.supplier_id)
    shared = {k for k, v in owners.items() if len(v) >= SHARED_LIMIT}
    counts = Counter()
    existing = set(LocationEvidence.objects.values_list('key', flat=True))
    with transaction.atomic():
        for row, (subject, source, value, where, evidence) in observations:
            if subject == 'supplier' and (source, re.sub(r'\s+', '', value)) in shared:
                counts['shared_dropped'] += 1
                continue
            if not where:
                counts['unresolved'] += 1
                continue
            owner = row.supplier_id if subject == 'supplier' else row.pk
            key = key_of(subject, owner, source, value)
            if key in existing:
                counts['known'] += 1
                continue
            existing.add(key)
            LocationEvidence.objects.create(
                key=key, subject=subject, supplier=row.supplier if subject == 'supplier' else row.supplier, historical=row,
                source=source, value=value[:300], division_code=where['code'], division_level=where['level'],
                province=where['province'], city=where['city'], district=where['district'], evidence=evidence, rule_version=RULE)
            counts['created_' + subject] += 1
        if actor is not None:
            import uuid
            from backend.core.models import AuditEvent
            AuditEvent.objects.create(actor=actor, operation='supplier.location.scan', entity_type='LocationEvidence',
                                      entity_id=uuid.uuid5(uuid.NAMESPACE_URL, RULE), idempotency_key=uuid.uuid4(), payload=dict(counts))
    return dict(counts)


# --- A person's decisions --------------------------------------------------------------------------
def can_decide(actor):
    from .services import supplier_scope
    return bool(actor and (actor.has_perm('suppliers.manage_supplier_records') or actor.has_perm('suppliers.review_business_master'))
                and supplier_scope(actor) is None)


def _log(actor, row, action, extra=None):
    from .models import SupplierChangeLog
    SupplierChangeLog.objects.create(actor=actor, action=action, object_type='LocationEvidence', object_id=row.pk,
                                     snapshot={'value': row.value, 'code': row.division_code, 'state': row.state, 'source': row.source, **(extra or {})})


def decide(actor, row, outcome, note=''):
    if not can_decide(actor):
        raise PermissionDenied('需要供应商管理员或主数据确认权限')
    if outcome not in ('confirmed', 'rejected'):
        raise ValidationError('只能确认或驳回')
    if row.state != 'candidate':
        raise ValidationError('该地域信息已处理，不可重复处理')
    with transaction.atomic():
        row.state, row.decided_by, row.decided_at, row.decision_note = outcome, actor, timezone.now(), (note or '').strip()[:500]
        row.save(update_fields=['state', 'decided_by', 'decided_at', 'decision_note'])
        _log(actor, row, 'location.' + outcome, {'note': row.decision_note})
    return row


def add_manual(actor, supplier, address, basis):
    """A place a person enters, with the document it rests on (营业执照、档案编号…); the address must name its province."""
    from .models import LocationEvidence
    if not can_decide(actor):
        raise PermissionDenied('需要供应商管理员或主数据确认权限')
    basis = (basis or '').strip()
    if len(basis) < 8:
        raise ValidationError('请写明依据（如营业执照、档案编号或原件位置），不少于 8 个字')
    where = from_address(address)
    if not where:
        raise ValidationError('地址须以省、直辖市或地级市名称开头，系统才能定位，例如“北京市海淀区…”')
    key = key_of('supplier', supplier.pk, 'manual', address)
    if LocationEvidence.objects.filter(key=key).exists():
        raise ValidationError('该地址已登记')
    with transaction.atomic():
        row = LocationEvidence.objects.create(
            key=key, subject='supplier', supplier=supplier, source='manual', value=address.strip()[:300], division_code=where['code'],
            division_level=where['level'], province=where['province'], city=where['city'], district=where['district'],
            evidence={'basis': basis[:300], 'method': 'MANUAL_ENTRY', 'rule': RULE}, state='confirmed', rule_version=RULE,
            decided_by=actor, decided_at=timezone.now(), decision_note=basis[:500])
        _log(actor, row, 'location.manual', {'basis': basis[:300]})
    return row


# --- Reading for the cockpit -----------------------------------------------------------------------
SOURCE_RANK = {'manual': 0, 'uscc': 1, 'address': 2}


def supplier_places(suppliers):
    """{supplier_id: best place} with its basis. Master data first (档案信用代码、档案地址), then confirmed evidence,
    then candidates. Rejected evidence is never used. state is 'confirmed' or 'candidate'."""
    from .models import LocationEvidence, SupplierProfile
    ids = [s.pk for s in suppliers]
    best = {}
    profiles = {p.supplier_id: p for p in SupplierProfile.objects.filter(supplier_id__in=ids)}
    for s in suppliers:
        if valid_uscc(s.unified_credit_code):
            where = place(s.unified_credit_code[2:8])
            if where:
                best[s.pk] = {**where, 'state': 'confirmed', 'basis': '供应商档案统一社会信用代码（登记机关所在地）', 'value': s.unified_credit_code, 'evidence': None}
                continue
        p = profiles.get(s.pk)
        for value in ((p.registered_address, '供应商档案注册地址'), (p.office_address, '供应商档案办公地址')) if p else ():
            where = from_address(value[0])
            if where:
                best[s.pk] = {**where, 'state': 'confirmed', 'basis': value[1], 'value': value[0], 'evidence': None}
                break
    rows = LocationEvidence.objects.filter(subject='supplier', supplier_id__in=ids).exclude(state='rejected')
    ranked = sorted(rows, key=lambda r: (r.state != 'confirmed', SOURCE_RANK.get(r.source, 9), {'district': 0, 'city': 1, 'province': 2}.get(r.division_level, 3)))
    for r in ranked:
        if r.supplier_id in best:
            continue
        where = place(r.division_code)
        if where:
            best[r.supplier_id] = {**where, 'state': r.state, 'basis': r.get_source_display() + ('' if r.state == 'confirmed' else ' · 原文提取待确认'),
                                   'value': r.value, 'evidence': {**r.evidence, 'id': str(r.pk)}}
    return best


def site_places(historical_ids):
    """{historical_id: place of the work} from the contract's own 工程地点 lines (confirmed first)."""
    from .models import LocationEvidence
    best = {}
    rows = LocationEvidence.objects.filter(subject='site', historical_id__in=historical_ids).exclude(state='rejected')
    for r in sorted(rows, key=lambda r: (r.state != 'confirmed', {'district': 0, 'city': 1, 'province': 2}.get(r.division_level, 3))):
        if r.historical_id not in best:
            where = place(r.division_code)
            if where:
                best[r.historical_id] = {**where, 'state': r.state, 'value': r.value, 'evidence': {**r.evidence, 'id': str(r.pk)}}
    return best


# --- Map boundaries --------------------------------------------------------------------------------
# All boundaries shown on the cockpit come from 天地图 (国家地理信息公共服务平台, cloudcenter.tianditu.gov.cn/
# administrativeDivision, 审图号 GS（2024）0650号, "该数据仅供地图可视化使用"), downloaded by an administrator into
# resources/geo/tianditu/ (properties: name, gb = 156 + six-digit GB/T 2260 code; EPSG:4490). There is no other
# boundary source and no fallback: a layer that fails its check is not drawn, and the page says why.
#   china   — one file with the 34 provincial regions (names and codes per GB/T 2260); 境界线 kept as lines;
#   beijing — Beijing's 16 districts, either one combined file or one file per district (as 天地图 downloads them),
#             merged here; every district exactly once, names and codes per GB/T 2260.
# Markers are placed at an interior point computed from these same polygons, so nothing on the map uses
# coordinates from another dataset.
TIANDITU = GEO / 'tianditu'
SOURCE = {'label': '天地图（国家地理信息公共服务平台）', 'approval': '审图号：GS（2024）0650号', 'crs': 'CGCS2000（EPSG:4490）',
          'use': '该数据仅供地图可视化使用'}
LAYER_LABELS = {'china': '全国省级边界', 'beijing': '北京区县边界'}
NAME_KEYS = ('name', 'NAME', 'Name', 'name_zh', 'qhmc', 'QHMC', '行政区名称')
LINE_FEATURES = ('境界线',)


def _code(props):
    """Six-digit division code from 天地图 'gb' (156 + code, optionally + 3 more digits)."""
    found = re.fullmatch(r'156(\d{6})(?:\d{3})?', str(props.get('gb') or ''))
    return found[1] if found else ''


def _polygons(data):
    return [f for f in data.get('features', []) if (f.get('geometry') or {}).get('type') in ('Polygon', 'MultiPolygon')]


def _files():
    return sorted(p for p in TIANDITU.glob('*') if p.suffix.lower() in ('.geojson', '.json') and p.is_file())


def _signature():
    return tuple((p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in _files())


@lru_cache(maxsize=4)
def _build(name, signature):
    """(GeoJSON dict or None, problem, files used) for one layer, from the files in the 天地图 folder."""
    table = divisions()
    expected = ({c for c, r in table.items() if r['level'] == 'province'} if name == 'china'
                else {c for c, r in table.items() if c.startswith('1101') and r['level'] == 'district'})
    found, lines, used, problems = {}, [], [], []
    for path in _files():
        try:
            data = json.loads(path.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError) as exc:
            problems.append(f'{path.name} 无法读取（{exc.__class__.__name__}）')
            continue
        if data.get('type') != 'FeatureCollection':
            continue
        crs = json.dumps(data.get('crs') or {})
        if crs != '{}' and '4490' not in crs:
            problems.append(f'{path.name} 坐标系不是 CGCS2000')
            continue
        hits = [f for f in _polygons(data) if _code(f.get('properties') or {}) in expected]
        # The national layer comes from a national file only; a single-province download (北京市 outline) is not
        # a second source of the same province.
        if not hits or (name == 'china' and len(hits) < 30):
            continue
        used.append(path.name)
        for feature in hits:
            code = _code(feature['properties'])
            if feature['properties'].get('name') != table[code]['name']:
                problems.append(f"{path.name}：{code} 名称为“{feature['properties'].get('name')}”，应为“{table[code]['name']}”")
            elif code in found and found[code]['geometry'] != feature['geometry']:
                problems.append(f'{table[code]["name"]} 在多个文件中边界不一致')
            found[code] = feature
        if name == 'china':
            lines += [f for f in data.get('features', []) if (f.get('properties') or {}).get('name') in LINE_FEATURES]
    missing = sorted(table[c]['name'] for c in expected - set(found))
    if missing:
        problems.append(f"缺少 {len(missing)} 个区划：{'、'.join(missing[:6])}{'…' if len(missing) > 6 else ''}")
    if problems:
        return None, '；'.join(problems), tuple(used)
    features = [found[c] for c in sorted(found)] + lines
    return {'type': 'FeatureCollection', 'features': features}, '', tuple(used)


def layer_source(name):
    data, problem, used = _build(name, _signature())
    return {'key': 'tianditu' if data else 'missing', **SOURCE, 'layer': LAYER_LABELS[name], 'files': list(used), 'note': problem}


def map_source():
    layers = {name: layer_source(name) for name in ('china', 'beijing')}
    return {'layers': layers, 'formal': all(l['key'] == 'tianditu' for l in layers.values()), **SOURCE}


def _ring_area(ring):
    return sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1])) / 2


def _distance(point, polygon):
    """Signed distance from a point to a polygon's edges (positive inside, holes respected)."""
    x, y = point
    inside, best = False, float('inf')
    for ring in polygon:
        for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
            if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / ((y2 - y1) or 1e-12) + x1:
                inside = not inside
            dx, dy = x2 - x1, y2 - y1
            t = max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / ((dx * dx + dy * dy) or 1e-12)))
            best = min(best, math.hypot(x - (x1 + t * dx), y - (y1 + t * dy)))
    return best if inside else -best


def _interior_point(geometry, precision=None):
    """A point well inside the largest polygon: the pole of inaccessibility, found by a cell search
    (Mapbox polylabel). Unlike the centroid it never lands outside a ring- or C-shaped region (Hebei)."""
    import heapq
    polys = geometry['coordinates'] if geometry['type'] == 'MultiPolygon' else [geometry['coordinates']]
    polygon = max(polys, key=lambda p: abs(_ring_area(p[0])) - sum(abs(_ring_area(h)) for h in p[1:]))
    xs = [c[0] for c in polygon[0]]
    ys = [c[1] for c in polygon[0]]
    x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
    size = min(x1 - x0, y1 - y0)
    if not size:
        return [round(x0, 6), round(y0, 6)]
    half = size / 2
    precision = precision or max(0.002, size / 100)   # ~1% of the region: invisible on the map, fast on large provinces
    queue = []

    def push(cx, cy, h):
        d = _distance((cx, cy), polygon)
        heapq.heappush(queue, (-(d + h * math.sqrt(2)), d, cx, cy, h))
    x = x0
    while x < x1:
        y = y0
        while y < y1:
            push(x + half, y + half, half)
            y += size
        x += size
    a = _ring_area(polygon[0])
    cx = sum((p[0] + q[0]) * (p[0] * q[1] - q[0] * p[1]) for p, q in zip(polygon[0], polygon[0][1:] + polygon[0][:1])) / (6 * a)
    cy = sum((p[1] + q[1]) * (p[0] * q[1] - q[0] * p[1]) for p, q in zip(polygon[0], polygon[0][1:] + polygon[0][:1])) / (6 * a)
    best = (_distance((cx, cy), polygon), cx, cy)
    while queue:
        bound, d, cx, cy, h = heapq.heappop(queue)
        if d > best[0]:
            best = (d, cx, cy)
        if -bound - best[0] <= precision:
            continue
        h /= 2
        for sx in (-h, h):
            for sy in (-h, h):
                push(cx + sx, cy + sy, h)
    return [round(best[1], 6), round(best[2], 6)]


@lru_cache(maxsize=4)
def _served(name, signature):
    data, problem, used = _build(name, signature)
    if not data:
        return None
    # The built layer is kept under the runtime folder, keyed by the files' names, sizes and times.
    from django.conf import settings
    key = hashlib.sha256(json.dumps([name, signature, RULE]).encode()).hexdigest()[:24]
    cache = Path(settings.WORKBENCH_ROOT) / 'map-boundaries' / f'{name}-{key}.json'
    try:
        return cache.read_text(encoding='utf-8')
    except OSError:
        pass
    for feature in data['features']:
        props = feature['properties']
        if not props.get('name'):
            props['name'] = next((props[k] for k in NAME_KEYS if props.get(k)), '')
        if (feature.get('geometry') or {}).get('type') in ('Polygon', 'MultiPolygon'):
            props['code'] = _code(props)
            props['cp'] = _interior_point(feature['geometry'])
    body = json.dumps(data, ensure_ascii=False, separators=(',', ':'))
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(body, encoding='utf-8')
    except OSError:
        pass
    return body


def boundary(name):
    """The layer's GeoJSON (official data only), or None when it did not pass its check."""
    return _served(name, _signature())


def boundary_version():
    signature = _signature()
    return max((mtime for _, _, mtime in signature), default=0) / 1e9
