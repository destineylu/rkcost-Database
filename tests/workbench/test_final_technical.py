from unittest.mock import patch
from django.test import TestCase,SimpleTestCase,override_settings
from django.core.exceptions import ValidationError
from django.utils import timezone
from tests.workbench import test_function_integration as fixture
from backend.analysis import services,local_intent,model_runtime

class LocalIntentTests(SimpleTestCase):
    def test_production_proxy_uses_explicit_private_interface(self):
        from scripts.deployment.render_proxy import bind_address
        self.assertEqual(bind_address('rehearsal',{}),'127.0.0.1')
        self.assertEqual(bind_address('production',{'bind_address':'10.20.30.40'}),'10.20.30.40')
        for address in ['0.0.0.0','127.0.0.1','8.8.8.8','REQUIRED_PRIVATE_IP','::']:
            self.assertRaises(ValueError,bind_address,'production',{'bind_address':address})
    def test_relative_year_and_unknown_tax_no_invented_scope(self):
        intent,meta=local_intent.understand('查询近两年办公区域吊顶，包含材料人工')
        self.assertEqual(intent['year_to'],str(timezone.localdate().year))
        self.assertEqual(intent['tax_basis'],'');self.assertEqual(intent['supply_mode'],'')
        self.assertFalse(meta['llm_understanding']);self.assertFalse(meta['remote_called'])
    def test_full_requirement_retained_for_semantics(self):
        text='比较不同合同的办公区域石膏板吊顶施工，与铝扣板工艺的历史价格差异'
        intent,meta=local_intent.understand(text)
        self.assertEqual(meta['semantic_query'],text)

@override_settings(WORKBENCH_MODE='registry')
class FinalAnalysisTests(TestCase):
    setUp=fixture.FunctionIntegrationTests.setUp
    def test_unapproved_local_report_uses_real_sources_without_remote_call(self):
        with patch.object(model_runtime,'understand') as understand,patch.object(model_runtime,'rank') as rank,patch('backend.analysis.semantic.scores',return_value=[.8,.2]) as score:
            report=services.analyze(self.actor,'合成阀门和风机的规格价格比较',{'query':'风机'},allowed_pdf=[])
        understand.assert_not_called();rank.assert_not_called()
        self.assertEqual(score.call_args.args[2],'风机 合成阀门和风机的规格价格比较')
        self.assertEqual(len(report.payload['rows']),2);self.assertFalse(report.payload['business_approved'])
        self.assertFalse(report.payload['understanding_model']['remote_called'])
        self.assertTrue(services.report_workbook(report))
    def test_authorized_provider_failure_generates_explicit_local_fallback(self):
        with patch.object(model_runtime,'infer',side_effect=ValidationError('offline')),patch('backend.analysis.semantic.scores',return_value=[.8,.2]):
            report=services.analyze(self.actor,'合成风机历史比较',{},allowed_pdf=[],remote_authorized=True)
        self.assertEqual(report.payload['estimate']['model_run']['mode'],'local_fallback')
        self.assertFalse(report.payload['understanding_model']['remote_called'])
    def test_real_remote_transport_contract_with_synthetic_data_only(self):
        import io,json
        response=io.BytesIO(json.dumps({'choices':[{'message':{'content':'{"query":"合成风机"}'}}]}).encode())
        with patch('pathlib.Path.read_text',return_value='synthetic-not-real-key'),patch('urllib.request.build_opener') as build:
            build.return_value.open.return_value.__enter__.return_value=response
            data,meta=model_runtime.infer('合成测试',{'需求':'无真实工程和供应商的合成需求'},remote_authorized=True)
        self.assertEqual(data['query'],'合成风机');self.assertTrue(meta['remote_called'])
        # Transport is mocked, so this test is never real external inference acceptance.
        request=build.return_value.open.call_args.args[0]
        self.assertIn('deepseek-v4.1-flash-1017',request.data.decode())

@override_settings(WORKBENCH_MODE='registry')
class LegacySummaryVisibilityTests(TestCase):
    setUp=fixture.FunctionIntegrationTests.setUp
    def test_heuristic_summary_does_not_hide_unverified_pdf(self):
        import uuid
        from backend.core.models import SourceAsset,SourceOccurrence,Evidence,MachinePriceIntake,PriceEvidenceRelation
        from backend.core.validation import canonical_digest
        from backend.ingestion.unified_prices import unified_queryset
        asset=SourceAsset.objects.create(sha256='f'*64,size_bytes=1,extension='.pdf')
        occurrence=SourceOccurrence.objects.create(asset=asset,registry_namespace='simulation',registry_id='simulation-summary',original_path='synthetic.pdf')
        proof=Evidence.objects.create(occurrence=occurrence,key='synthetic-summary',locator={'kind':'pdf','page':1},locator_raw='1',extraction_method='simulation',extraction_version='PDF-MACHINE-ROW-PROPOSAL-v1',raw_observation={})
        row=MachinePriceIntake.objects.create(occurrence=occurrence,evidence=proof,source_kind='draft',source_record_id='simulation-summary',source_id='SIM',source_sha256=asset.sha256,page=1,item_name='设备和税金合计混合行',unit_raw='台',quantity_raw='1',unit_price_raw='100',amount_raw='100',preliminary_preflight='HOLD',group_key='SIM',evidence_snapshot_sha256=canonical_digest({}))
        relation=PriceEvidenceRelation.objects.create(relation_key='a'*64,left_kind='PDF',left_key=row.pk.hex,right_kind='EXCEL_CANDIDATES',right_key='',relation='NON_PRICE_OR_DUPLICATE_SUMMARY',confidence='0',basis={'auto_suppress':False},rule_version='SIM')
        self.assertEqual(unified_queryset({'kind':'PDF'},allowed_pdf=None).count(),1)
        self.assertEqual(MachinePriceIntake.objects.count(),1)
