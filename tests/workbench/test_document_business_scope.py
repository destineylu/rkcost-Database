"""New permission mode exercised with the existing synthetic business fixture."""
from django.test import TestCase,override_settings
from django.core.exceptions import PermissionDenied,ValidationError
from django.contrib.auth import get_user_model
from backend.core.models import SourceGrant,PricePublication
from backend.core.document_models import DocumentAccessRule
from backend.workbench.document_business import allowed_contracts
from backend.workbench import document_access as access
from backend.pricing import contract_release as release
from tests.settlement import test_formal_business as fixture
import uuid

@override_settings(WORKBENCH_MODE='registry',PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class DocumentBusinessScopeTests(TestCase):
    def setUp(self):
        fixture.FormalBusinessTests.setUp(self)
        self.mode=override_settings(DOCUMENT_PERMISSIONS_ENABLED=True)
        self.mode.enable()
        self.addCleanup(self.mode.disable)
        self.admin=get_user_model().objects.create_superuser('scope-admin',password='fixture-only')

    def deny(self,user,action='copy'):
        return DocumentAccessRule.objects.create(user=user,occurrence=self.agreement.primary_evidence.occurrence,
            actions=[action],effect='deny',reason='范围安全测试',created_by=self.admin)

    def test_existing_supplier_contract_and_framework_pages_remain_available_in_scope(self):
        self.client.force_login(self.owner)
        for path in ('/suppliers/','/suppliers/contracts/','/framework/','/framework/summary/',f'/business/contracts/{self.agreement.pk}/'):
            response=self.client.get(path)
            self.assertEqual(response.status_code,200,path)
        self.assertContains(self.client.get('/suppliers/'),'模拟业务工程有限公司')

    def test_file_deny_removes_supplier_amount_and_contract_business_access(self):
        self.deny(self.owner)
        self.assertFalse(allowed_contracts(self.owner).exists())
        self.client.force_login(self.owner)
        self.assertNotContains(self.client.get('/suppliers/'),'模拟业务工程有限公司')
        self.assertEqual(self.client.get(f'/business/contracts/{self.agreement.pk}/').status_code,403)
        self.assertNotContains(self.client.get('/framework/summary/'),'模拟框架协议')

    def test_business_review_and_publication_rules_keep_independent_actors(self):
        batch=fixture.FormalBusinessTests.submit(self)
        with self.assertRaises((PermissionDenied,ValidationError)):
            release.confirm_native(self.owner,batch.pk,use_scope='模拟协议范围',allow_settlement=True,reason='测试禁止自审',
                snapshot_hash=batch.snapshot_sha256,idempotency_key=uuid.uuid4())
        release.confirm_native(self.publisher,batch.pk,use_scope='仅模拟协议范围',allow_settlement=True,reason='合成测试独立确认',
            snapshot_hash=batch.snapshot_sha256,idempotency_key=uuid.uuid4())
        self.assertEqual(PricePublication.objects.count(),len(self.rows))
        self.assertEqual(self.client.get('/file-library/').status_code,302)

    def test_new_file_grant_enables_reading_without_granting_business_approval(self):
        user=get_user_model().objects.create_user('new-scoped-user')
        occurrence=self.agreement.primary_evidence.occurrence
        rule=DocumentAccessRule.objects.create(user=user,occurrence=occurrence,actions=['search','preview','copy'],
            effect='allow',reason='仅资料读取',created_by=self.admin)
        self.assertTrue(access.allowed(user,'preview',occurrence))
        self.assertFalse(user.has_perm('core.publish_price'))
        self.assertFalse(SourceGrant.objects.filter(user=user,can_review=True).exists())
        self.assertFalse(access.allowed(user,'download',occurrence))
        self.client.force_login(user)
        self.assertEqual(self.client.get('/suppliers/').status_code,403)
