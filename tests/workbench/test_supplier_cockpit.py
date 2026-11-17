"""供应商智能驾驶舱: location evidence, aggregation honesty, access scoping, Q&A and the assistant tool."""
import hashlib
import json
import tempfile
import zipfile
from decimal import Decimal
from pathlib import Path
from xml.sax.saxutils import escape

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase, override_settings

from backend.core.document_models import DocumentAccessRule
from backend.core.models import CaseCluster, SourceAsset, SourceOccurrence
from backend.suppliers import cockpit, geo, insight
from backend.suppliers.models import (HistoricalContract, LocationEvidence, Supplier, SupplierAccess, SupplierContract,
                                      SupplierProject)

# Check characters computed with the GB 32100-2015 weights (see geo.valid_uscc).
CODE_HAIDIAN = '91110108MA00000000'
CODE_SHANGHAI = '91310115MA00000000'
CODE_OWNER = '91110108768463133X'


def with_check(code17):
    chars = geo.USCC_CHARS
    total = sum(chars.index(ch) * w for ch, w in zip(code17, geo.USCC_WEIGHTS))
    return code17 + chars[(31 - total % 31) % 31]


def docx(path, paragraphs):
    body = ''.join('<w:p><w:r><w:t>%s</w:t></w:r></w:p>' % escape(p) for p in paragraphs)
    xml = ('<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           '<w:body>%s</w:body></w:document>' % body)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        archive.writestr('word/document.xml', xml)
    return hashlib.sha256(path.read_bytes()).hexdigest()


class GeoRuleTests(TestCase):
    def test_credit_code_check_character(self):
        good = with_check('91110108MA0000000')
        self.assertTrue(geo.valid_uscc(good))
        bad = good[:-1] + ('0' if good[-1] != '0' else '1')
        self.assertFalse(geo.valid_uscc(bad))
        self.assertFalse(geo.valid_uscc('123'))

    def test_division_codes_and_addresses(self):
        self.assertEqual(geo.place('110108')['district'], '海淀区')
        self.assertEqual(geo.place('310115')['province'], '上海市')
        self.assertEqual(geo.place('110228')['province'], '北京市')        # obsolete county code falls back to its province
        self.assertIsNone(geo.place('990000'))
        where = geo.from_address('北京市海淀区科学院南路2号')
        self.assertEqual((where['province'], where['district']), ('北京市', '海淀区'))
        self.assertEqual(geo.from_address('上海嘉定区兴顺路555号')['district'], '嘉定区')
        self.assertEqual(geo.from_address('江苏省苏州市工业园区')['city'], '苏州市')
        self.assertIsNone(geo.from_address('朝阳区某路1号'))                  # a bare district name is ambiguous: never resolved
        self.assertIsNone(geo.from_address('北京某某科技有限公司'.replace('北京', '')))


class CockpitFixture:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        override = override_settings(WORKBENCH_ROOT=self.root)
        override.enable()
        self.addCleanup(override.disable)
        User = get_user_model()
        self.admin = User.objects.create_superuser('cockpit-admin', password='fixture-only')
        self.a = Supplier.objects.create(supplier_code='S-A', name='北京甲机电工程有限公司')
        self.b = Supplier.objects.create(supplier_code='S-B', name='迅捷（中国）电梯有限公司')
        self.c = Supplier.objects.create(supplier_code='S-C', name='上海丙清洁服务有限公司')
        self.folder_a = self.root / 'document-library' / 'A'
        self.folder_b = self.root / 'document-library' / 'B'
        self.code_a = with_check('91110108MA0000001')
        self.code_c = with_check('91310115MA0000002')
        owner = with_check('91110108768463133')
        party = lambda name, code, address: ['乙方：' + name, '统一社会信用代码：' + code, '地址：' + address]
        owner_block = ['甲方：融科物业投资有限公司', '统一社会信用代码：' + owner, '地址：北京市海淀区科学院南路2号融科资讯中心']
        self.rows = []
        specs = [(self.a, self.folder_a, '设备设施中心/2025年/RK-1 冷水机组维保', 2025, Decimal('300000'), 'extracted', party(self.a.name, self.code_a, '北京市海淀区中关村大街1号')),
                 (self.a, self.folder_a, '设备设施中心/2026年/RK-2 冷却塔维保', 2026, Decimal('1200000'), 'extracted', party(self.a.name, self.code_a, '北京市海淀区中关村大街1号')),
                 (self.b, self.folder_b, '设备设施中心/2025年/RK-3 电梯维保', 2025, None, 'missing', party(self.b.name, '', '')),
                 (self.c, self.folder_b, 'A座装修改造/001 卫生间改造', 2024, Decimal('500000'), 'extracted', party(self.c.name, self.code_c, '上海市浦东新区张江路1号'))]
        for i, (supplier, folder, title, year, amount, state, block) in enumerate(specs):
            path = folder / f'合同{i}.docx'
            sha = docx(path, ['工程地点：北京市海淀区科学院南路2号融科资讯中心A座'] + owner_block + [x for x in block if not x.endswith('：')])
            row = HistoricalContract.objects.create(
                key=f'k{i}', code=f'RK-{i}', title=title.split('/')[-1], folder=title, kind='purchase', state='confirmed', supplier=supplier,
                sources=[{'path': str(path), 'sha256': sha, 'extension': '.docx'}], rule_version='test', amount_state=state,
                extracted_amount=amount, amount_year=year, amount_evidence={'snippet': '合同总价：%s 元' % amount} if amount else {})
            self.rows.append(row)
        # One verified ledger contract: the formal amount, never added to the extracted ones.
        project = SupplierProject.objects.create(project_code='P1', name='融科资讯中心')
        from datetime import date
        SupplierContract.objects.create(contract_number='HT-1', title='正式合同', supplier=self.a, project=project, signed_date=date(2025, 3, 1),
                                        base_amount=Decimal('88000'), record_state='verified', evidence_reference='档案 HT-1 原件第1页')


@override_settings(WORKBENCH_MODE='registry')
class CockpitTests(CockpitFixture, TestCase):
    # --- extraction --------------------------------------------------------------------------------
    def test_scan_reads_party_block_and_site_never_the_owner(self):
        counts = geo.scan(self.admin)
        self.assertGreaterEqual(counts.get('created_supplier', 0), 3)
        mine = LocationEvidence.objects.filter(subject='supplier', supplier=self.a)
        self.assertTrue(mine.filter(source='uscc', value=self.code_a, district='海淀区').exists())
        self.assertTrue(mine.filter(source='address', district='海淀区').exists())
        self.assertTrue(LocationEvidence.objects.filter(subject='supplier', supplier=self.c, province='上海市').exists())
        # The owner's code sits in 甲方's block, before the supplier's name: it is never attributed.
        self.assertFalse(LocationEvidence.objects.filter(value__startswith='91110108768463133').exists())
        self.assertFalse(LocationEvidence.objects.filter(subject='supplier', supplier=self.b).exists())
        self.assertEqual(LocationEvidence.objects.filter(subject='site').count(), 4)
        self.assertFalse(LocationEvidence.objects.filter(state='confirmed').exists())
        row = mine.first()
        self.assertEqual(row.evidence['sha256'], self.rows[0].sources[0]['sha256'])
        self.assertIn('locator', row.evidence)

    def test_changed_file_is_not_read_and_rescan_keeps_decisions(self):
        path = Path(self.rows[3].sources[0]['path'])
        path.write_bytes(path.read_bytes() + b'changed')
        geo.scan()
        self.assertFalse(LocationEvidence.objects.filter(supplier=self.c, subject='supplier').exists())
        row = LocationEvidence.objects.filter(supplier=self.a, source='uscc').first()
        geo.decide(self.admin, row, 'confirmed', '核对营业执照')
        geo.scan()
        row.refresh_from_db()
        self.assertEqual(row.state, 'confirmed')
        with self.assertRaises(ValidationError):
            geo.decide(self.admin, row, 'rejected')

    def test_shared_code_is_dropped(self):
        shared = with_check('91110105MA0000009')
        for i, s in enumerate((self.a, self.b, self.c)):
            path = self.root / 'document-library' / 'S' / f'共{i}.docx'
            sha = docx(path, ['乙方：' + s.name, '统一社会信用代码：' + shared])
            HistoricalContract.objects.create(key=f's{i}', title='共', folder='x', kind='purchase', state='confirmed', supplier=s,
                                              sources=[{'path': str(path), 'sha256': sha, 'extension': '.docx'}], rule_version='t')
        counts = geo.scan()
        self.assertGreaterEqual(counts['shared_dropped'], 3)
        self.assertFalse(LocationEvidence.objects.filter(value=shared).exists())

    def test_decisions_need_permission_and_manual_entry_needs_basis(self):
        geo.scan()
        clerk = get_user_model().objects.create_user('clerk')
        clerk.user_permissions.add(Permission.objects.get(codename='view_supplier'))
        row = LocationEvidence.objects.filter(state='candidate').first()
        with self.assertRaises(PermissionDenied):
            geo.decide(clerk, row, 'confirmed')
        with self.assertRaises(ValidationError):
            geo.add_manual(self.admin, self.b, '北京市朝阳区建国路1号', '短')
        with self.assertRaises(ValidationError):
            geo.add_manual(self.admin, self.b, '朝阳区建国路1号', '营业执照住所栏（2024年版）')
        made = geo.add_manual(self.admin, self.b, '北京市朝阳区建国路1号', '营业执照住所栏（2024年版）')
        self.assertEqual((made.state, made.district, made.decided_by), ('confirmed', '朝阳区', self.admin))
        self.assertEqual(geo.supplier_places([self.b])[self.b.pk]['state'], 'confirmed')

    # --- aggregation -------------------------------------------------------------------------------
    def test_amounts_are_kept_apart_and_missing_is_not_zero(self):
        geo.scan()
        d = cockpit.build(self.admin, {})
        k = d['kpis']
        self.assertEqual(k['contracts'], 4)
        self.assertEqual(Decimal(k['extracted_amount']), Decimal('2000000'))
        self.assertEqual(k['extracted_n'], 3)
        self.assertEqual(k['amount_missing_n'], 1)
        self.assertEqual(Decimal(k['verified_amount']), Decimal('88000'))
        self.assertEqual(k['located'], 2)
        self.assertEqual(k['located_confirmed'], 0)
        a = next(r for r in d['ranking'] if r['name'] == self.a.name)
        self.assertEqual(Decimal(a['extracted']), Decimal('1500000'))
        self.assertEqual(Decimal(a['verified']), Decimal('88000'))
        self.assertEqual(d['concentration']['top1'], '75.0')
        self.assertTrue(any(x['kind'] == 'change' and self.a.name in x['title'] for x in d['alerts']))   # 30万 -> 120万
        self.assertTrue(any(x['kind'] == 'evaluation' or '履约评价' in x['title'] for x in d['alerts']))
        self.assertEqual({p['name'] for p in d['geo']['provinces']}, {'北京市', '上海市'})
        self.assertTrue(d['geo']['flows'])       # 上海 supplier -> 海淀 site, both from the originals

    def test_small_selection_raises_no_concentration_alert(self):
        d = cockpit.build(self.admin, {'line': '设备设施中心'})
        self.assertLess(d['concentration']['suppliers'], cockpit.CONCENTRATION_MIN)
        self.assertFalse([a for a in d['alerts'] if a['kind'] == 'concentration'])

    def test_simulation_records_never_count(self):
        from datetime import date
        sim = Supplier.objects.create(supplier_code='SIM', name='【模拟】验收演示供应商有限公司')
        project = SupplierProject.objects.get(project_code='P1')
        SupplierContract.objects.create(contract_number='SIMULATION-ACCEPT-01', title='模拟合同', supplier=sim, project=project,
                                        signed_date=date(2025, 1, 1), base_amount=Decimal('100000'), record_state='verified', evidence_reference='模拟验收记录 SIM-01')
        d = cockpit.build(self.admin, {})
        self.assertEqual(Decimal(d['kpis']['verified_amount']), Decimal('88000'))   # the real verified contract only
        self.assertEqual(d['kpis']['suppliers_total'], 3)
        self.assertIn('已排除 1 条', d['notes']['simulation'])

    def test_filters(self):
        d = cockpit.build(self.admin, {'year_from': '2025', 'year_to': '2025', 'line': '设备设施中心'})
        self.assertEqual(d['kpis']['contracts'], 2)
        d = cockpit.build(self.admin, {'supplier': str(self.c.pk)})
        self.assertEqual(d['kpis']['suppliers'], 1)
        self.assertEqual(Decimal(d['kpis']['verified_amount']), 0)
        geo.scan()
        d = cockpit.build(self.admin, {'province': '上海市'})
        self.assertEqual([r['name'] for r in d['ranking']], [self.c.name])

    def test_supplier_limited_account_sees_only_its_supplier(self):
        user = get_user_model().objects.create_user('supplier-user')
        user.user_permissions.add(Permission.objects.get(codename='view_supplier'))
        SupplierAccess.objects.create(user=user, supplier=self.c)
        d = cockpit.build(user, {})
        self.assertEqual([r['name'] for r in d['ranking']], [self.c.name])
        self.assertIsNone(cockpit.profile(user, self.a.pk))
        answer = insight.answer(user, '北京甲机电合作历史')
        self.assertNotIn(self.a.name, json.dumps(answer, ensure_ascii=False))

    def test_pages_and_json(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get('/suppliers/'), '融科供应商智能驾驶舱')
        data = self.client.get('/suppliers/cockpit/data/').json()
        self.assertEqual(data['kpis']['contracts'], 4)
        self.assertEqual(self.client.get(f'/suppliers/cockpit/profile/{self.a.pk}/').json()['metrics']['contracts'], 2)
        r = self.client.post('/suppliers/cockpit/ask/', data=json.dumps({'question': '合作金额前3的供应商'}), content_type='application/json')
        self.assertEqual(r.json()['intent'], 'ranking')
        self.assertEqual(self.client.get('/suppliers/cockpit/locations/').status_code, 200)
        self.assertEqual(self.client.get('/suppliers/ledger-stats/').status_code, 200)
        self.assertEqual(self.client.get('/suppliers/cockpit/assets/geo/beijing.json').status_code, 200)
        self.assertEqual(self.client.get('/suppliers/cockpit/assets/geo/other.json').status_code, 404)

    def test_questions(self):
        self.assertEqual(insight.answer(self.admin, '迅捷电梯的合作情况')['intent'], 'supplier')
        self.assertIn(self.b.name, insight.answer(self.admin, '迅捷电梯的合作情况')['title'])
        self.assertEqual(insight.years_of('近三年趋势')[1] - insight.years_of('近三年趋势')[0], 2)
        r = insight.answer(self.admin, '供应商集中度如何')
        self.assertIn('HHI', r['text'])
        r = insight.answer(self.admin, '不存在的清单单价对比')
        self.assertIn('没有', r['text'])
        self.assertFalse(r.get('table'))

    def test_questions_about_a_place(self):
        geo.scan()
        r = insight.answer(self.admin, '上海的供应商有哪些')
        self.assertEqual((r['intent'], r['filters']['province']), ('place', '上海市'))
        self.assertEqual([row[0] for row in r['table']['rows']], [self.c.name])
        self.assertIn('待确认', r['text'])
        r = insight.answer(self.admin, '海淀区合作金额前5')
        self.assertEqual((r['filters']['province'], r['filters']['district']), ('北京市', '海淀区'))
        self.assertEqual([row[0] for row in r['table']['rows']], [self.a.name])
        r = insight.answer(self.admin, '四川省的供应商有哪些')
        self.assertIn('暂无有地域依据', r['text'])
        self.assertFalse(r.get('table'))
        # A place inside a supplier's own name is not a place filter.
        self.assertEqual(insight.answer(self.admin, '北京甲机电合作历史')['filters']['province'], '')

    def test_assistant_tool_runs_in_scope(self):
        from backend.assistant import tools
        out = tools.run('supplier_insight', {'actor': self.admin, 'can_sql': False}, {'q': '合作金额前5的供应商'})
        self.assertIn('answer', out)
        self.assertIn('未经核实', out['note'])


class PermissionFixture:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        override = override_settings(WORKBENCH_ROOT=self.root)
        override.enable()
        self.addCleanup(override.disable)
        User = get_user_model()
        self.admin = User.objects.create_superuser('perm-admin', password='fixture-only')
        self.viewer = User.objects.create_user('perm-viewer')
        self.viewer.user_permissions.add(Permission.objects.get(codename='view_supplier'))
        self.a = Supplier.objects.create(supplier_code='S-A', name='北京甲机电工程有限公司')
        self.b = Supplier.objects.create(supplier_code='S-B', name='北京乙电梯有限公司')
        project = CaseCluster.objects.create(key='p', name='项目', kind='project')
        self.folder_a = self.root / 'document-library' / 'A'
        self.folder_b = self.root / 'document-library' / 'B'
        for i, (s, folder) in enumerate(((self.a, self.folder_a), (self.b, self.folder_b))):
            path = folder / f'合同{i}.docx'
            sha = docx(path, ['乙方：' + s.name])
            asset = SourceAsset.objects.create(sha256=sha, size_bytes=path.stat().st_size, extension='.docx')
            SourceOccurrence.objects.create(asset=asset, cluster=project, registry_namespace='synthetic', registry_id=str(i), original_path=str(path))
            HistoricalContract.objects.create(key=f'd{i}', title=f'合同{i}', folder='设备设施中心/2025年/合同', kind='purchase', state='confirmed', supplier=s,
                                              sources=[{'path': str(path), 'sha256': sha, 'extension': '.docx'}], rule_version='t',
                                              amount_state='extracted', extracted_amount=Decimal('1000') * (i + 1), amount_year=2025)

    def grant(self, actions, folder):
        DocumentAccessRule.objects.create(user=self.viewer, actions=actions, effect='allow', reason='测试', created_by=self.admin, folder=str(folder))


@override_settings(DOCUMENT_PERMISSIONS_ENABLED=True, WORKBENCH_MODE='registry')
class CockpitDocumentPermissionTests(PermissionFixture, TestCase):
    """Non-administrators see only contracts whose registered files they may open (preview), or read with AI (ai)."""

    def test_no_grant_sees_nothing(self):
        d = cockpit.build(self.viewer, {})
        self.assertTrue(d['limited'])
        self.assertEqual(d['kpis']['contracts'], 0)
        self.assertEqual(cockpit.build(self.admin, {})['kpis']['contracts'], 2)

    def test_missing_declared_source_cannot_disclose_contract_amount(self):
        self.grant(['search', 'preview', 'copy'], self.folder_a)
        row = HistoricalContract.objects.get(key='d0')
        row.sources.append({'path':str(self.folder_b/'未登记保密附件.docx'), 'sha256':'f'*64})
        row.save()
        self.assertEqual(cockpit.build(self.viewer, {})['kpis']['contracts'], 0)

    def test_folder_grant_scopes_every_number_and_link(self):
        self.grant(['search', 'preview', 'copy'], self.folder_a)
        d = cockpit.build(self.viewer, {})
        self.assertEqual([r['name'] for r in d['ranking']], [self.a.name])
        self.assertEqual(d['ranking'][0]['url'], '')            # no links into unscoped legacy pages
        self.assertIsNone(cockpit.profile(self.viewer, self.b.pk))
        # The assistant needs the separate ai grant.
        self.assertEqual(cockpit.Scope(self.viewer, 'ai').rows, [])
        self.grant(['ai'], self.folder_a)
        self.assertEqual(len(cockpit.Scope(self.viewer, 'ai').rows), 1)

    def test_routes_for_scoped_accounts(self):
        self.grant(['search', 'preview', 'copy'], self.folder_a)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get('/suppliers/').status_code, 200)
        self.assertEqual(self.client.get('/suppliers/cockpit/data/').json()['kpis']['contracts'], 1)
        self.assertEqual(self.client.get('/suppliers/cockpit/locations/').status_code, 403)
        outsider = get_user_model().objects.create_user('no-supplier-perm')
        self.client.force_login(outsider)
        self.assertEqual(self.client.get('/suppliers/cockpit/data/').status_code, 403)


