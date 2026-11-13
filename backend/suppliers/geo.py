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
    """GB/T 2260 divisions with centre coordinates (DataV GeoAtlas list), by six-digit code."""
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
# Official boundaries come from 天地图 (codes in 'gb' as 156 + six-digit GB/T 2260 code) (国家地理信息公共服务平台, cloudcenter.tianditu.gov.cn/administrativeDivision,
# 审图号 GS（2024）0650号, "该数据仅供地图可视化使用"), downloaded by an administrator into resources/geo/tianditu/.
# Each layer is chosen on its own and only after its content is checked:
#   china   — 34 provincial polygons whose GB codes and names match GB/T 2260 (境界线 features kept as lines);
#   beijing — Beijing's districts (at least 10 polygons with codes 15611xxxx); a file with only the city outline
#             cannot drive the district drill-down, so that layer stays on DataV until a district file is placed.
# DataV.GeoAtlas (AMap data, "仅供学习交流") is the fallback and is labelled as an internal schematic.
TIANDITU = GEO / 'tianditu'
OFFICIAL_FILES = {'china': ('china.json', 'china.geojson'), 'beijing': ('beijing.json', 'beijing.geojson', 'beijingshi.geojson')}
DATAV_FILES = {'china': GEO / 'china-100000.json', 'beijing': GEO / 'beijing-110000.json'}
LAYER_LABELS = {'china': '全国省级边界', 'beijing': '北京区县边界'}
TIANDITU_SOURCE = {'label': '天地图（国家地理信息公共服务平台）', 'approval': '审图号：GS（2024）0650号', 'crs': 'CGCS2000'}
DATAV_SOURCE = {'label': 'DataV.GeoAtlas 示意（数据来自高德开放平台，仅供学习交流）', 'approval': '', 'crs': 'GCJ-02'}
NAME_KEYS = ('name', 'NAME', 'Name', 'name_zh', 'qhmc', 'QHMC', '行政区名称')
LINE_FEATURES = ('境界线',)


def _code(props):
    """Six-digit division code from 天地图 'gb' (156 + code + 000) or DataV 'adcode'."""
    found = re.fullmatch(r'156(\d{6})(?:\d{3})?', str(props.get('gb') or ''))
    if found:
        return found[1]
    code = str(props.get('adcode') or '')
    return code if re.fullmatch(r'\d{6}', code) else ''


@lru_cache(maxsize=8)
def _check(name, path, mtime):
    """Why an official file cannot be used for a layer ('' when it can)."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError) as exc:
        return f'无法读取：{exc}'
    if data.get('type') != 'FeatureCollection':
        return '不是 GeoJSON FeatureCollection'
    table = divisions()
    polygons = [f for f in data.get('features', []) if (f.get('geometry') or {}).get('type') in ('Polygon', 'MultiPolygon')]
    if name == 'china':
        provinces = [f for f in polygons if _code(f.get('properties') or {}).endswith('0000')]
        wrong = [f['properties'].get('name') for f in provinces if table.get(_code(f['properties']), {}).get('name') != f['properties'].get('name')]
        if len(provinces) < 34 or wrong:
            return f'省级区划 {len(provinces)} 个，名称或代码不符 {len(wrong)} 个'
        return ''
    districts = [f for f in polygons if _code(f.get('properties') or {}).startswith('1101')]
    if len(districts) < 10:
        return f'只有 {len(polygons)} 个面要素（需要北京各区县边界，请在天地图选择“北京市 / 县”下载）'
    wrong = [f['properties'].get('name') for f in districts if table.get(_code(f['properties']), {}).get('name') != f['properties'].get('name')]
    return f'区县名称或代码不符 {len(wrong)} 个' if wrong else ''


def layer_source(name):
    """{'key', 'path', 'label', 'approval', 'crs', 'note'} for one map layer."""
    notes = []
    for filename in OFFICIAL_FILES[name]:
        path = TIANDITU / filename
        if path.is_file():
            problem = _check(name, str(path), path.stat().st_mtime)
            if not problem:
                return {'key': 'tianditu', 'path': path, **TIANDITU_SOURCE, 'note': ''}
            notes.append(f'{filename}：{problem}')
    return {'key': 'datav', 'path': DATAV_FILES[name], **DATAV_SOURCE, 'note': '；'.join(notes)}


def map_source():
    """Per-layer sources for the page footer; formal only when every layer is official."""
    layers = {}
    for name in ('china', 'beijing'):
        src = layer_source(name)
        layers[name] = {k: v for k, v in src.items() if k != 'path'} | {'layer': LAYER_LABELS[name]}
    return {'layers': layers, 'formal': all(l['key'] == 'tianditu' for l in layers.values()),
            'key': 'tianditu' if all(l['key'] == 'tianditu' for l in layers.values()) else
                   ('mixed' if any(l['key'] == 'tianditu' for l in layers.values()) else 'datav')}


def _ring(ring):
    """Signed area and area-weighted centre sums of one ring."""
    a = cx = cy = 0.0
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        cross = x1 * y2 - x2 * y1
        a += cross
        cx += (x1 + x2) * cross
        cy += (y1 + y2) * cross
    return a, cx, cy


def _inside(point, ring):
    x, y, hit = point[0], point[1], False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            hit = not hit
    return hit


def _centroid(geometry, fallback=None):
    """Centre of the largest polygon with its holes taken out (Hebei without Beijing and Tianjin). When that point
    falls outside the region (a ring-shaped province), the division's own centre is used instead."""
    polys = geometry['coordinates'] if geometry['type'] == 'MultiPolygon' else [geometry['coordinates']]
    best, best_area = None, 0.0
    for poly in polys:
        outer = _ring(poly[0])
        sign = 1 if outer[0] >= 0 else -1
        a, cx, cy = outer[0] * sign, outer[1] * sign, outer[2] * sign
        for hole in poly[1:]:
            h = _ring(hole)
            hs = 1 if h[0] >= 0 else -1
            a, cx, cy = a - h[0] * hs, cx - h[1] * hs, cy - h[2] * hs
        if a > best_area:
            point = [round(cx / (3 * a), 6), round(cy / (3 * a), 6)]
            best_area, best = a, (point, poly)
    if not best:
        return fallback
    point, poly = best
    if _inside(point, poly[0]) and not any(_inside(point, hole) for hole in poly[1:]):
        return point
    return fallback or point


@lru_cache(maxsize=8)
def boundary_json(path, mtime):
    """GeoJSON whose region features carry properties.name, properties.code and a centre 'cp' computed from the
    file itself, so the cockpit's markers sit in the same coordinate system as the boundaries."""
    data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    data.pop('crs', None)
    for feature in data.get('features', []):
        props = feature.get('properties') or {}
        feature['properties'] = props
        if not props.get('name'):
            props['name'] = next((props[k] for k in NAME_KEYS if props.get(k)), '')
        geometry = feature.get('geometry') or {}
        if geometry.get('type') in ('Polygon', 'MultiPolygon'):
            props['code'] = _code(props)
            if not props.get('cp'):
                where = place(props['code']) if props['code'] else None
                anchor = [where['lng'], where['lat']] if where else None
                # Provinces: the division centre (seat of government), as on common administrative maps and clear of
                # neighbours (Hebei's geometric centre lies next to Beijing); districts: the shape's own centre.
                if anchor and props['code'].endswith('0000'):
                    props['cp'] = anchor
                else:
                    props['cp'] = props.get('center') or _centroid(geometry, anchor)
    return json.dumps(data, ensure_ascii=False, separators=(',', ':'))


def boundary(name):
    path = layer_source(name)['path']
    return boundary_json(str(path), path.stat().st_mtime)
