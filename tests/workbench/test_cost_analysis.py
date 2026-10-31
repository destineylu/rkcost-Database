import uuid,json,tempfile
from pathlib import Path
from decimal import Decimal
from unittest.mock import patch
from django.test import TestCase,override_settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError,PermissionDenied
from backend.core.models import CostAnalysisReport,PricePublication
from backend.core.validation import canonical_digest
from backend.analysis import services,model_runtime,quotation
from backend.quotation import services as quotes
from tests.workbench.test_function_integration import FunctionIntegrationTests as Fixture

class CostAnalysisTests(Fixture):
    def setUp(self):
        super().setUp()
        self.source.relative_path='2026年/测试.xlsx'
        # Source immutable fixture remains original; enrich year assertions use standalone raw rows.

    def raw(self):return self.selected()[0]

    def test_unknown_tax_cannot_merge_different_source_or_unit(self):
        first=services.enrich(self.raw());second={**first,'sha':'c'*64,'rate_decimal':Decimal('999')}
        third={**first,'unit_value':'m','rate_decimal':Decimal('1')}
        groups=services.group_prices([first,second,third])
        self.assertEqual(len(groups),3)
        self.assertTrue(all('不足' in g['reliability'] for g in groups))

    def test_model_hallucinated_candidate_is_rejected(self):
        with patch.object(model_runtime,'infer',return_value=({'ranked':[{'id':'NATIVE:'+str(uuid.uuid4()),'reason':'编造'}]},{})):
            with self.assertRaises(ValidationError):model_runtime.rank('风机',[services.enrich(self.raw())])

    def test_model_short_id_maps_only_to_nominated_original(self):
        rows=[services.enrich(r) for r in self.selected()]
        with patch.object(model_runtime,'infer',return_value=({'ranked':[{'id':'2','reason':'明确规格差异'}]},{})):
            result,_=model_runtime.rank('合成阀门',rows)
        self.assertEqual(result,[{'key':rows[1]['key'],'reason':'明确规格差异'}])

    def test_different_names_never_form_a_comparable_price_group(self):
        one=services.enrich(self.raw());two={**one,'item':'完全不同工序'}
        self.assertEqual(len(services.group_prices([one,two])),2)

    def test_trend_requires_confirmed_comparable_scope_and_discloses_samples(self):
        one=services.enrich(self.raw());two={**one,'year':'2026','rate_decimal':Decimal('20')};one['year']='2025';one['rate_decimal']=Decimal('10')
        self.assertEqual(services.price_trends([one,two]),[])
        one.update(kind='FORMAL',tax_basis='excluded',supply_mode='contractor_supplied',measurement_basis='按验收量',scope_basis='同一维护范围')
        two={**one,'year':'2026','rate_decimal':Decimal('20')}
        trends=services.price_trends([one,two]);self.assertEqual(trends[0]['points'][1]['change_percent'],'100.00')
        self.assertIn('不足3',trends[0]['points'][1]['warning'])

    def test_local_model_redirect_is_blocked(self):
        with self.assertRaises(ValidationError):model_runtime.NoRedirect().redirect_request(None,None,None,None,None,None)

    def test_remote_provider_never_sends_without_explicit_authorization(self):
        with patch('urllib.request.build_opener') as opener:
            with self.assertRaises(ValidationError):model_runtime.infer('合成测试',{'requirement':'不应发送'})
        opener.assert_not_called()
        self.assertEqual(model_runtime.MODEL,'deepseek-v4.1-flash-1017')
        self.assertEqual(model_runtime.ENDPOINT,'https://cephalon.cloud/user-center/v1/model')

    def test_ranking_remote_payload_has_no_price_supplier_or_file(self):
        rows=[services.enrich(r) for r in self.selected()]
        with patch.object(model_runtime,'infer',return_value=({'ranked':[]},{})) as call:
            model_runtime.rank('合成吊顶',rows,remote_authorized=True)
        payload=call.call_args.args[1]
        for row in payload['候选']:self.assertEqual(set(row),{'id','name','specification','unit','stage'})
        self.assertTrue(call.call_args.kwargs['remote_authorized'])

    def test_relative_year_is_anchored_and_tax_not_invented(self):
        inferred={'query':'吊顶','project':'办公区域','building':'吊顶工程','unit':'元','tax_basis':'含税','supply_mode':'包工包料','year_from':'2021','year_to':'2022'}
        with patch.object(model_runtime,'infer',return_value=(inferred,{'provider':'MOCK_ONLY'})):
            value,meta=model_runtime.understand('查询近两年办公区域吊顶，包含材料人工')
        from django.utils import timezone
        self.assertEqual(value['year_to'],str(timezone.localdate().year))
        self.assertEqual(value['tax_basis'],'');self.assertEqual(value['unit'],'');self.assertEqual(value['project'],'');self.assertEqual(value['building'],'')

    def test_report_sources_revalidated_and_owned(self):
        row=services.enrich(self.raw());payload={'rows':[services.source_pointer(row)]}
        report=CostAnalysisReport.objects.create(owner=self.actor,requirement='合成需求',payload=payload,snapshot_sha256=canonical_digest(payload))
        self.assertEqual(services.checked_report(self.actor,report).pk,report.pk)
        outsider=get_user_model().objects.create_superuser('analysis-other')
        with self.assertRaises(PermissionDenied):services.checked_report(outsider,report)
        from backend.core.models import NativeExcelPriceCandidate
        NativeExcelPriceCandidate.objects.filter(pk=row['item_id']).update(unit_price_raw='999')
        with self.assertRaises(ValidationError):services.checked_report(self.actor,report)

    def test_supplier_scoped_account_denied_internal_analysis(self):
        from backend.suppliers.models import SupplierAccess,Supplier
        supplier=Supplier.objects.create(name='合成供应商')
        SupplierAccess.objects.create(user=self.actor,supplier=supplier)
        # Existing superusers have intentionally global supplier_scope; a restricted normal account must fail.
        self.actor.is_superuser=False;self.actor.save()
        with self.assertRaises(PermissionDenied):services.authorize(self.actor)

    def test_numeric_nan_and_nonpositive_not_comparable(self):
        for raw in ['NaN','Infinity','0','-1','=1+2','x'*200,'1e-999999999']:self.assertIsNone(services.number(raw))
        self.assertEqual(services.number('1,234.56'),Decimal('1234.56'))

    def test_analyze_uses_existing_sources_without_approving(self):
        intent={'query':'风机','missing':[]}
        row=services.enrich(self.raw());row.update(match_reason='合成测试匹配',technical_checks=['算术已核'],comparison_warning='未知口径')
        with patch.object(model_runtime,'understand',return_value=(intent,{'model':'TEST_ONLY'})),patch.object(services,'find',return_value=([row],{'corpus_count':1})):
            report=services.analyze(self.actor,'合成风机需求',{},[])
        self.assertFalse(report.payload['business_approved']);self.assertEqual(PricePublication.objects.count(),0)
        self.assertEqual(report.payload['rows'][0]['rate'],'12.34')

    def test_explicit_blank_filter_can_remove_inferred_project(self):
        with patch.object(model_runtime,'understand',return_value=({'query':'吊顶','project':'模型推测项目','missing':[]},{'model':'TEST_ONLY'})),patch.object(services,'find',return_value=([],{'corpus_count':0})) as search:
            report=services.analyze(self.actor,'合成吊顶需求',{'override_filters':'yes','query':'吊顶','project':''},[])
        self.assertEqual(search.call_args.args[2]['project'],'')
        self.assertEqual(report.payload['filters']['project'],'')

    def test_adopt_preserves_original_bill_name_and_quantity(self):
        record=self.raw();quotes.reference_candidates(self.actor,self.quote.pk,1,[record],str(uuid.uuid4()),True)
        self.quote.refresh_from_db();line=self.quote.lines.first();line.quantity='3.25';line.save()
        quotation.adopt(self.actor,self.quote.pk,line_id=line.pk,selection='NATIVE:'+str(self.rows[0].pk),version=self.quote.version,token=str(uuid.uuid4()),ack=True)
        line.refresh_from_db();self.assertEqual(line.quantity,'3.25');self.assertEqual(line.reference_snapshot['name'],'合成风机')
        self.assertEqual(line.reference_snapshot['status'],'USER_SELECTED_REFERENCE_UNAPPROVED')

    def test_new_pages_enforce_auth_and_render_real_empty_states(self):
        for path in ['/analysis/','/analytics/','/business/dashboard/',f'/analysis/quotations/{self.quote.pk}/']:
            self.assertEqual(self.client.get(path).status_code,200,path)
        self.client.logout();self.assertEqual(self.client.get('/analysis/').status_code,302)

for _name in list(Fixture.__dict__):
    if _name.startswith('test_') and _name not in CostAnalysisTests.__dict__:setattr(CostAnalysisTests,_name,None)
