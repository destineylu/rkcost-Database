"""Executable unresolved parity gaps. Expected failures are NOT acceptance passes.

Each test proves the legacy view is reachable with the same business identity,
then requests the secure mode. Do not remove security checks to make these green.
"""
from unittest import expectedFailure
from unittest.mock import patch
from django.contrib.auth.models import Permission
from django.test import TestCase, override_settings
from backend.core.document_models import DocumentAccessRule
from backend.quotation import services as quotes
from tests.settlement import test_formal_business as fixture


@override_settings(WORKBENCH_MODE='registry',PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class KnownParityGapTests(TestCase):
    def setUp(self):
        fixture.FormalBusinessTests.setUp(self)
        # A fully privileged business employee is still not a system superuser.
        self.owner.user_permissions.add(*Permission.objects.exclude(content_type__app_label__in=['auth','sessions','contenttypes']))
        from backend.core.models import SourceOccurrence
        for occurrence in SourceOccurrence.objects.all():
            DocumentAccessRule.objects.create(user=self.owner,occurrence=occurrence,
                actions=['search','preview','copy','ai','export','download'],effect='allow',
                reason='Isolated full-source business parity identity',created_by=self.owner)
        self.client.force_login(self.owner)

    def equivalent_template(self,path,template):
        with override_settings(DOCUMENT_PERMISSIONS_ENABLED=False):
            original=self.client.get(path)
            self.assertTemplateUsed(original,template)
        with override_settings(DOCUMENT_PERMISSIONS_ENABLED=True):
            candidate=self.client.get(path)
            self.assertEqual(candidate.status_code,200)
            self.assertTemplateUsed(candidate,template)

    @expectedFailure
    def test_full_business_employee_home_is_preserved(self):
        with override_settings(DOCUMENT_PERMISSIONS_ENABLED=False):
            original=self.client.get('/')
            self.assertEqual(original.status_code,200)
        with override_settings(DOCUMENT_PERMISSIONS_ENABLED=True):
            self.assertEqual(self.client.get('/').status_code,200)

    @expectedFailure
    def test_supplier_record_keeps_original_detail(self):
        self.equivalent_template('/suppliers/records/'+str(self.ledger.supplier_id)+'/',
            'workbench/suppliers_mgmt/record.html')

    @expectedFailure
    def test_contract_performance_keeps_edit_form(self):
        self.equivalent_template('/suppliers/performance/'+str(self.ledger.pk)+'/',
            'workbench/suppliers_mgmt/contract.html')

    @expectedFailure
    def test_supplier_evaluation_entry_is_available(self):
        self.equivalent_template('/suppliers/evaluations/','workbench/suppliers_mgmt/evaluations.html')

    @expectedFailure
    def test_framework_controls_navigation_is_available(self):
        self.equivalent_template('/business/contracts/'+str(self.agreement.pk)+'/controls/',
            'workbench/business/framework_controls.html')

    @expectedFailure
    def test_quote_import_has_equivalent_authorized_workflow(self):
        draft=quotes.create(self.owner,name='隔离验收清单导入',building='A座',floor='',notes='')
        with override_settings(DOCUMENT_PERMISSIONS_ENABLED=False):
            self.assertEqual(self.client.get('/quotations/'+str(draft.pk)+'/import-bill/').status_code,200)
        with override_settings(DOCUMENT_PERMISSIONS_ENABLED=True):
            self.assertEqual(self.client.get('/quotations/'+str(draft.pk)+'/import-bill/').status_code,200)

    def test_quote_suggestions_are_available_with_ai_grants(self):
        draft=quotes.create(self.owner,name='隔离验收建议',building='A座',floor='',notes='')
        with override_settings(DOCUMENT_PERMISSIONS_ENABLED=False):
            self.assertEqual(self.client.get('/analysis/quotations/'+str(draft.pk)+'/').status_code,200)
        with override_settings(DOCUMENT_PERMISSIONS_ENABLED=True):
            self.assertEqual(self.client.get('/analysis/quotations/'+str(draft.pk)+'/').status_code,200)

    def test_suggestions_keep_ai_and_export_as_independent_rights(self):
        draft=quotes.create(self.owner,name='隔离建议权限',building='A座',floor='',notes='')
        path='/analysis/quotations/'+str(draft.pk)+'/'
        with override_settings(DOCUMENT_PERMISSIONS_ENABLED=True):
            with patch('backend.workbench.analysis_views.quotation.suggest',return_value=(draft, [])):
                self.assertEqual(self.client.post(path,{'action':'export'}).status_code,200)
            with patch('backend.workbench.analysis_views.quotation.suggest',return_value=(draft, [{'matches':[{'path':'/hidden/secret.xlsx','sha':'f'*64}]}])):
                self.assertEqual(self.client.post(path,{'action':'export'}).status_code,403)
            for rule in DocumentAccessRule.objects.filter(user=self.owner):
                rule.actions=['search','preview','copy','ai']
                rule.save()
            with patch('backend.workbench.analysis_views.quotation.suggest',return_value=(draft, [])):
                self.assertEqual(self.client.post(path,{'action':'export'}).status_code,403)
            for rule in DocumentAccessRule.objects.filter(user=self.owner):
                rule.actions=['search','preview','copy']
                rule.save()
            self.assertEqual(self.client.get(path).status_code,403)