@override_settings(WORKBENCH_MODE='registry')
class CockpitDeliveryTests(CockpitFixture, TestCase):
    """Delivery checks: three-state trust band, boundary source, asset versioning."""

    def test_trust_band_keeps_confirmed_candidate_and_missing_apart(self):
        geo.scan()
        trust = {t['key']: t for t in cockpit.build(self.admin, {})['trust']}
        self.assertEqual((trust['amount']['ok'], trust['amount']['cand'], trust['amount']['miss']), (1, 3, 1))
        self.assertEqual((trust['location']['ok'], trust['location']['cand'], trust['location']['miss']), (0, 2, 1))
        self.assertEqual(trust['quotes']['ok'], 0)                      # Excel rows are never shown as approved
        self.assertEqual(trust['evaluation']['ok'], 0)
        row = LocationEvidence.objects.filter(supplier=self.a, source='uscc').first()
        geo.decide(self.admin, row, 'confirmed', '营业执照核对')
        trust = {t['key']: t for t in cockpit.build(self.admin, {})['trust']}
        self.assertEqual((trust['location']['ok'], trust['location']['cand']), (1, 1))

    def tianditu_file(self, folder, filename, codes, lines=0, rename=None):
        """A file in 天地图's download format: properties {name, gb: 156+code}, EPSG:4490 crs, 境界线 as lines."""
        table = geo.divisions()
        square = lambda x, y: [[[[x, y], [x + 1, y], [x + 1, y + 1], [x, y + 1], [x, y]]]]
        features = [{'type': 'Feature', 'properties': {'name': (rename or {}).get(c, table[c]['name']), 'gb': '156' + c},
                     'geometry': {'type': 'MultiPolygon', 'coordinates': square(i, i)}} for i, c in enumerate(codes)]
        features += [{'type': 'Feature', 'properties': {'name': '境界线', 'gb': ''},
                      'geometry': {'type': 'MultiLineString', 'coordinates': [[[110, 10], [111, 11]]]}} for _ in range(lines)]
        data = {'type': 'FeatureCollection', 'crs': {'type': 'name', 'properties': {'name': 'urn:ogc:def:crs:EPSG::4490'}}, 'features': features}
        (folder / filename).write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')

    def official_folder(self):
        folder = self.root / 'tianditu'
        folder.mkdir()
        table = geo.divisions()
        provinces = sorted(c for c, r in table.items() if r['level'] == 'province')
        districts = sorted(c for c, r in table.items() if c.startswith('1101') and r['level'] == 'district')
        self.assertEqual((len(provinces), len(districts)), (34, 16))
        return folder, provinces, districts

    def test_only_official_boundaries_are_served(self):
        from unittest.mock import patch
        folder, provinces, districts = self.official_folder()
        with patch.object(geo, 'TIANDITU', folder):
            # Nothing placed: no map at all, never another source.
            src = geo.map_source()
            self.assertEqual((src['layers']['china']['key'], src['layers']['beijing']['key'], src['formal']), ('missing', 'missing', False))
            self.assertIsNone(geo.boundary('china'))
            self.tianditu_file(folder, 'china.geojson', provinces, lines=8)
            self.tianditu_file(folder, 'beijingshi.geojson', ['110000'])           # city outline: neither layer uses it
            # Single-province downloads (other provinces are filtered at province level only) never form a layer.
            self.tianditu_file(folder, '江苏省_省.geojson', ['320000'])
            self.tianditu_file(folder, '上海市_市.geojson', ['310000'])
            # One file per district, as 天地图 downloads them, merged into one layer.
            for code in districts[:15]:
                self.tianditu_file(folder, f'{code}_县.geojson', [code])
            src = geo.map_source()
            self.assertEqual(src['layers']['china']['key'], 'tianditu')
            self.assertEqual(src['layers']['china']['files'], ['china.geojson'])
            self.assertEqual(src['layers']['beijing']['key'], 'missing')
            self.assertIn('缺少 1 个区划', src['layers']['beijing']['note'])
            self.tianditu_file(folder, f'{districts[15]}_县.geojson', [districts[15]])
            src = geo.map_source()
            self.assertEqual((src['layers']['beijing']['key'], src['formal']), ('tianditu', True))
            self.assertEqual(len(src['layers']['beijing']['files']), 16)
            self.assertIn('GS（2024）0650', src['approval'])
            beijing = json.loads(geo.boundary('beijing'))
            self.assertEqual(sorted(f['properties']['code'] for f in beijing['features']), districts)
            self.assertEqual(set(src['layers']), {'china', 'beijing'})
            self.assertEqual(src['layers']['china']['files'], ['china.geojson'])
            china = json.loads(geo.boundary('china'))
            self.assertEqual(sum(f['properties']['name'] == '境界线' for f in china['features']), 8)
            for feature in china['features'] + beijing['features']:
                if feature['properties'].get('code'):
                    x, y = feature['properties']['cp']
                    ring = feature['geometry']['coordinates'][0][0]
                    self.assertTrue(min(c[0] for c in ring) < x < max(c[0] for c in ring) and min(c[1] for c in ring) < y < max(c[1] for c in ring))
            # A district drawn differently in two files, or a wrong name, is refused rather than shown.
            self.tianditu_file(folder, 'extra.geojson', [districts[0]])
            Path(folder / 'extra.geojson').write_text(Path(folder / 'extra.geojson').read_text(encoding='utf-8').replace('[[[[0, 0]', '[[[[0, 0.5]'), encoding='utf-8')
            self.tianditu_file(folder, 'extra.geojson', [districts[0]])
            data = json.loads((folder / 'extra.geojson').read_text(encoding='utf-8'))
            data['features'][0]['geometry']['coordinates'][0][0][1] = [9, 9]
            (folder / 'extra.geojson').write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
            self.assertIn('边界不一致', geo.map_source()['layers']['beijing']['note'])
            (folder / 'extra.geojson').unlink()
            self.tianditu_file(folder, 'china.geojson', provinces, rename={provinces[0]: '某某省'})
            self.assertEqual(geo.map_source()['layers']['china']['key'], 'missing')

    def test_failed_layer_is_reported_not_replaced(self):
        from unittest.mock import patch
        folder, provinces, districts = self.official_folder()
        self.client.force_login(self.admin)
        with patch.object(geo, 'TIANDITU', folder):
            r = self.client.get('/suppliers/cockpit/assets/geo/beijing.json')
            self.assertEqual(r.status_code, 503)
            self.assertIn('未通过校验', r.json()['error'])
            page = self.client.get('/suppliers/').content.decode()
            self.assertIn('北京区县边界未显示', page)
            self.tianditu_file(folder, 'china.geojson', provinces, lines=8)
            for code in districts:
                self.tianditu_file(folder, f'{code}_县.geojson', [code])
            page = self.client.get('/suppliers/').content.decode()
            self.assertIn('审图号：GS（2024）0650号', page)
            self.assertNotIn('未显示', page)
            self.assertEqual(self.client.get('/suppliers/cockpit/assets/geo/beijing.json').status_code, 200)

    def test_map_api_carries_no_coordinates(self):
        geo.scan()
        g = cockpit.build(self.admin, {})['geo']
        for item in g['provinces'] + g['points'] + g['sites'] + g['flows']:
            self.assertFalse({'lng', 'lat', 'coords'} & set(item))

    def test_page_versions_its_scripts(self):
        self.client.force_login(self.admin)
        page = self.client.get('/suppliers/').content.decode()
        self.assertRegex(page, r'cockpit\.js\?v=[0-9a-f]+')
        self.assertRegex(page, r'geo/china\.json\?v=[0-9a-f]+')


@override_settings(DOCUMENT_PERMISSIONS_ENABLED=True, WORKBENCH_MODE='registry')
class CockpitRevocationTests(PermissionFixture, TestCase):
    def test_revoking_a_grant_removes_data_profile_answers_and_ai_at_once(self):
        self.grant(['search', 'preview', 'copy', 'ai'], self.folder_a)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get('/suppliers/cockpit/data/').json()['kpis']['contracts'], 1)
        self.assertEqual(self.client.get(f'/suppliers/cockpit/profile/{self.a.pk}/').status_code, 200)
        DocumentAccessRule.objects.create(user=self.viewer, actions=['preview', 'ai'], effect='deny', reason='撤销', created_by=self.admin, folder=str(self.folder_a))
        self.assertEqual(self.client.get('/suppliers/cockpit/data/').json()['kpis']['contracts'], 0)
        self.assertEqual(self.client.get(f'/suppliers/cockpit/profile/{self.a.pk}/').status_code, 404)
        answer = self.client.post('/suppliers/cockpit/ask/', data=json.dumps({'question': '北京甲机电合作历史'}), content_type='application/json').json()
        self.assertNotIn(self.a.name, json.dumps(answer, ensure_ascii=False))
        from backend.assistant import tools
        out = tools.run('supplier_insight', {'actor': self.viewer, 'can_sql': False}, {'q': '合作金额前5的供应商'})
        self.assertNotIn(self.a.name, json.dumps(out, ensure_ascii=False))

    def test_scoped_page_lists_only_authorized_ledger_contracts(self):
        self.client.force_login(self.viewer)
        page = self.client.get('/suppliers/').content.decode()
        self.assertIn('授权范围内的合同台账', page)
        self.assertNotIn('合同台账导入', page)
