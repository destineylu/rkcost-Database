"""Memory DB and synthetic PDFs only; no real identities, prices or approvals."""
import io
import json
import tempfile
import uuid
from pathlib import Path
from django.contrib.auth.models import User,Permission
from django.core.cache import cache
from django.test import TestCase,Client,override_settings
from django.utils import timezone
from PIL import Image,ImageDraw
from backend.core.models import (SourceAsset,SourceOccurrence,Evidence,SourceGrant,CaseCluster,ContractVersion,
    CatalogChange,DocumentLinkRevision,PricePublication,AuditEvent)
from backend.ingestion.storage import LocalStorage
from backend.catalog.linking import propose_links,current_link


class WebTests(TestCase):
    def setUp(self):
        cache.clear();self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.override=override_settings(WORKBENCH_ROOT=self.root)
        self.override.enable();self.addCleanup(self.override.disable)
        self.originals=self.root/'originals';self.originals.mkdir();self.storage=LocalStorage(self.root/'evidence')
        self.actor=User.objects.create_user('fixture-reviewer',password='fixture-only-password')
        self.actor.user_permissions.add(Permission.objects.get(codename='add_catalogchange',content_type__app_label='core'))
        self.sources=[];self.proofs=[]
        for n in range(4):
            image=Image.new('RGB',(200,300),'white');ImageDraw.Draw(image).text((10,10),'SYNTHETIC '+str(n),fill='black')
            path=self.originals/f'source{n}.pdf';image.save(path,'PDF');image.close()
            import hashlib
            raw=path.read_bytes();sha=hashlib.sha256(raw).hexdigest()
            key,_=self.storage.ingest(self.originals,{'path':path.name,'extension':'.pdf','sha256':sha,'bytes':len(raw)})
            asset=SourceAsset.objects.create(sha256=sha,size_bytes=len(raw),extension='.pdf',storage_key=key,verified_sha256=sha)
            source=SourceOccurrence.objects.create(asset=asset,registry_namespace='fixture',registry_id='FIX'+str(n),original_path='PRIVATE/source'+str(n)+'.pdf')
            proof=Evidence.objects.create(occurrence=source,key='p1',locator_raw='Synthetic p1',locator={'kind':'pdf','page':1},
                extraction_method='synthetic_fixture',extraction_version='synthetic-v1',raw_text='合成原文 '+str(n),raw_observation={'synthetic_only':True})
            SourceGrant.objects.create(user=self.actor,occurrence=source,can_review=True)
            self.sources.append(source);self.proofs.append(proof)
        self.contracts=[]
        for n in range(2):
            cluster=CaseCluster.objects.create(key='case'+str(n),name='PRIVATE CASE '+str(n),kind='project')
            self.contracts.append(ContractVersion.objects.create(cluster=cluster,version=1,name='synthetic',primary_evidence=self.proofs[n+2]))
        self.propose(0);self.propose(1)
        self.client.force_login(self.actor)

    def propose(self,n):
        contract=self.contracts[n]
        propose_links(entries=[{'occurrence_id':str(self.sources[n].id),'expected_revision_id':None,'cluster_id':str(contract.cluster_id),
            'contract_id':str(contract.id),'relation_kind':'quote_attachment','state':'candidate',
            'reasoning':{'reasons':['demo_source_package'],'blockers':['demo_binding_pending'],'observations':[]},
            'evidence_ids':[str(self.proofs[n].id),str(contract.primary_evidence_id)]}],actor=self.actor,reason='Synthetic only',idempotency_key=uuid.uuid4())

    def link(self,n=0):return current_link(self.sources[n].id)
    def detail_url(self,n=0):return '/documents/'+str(self.link(n).id)+'/'
    def payload(self,n=0,target=0,op='relink'):
        return {'revision_ids':[str(self.link(n).id)],'operation':op,'reason':'synthetic correction',
            'target_ids':[str(self.contracts[target].id)],'idempotency_key':str(uuid.uuid4())}
    def post(self,payload):return self.client.post('/associations/change/',data=json.dumps(payload),content_type='application/json')

    def test_login_logout_and_authenticated_page(self):
        self.client.logout();self.assertEqual(self.client.get('/').status_code,302)
        response=self.client.post('/login/',{'username':self.actor.username,'password':'fixture-only-password'})
        self.assertEqual(response.status_code,302);self.assertEqual(response.url,'/')
        self.assertContains(self.client.get('/'),'2 份结果')
        self.assertEqual(self.client.get('/logout/').status_code,405)
        self.assertEqual(self.client.post('/logout/').status_code,302)
        self.assertEqual(self.client.get('/history/').status_code,302)

    def test_evidence_order_and_date_role_are_readable(self):
        from backend.workbench.services import evidence_order,evidence_projection
        proofs=[]
        for n in [10,2,1]:
            proof=Evidence.objects.create(occurrence=self.sources[0],key='body'+str(n),locator_raw='document.xml/B'+str(n),
                locator={'kind':'body','block':'document.xml/B'+str(n)},extraction_method='fixture',extraction_version='fixture-v1')
            proofs.append(proof)
        self.assertEqual([p.key for p in sorted(proofs,key=evidence_order)],['body1','body2','body10'])
        from backend.catalog.linking import change_links
        row=self.link();reasoning=dict(row.reasoning)
        reasoning['observations']=[{'field':'date_mention','basis':'合同有效期','value_raw':'2026-09-01', 'evidence_id':str(self.proofs[0].id)}]
        change_links(entries=[{'occurrence_id':str(row.occurrence_id),'expected_revision_id':str(row.id),
            'cluster_id':str(row.cluster_id),'contract_id':str(row.contract_id),'relation_kind':row.relation_kind,
            'state':'candidate','reasoning':reasoning,'evidence_ids':row.evidence_ids}],actor=self.actor,
            operation='relink',reason='Synthetic date observation',idempotency_key=uuid.uuid4())
        self.assertContains(self.client.get(self.detail_url()),'合同有效期')
        proof=self.proofs[0];proof.extraction_method='local_ocr_candidate';proof.locator_raw='p1 candidate3.56'
        self.assertIn('candidate3.56',evidence_projection(proof)['position'])

    def test_history_hides_group_undo_when_member_not_reviewable(self):
        payload=self.payload();payload['revision_ids'].append(str(self.link(1).id));payload['target_ids']*=2;payload['operation']='merge'
        self.assertEqual(self.post(payload).status_code,200)
        self.assertContains(self.client.get('/history/'),'撤回该次操作')
        SourceGrant.objects.filter(user=self.actor,occurrence=self.sources[1]).update(can_review=False)
        self.assertNotContains(self.client.get('/history/'),'撤回该次操作')

    def test_disabled_account_is_logged_out_on_next_request(self):
        User.objects.filter(pk=self.actor.pk).update(is_active=False)
        self.assertEqual(self.client.get('/').status_code,302)
        self.assertEqual(self.client.post('/login/',{'username':self.actor.username,'password':'fixture-only-password'}).status_code,200)

    def test_login_does_not_accept_external_next(self):
        self.client.logout()
        response=self.client.post('/login/?next=https://external.invalid/',{'username':self.actor.username,'password':'fixture-only-password'})
        self.assertEqual(response.url,'/')

    def test_login_rate_limit_is_bounded(self):
        self.client.logout()
        for _ in range(10):self.assertEqual(self.client.post('/login/',{'username':'unknown','password':'bad'}).status_code,200)
        self.assertEqual(self.client.post('/login/',{'username':self.actor.username,'password':'fixture-only-password'}).status_code,429)

    def test_null_origin_still_requires_cookie_and_token(self):
        client=Client(enforce_csrf_checks=True)
        response=client.post('/login/',{'username':self.actor.username,'password':'fixture-only-password'},HTTP_ORIGIN='null',HTTP_HOST='127.0.0.1')
        self.assertEqual(response.status_code,403)
        client.get('/login/',HTTP_HOST='127.0.0.1');token=client.cookies['cost_test_csrf'].value
        self.assertEqual(client.post('/login/',{'username':self.actor.username,'password':'fixture-only-password'},HTTP_ORIGIN='null',HTTP_HOST='127.0.0.1').status_code,403)
        response=client.post('/login/',{'username':self.actor.username,'password':'fixture-only-password','csrfmiddlewaretoken':token},HTTP_ORIGIN='null',HTTP_HOST='127.0.0.1')
        self.assertEqual(response.status_code,302)

    @override_settings(
        WORKBENCH_REFERRER_POLICY='same-origin',
        ALLOWED_HOSTS=['127.0.0.1', 'localhost', 'nexus.tail449d27.ts.net'],
        CSRF_TRUSTED_ORIGINS=['https://nexus.tail449d27.ts.net:8443'],
        SECURE_PROXY_SSL_HEADER=('HTTP_X_FORWARDED_PROTO', 'https'),
    )
    def test_tailscale_https_login_preserves_csrf_checks(self):
        from django.conf import settings
        proxy = {'HTTP_HOST': 'nexus.tail449d27.ts.net:8443',
                 'HTTP_X_FORWARDED_PROTO': 'https', 'REMOTE_ADDR': '127.0.0.1'}
        client = Client(enforce_csrf_checks=True)
        response = client.get('/login/', **proxy)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Referrer-Policy'], 'same-origin')
        token = client.cookies[settings.CSRF_COOKIE_NAME].value
        credentials = {'username': self.actor.username, 'password': 'fixture-only-password',
                       'csrfmiddlewaretoken': token}
        # A genuine same-origin HTTPS browser form succeeds.
        response = client.post('/login/', credentials,
                               HTTP_ORIGIN='https://nexus.tail449d27.ts.net:8443', **proxy)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, '/')
        self.assertIn(settings.SESSION_COOKIE_NAME, client.cookies)

        # A valid token is not sufficient for null or foreign origins.
        for origin in ('null', 'https://untrusted.invalid'):
            outsider = Client(enforce_csrf_checks=True)
            outsider.get('/login/', **proxy)
            credentials['csrfmiddlewaretoken'] = outsider.cookies[settings.CSRF_COOKIE_NAME].value
            self.assertEqual(outsider.post('/login/', credentials, HTTP_ORIGIN=origin, **proxy).status_code, 403)

    def test_valid_csrf_token_cannot_authorize_foreign_origin(self):
        client=Client(enforce_csrf_checks=True);client.get('/login/')
        token=client.cookies['cost_test_csrf'].value
        self.assertEqual(client.post('/login/',{'csrfmiddlewaretoken':token,'username':self.actor.username,'password':'fixture-only-password'},HTTP_ORIGIN='https://external.invalid').status_code,403)

    def test_mutation_requires_csrf_even_for_authenticated_actor(self):
        client=Client(enforce_csrf_checks=True);client.force_login(self.actor)
        self.assertEqual(client.post('/associations/change/',data=json.dumps(self.payload()),content_type='application/json').status_code,403)
        self.assertEqual(client.post('/logout/').status_code,403)

    def test_non_loopback_and_bad_host_rejected(self):
        self.assertEqual(self.client.get('/',REMOTE_ADDR='192.0.2.1').status_code,403)
        self.assertEqual(self.client.get('/',HTTP_HOST='external.invalid').status_code,400)

    def test_headers_and_no_public_cache(self):
        response=self.client.get('/')
        self.assertIn('no-store',response['Cache-Control']);self.assertIn("frame-ancestors 'none'",response['Content-Security-Policy'])
        self.assertNotIn('Access-Control-Allow-Origin',response);self.assertEqual(response['X-Content-Type-Options'],'nosniff')

    def test_revoked_anchor_hides_name_counts_details_history(self):
        SourceGrant.objects.filter(user=self.actor,occurrence=self.sources[3]).update(revoked_at=timezone.now())
        response=self.client.get('/')
        self.assertContains(response,'1 份结果');self.assertNotContains(response,'PRIVATE CASE 1')
        self.assertEqual(self.client.get(self.detail_url(1)).status_code,404)
        self.assertNotContains(self.client.get('/history/'),'PRIVATE CASE 1')

    def test_admin_without_source_grants_sees_empty(self):
        user=User.objects.create_superuser('synthetic-admin',password='fixture-only');self.client.force_login(user)
        response=self.client.get('/');self.assertContains(response,'0 份结果');self.assertNotContains(response,'source0.pdf')
        self.assertEqual(self.client.get(self.detail_url()).status_code,404)

    def test_filters_apply_only_to_authorized_results(self):
        self.assertContains(self.client.get('/?case=case0'),'1 份结果')
        self.assertContains(self.client.get('/?q=source1'),'1 份结果')
        self.assertContains(self.client.get('/?state=confirmed'),'0 份结果')
        self.assertContains(self.client.get('/?page=not-a-number'),'第1 / 1页')

    def test_absolute_source_directory_not_serialized(self):
        response=self.client.get(self.detail_url())
        self.assertNotContains(response,'PRIVATE/source0');self.assertNotContains(response,str(self.root))
        self.assertContains(response,'合成原文 0')

    def test_evidence_html_escapes_raw_text(self):
        proof=Evidence.objects.create(occurrence=self.sources[0],key='html',locator_raw='p1',locator={'kind':'pdf','page':1},
            extraction_method='fixture',extraction_version='fixture-html',raw_text='<script>alert("x")</script>')
        response=self.client.get('/evidence/'+str(proof.id)+'/')
        self.assertContains(response,'&lt;script&gt;');self.assertNotContains(response,'<script>alert')

    def test_original_download_has_exact_bytes_and_attachment(self):
        response=self.client.get('/evidence/'+str(self.proofs[0].id)+'/download/')
        self.assertEqual(response.status_code,200)
        self.assertEqual(b''.join(response.streaming_content),(self.originals/'source0.pdf').read_bytes())
        self.assertIn('attachment',response['Content-Disposition']);response.close()

    def test_source_corruption_and_revoke_fail_closed(self):
        path=self.storage.root/self.sources[0].asset.storage_key;path.write_bytes(b'changed')
        self.assertEqual(self.client.get('/evidence/'+str(self.proofs[0].id)+'/download/').status_code,404)
        self.assertEqual(self.client.get('/evidence/'+str(self.proofs[0].id)+'/page/').status_code,404)
        SourceGrant.objects.filter(user=self.actor,occurrence=self.sources[0]).update(revoked_at=timezone.now())
        self.assertEqual(self.client.get('/evidence/'+str(self.proofs[0].id)+'/').status_code,404)

    def test_same_hash_other_occurrence_does_not_inherit_access(self):
        duplicate=SourceOccurrence.objects.create(asset=self.sources[0].asset,registry_namespace='fixture',registry_id='hidden',original_path='hidden.pdf')
        proof=Evidence.objects.create(occurrence=duplicate,key='p1',locator_raw='p1',locator={'kind':'pdf','page':1},extraction_method='fixture',extraction_version='fixture')
        self.assertEqual(self.client.get('/evidence/'+str(proof.id)+'/download/').status_code,404)

    def test_pdf_page_and_invalid_page(self):
        response=self.client.get('/evidence/'+str(self.proofs[0].id)+'/page/')
        self.assertEqual(response.status_code,200);self.assertEqual(response['Content-Type'],'image/png')
        self.assertTrue(b''.join(response.streaming_content).startswith(b'\x89PNG'));response.close()
        for page in ['0','2','201','bad']:
            with self.subTest(page=page):self.assertEqual(self.client.get('/evidence/'+str(self.proofs[0].id)+'/page/?page='+page).status_code,404)

    def test_unknown_id_and_private_proposal_endpoint_not_exposed(self):
        self.assertEqual(self.client.get('/evidence/'+str(uuid.uuid4())+'/').status_code,404)
        self.assertEqual(self.client.post('/associations/propose/').status_code,404)

    def test_read_only_actor_cannot_write_or_see_buttons(self):
        user=User.objects.create_user('fixture-reader')
        for source in self.sources:SourceGrant.objects.create(user=user,occurrence=source,can_review=False)
        self.client.force_login(user)
        self.assertNotContains(self.client.get(self.detail_url()),'保存关联候选')
        self.assertEqual(self.post(self.payload()).status_code,404)
        self.assertEqual(CatalogChange.objects.count(),2)

    def test_relink_and_replay_are_atomic_and_idempotent(self):
        payload=self.payload(target=1);old=self.link().id
        first=self.post(payload);second=self.post(payload)
        self.assertEqual(first.status_code,200);self.assertEqual(first.json(),second.json())
        self.assertEqual(self.link().contract_id,self.contracts[1].id);self.assertEqual(self.link().revision,2)
        self.assertTrue(DocumentLinkRevision.objects.filter(pk=old).exists())
        self.assertEqual(CatalogChange.objects.count(),3);self.assertEqual(PricePublication.objects.count(),0)

    def test_stale_request_and_same_key_different_content(self):
        payload=self.payload();self.assertEqual(self.post(payload).status_code,200)
        changed={**payload,'reason':'different'};self.assertEqual(self.post(changed).status_code,409)
        stale={**payload,'idempotency_key':str(uuid.uuid4())};self.assertEqual(self.post(stale).status_code,409)
        self.assertEqual(CatalogChange.objects.count(),3)

    def test_unauthorized_target_returns_no_target_information(self):
        SourceGrant.objects.filter(user=self.actor,occurrence=self.sources[3]).update(revoked_at=timezone.now())
        response=self.post(self.payload(target=1))
        self.assertEqual(response.status_code,404);self.assertNotContains(response,'PRIVATE CASE 1',status_code=404)

    def test_merge_split_then_group_undo(self):
        ids=[str(self.link(0).id),str(self.link(1).id)]
        payload={'revision_ids':ids,'operation':'merge','target_ids':[str(self.contracts[0].id)]*2,'reason':'fixture merge','idempotency_key':str(uuid.uuid4())}
        self.assertEqual(self.post(payload).status_code,200)
        split={**payload,'revision_ids':[str(self.link(0).id),str(self.link(1).id)],'operation':'split',
            'target_ids':[str(c.id) for c in self.contracts],'idempotency_key':str(uuid.uuid4()),'reason':'fixture split'}
        response=self.post(split);self.assertEqual(response.status_code,200)
        change=response.json()['change_id']
        self.assertEqual(self.client.post('/history/'+change+'/undo/',{'reason':'fixture undo','idempotency_key':str(uuid.uuid4())}).status_code,302)
        self.assertEqual(self.link(1).contract_id,self.contracts[0].id)

    def test_confirm_requires_permission_and_specific_resolution(self):
        payload=self.payload(op='confirm');rid=payload['revision_ids'][0]
        payload['resolutions']={rid:{'demo_binding_pending':{'reason':'Synthetic review','evidence_id':str(self.proofs[0].id)}}}
        self.assertEqual(self.post(payload).status_code,422)
        self.actor.user_permissions.add(Permission.objects.get(codename='confirm_catalog_link',content_type__app_label='core'))
        self.assertEqual(self.post(payload).status_code,200)
        self.assertEqual(self.link().state,'confirmed');self.assertEqual(PricePublication.objects.count(),0)
        self.contracts[0].refresh_from_db();self.assertEqual(self.contracts[0].authority_state,'candidate')

    def test_client_cannot_drop_blockers_or_supply_actor_authority(self):
        payload=self.payload(op='confirm');self.actor.user_permissions.add(Permission.objects.get(codename='confirm_catalog_link',content_type__app_label='core'))
        payload['blockers']=[]
        self.assertEqual(self.post(payload).status_code,422)
        del payload['blockers'];payload['actor_id']=self.actor.id
        self.assertEqual(self.post(payload).status_code,422)
        del payload['actor_id'];self.assertEqual(self.post(payload).status_code,422)
        self.assertEqual(self.link().state,'candidate')

    def test_resolution_can_add_new_specific_owned_evidence(self):
        proof=Evidence.objects.create(occurrence=self.sources[0],key='specific-new',locator_raw='p1',locator={'kind':'pdf','page':1},extraction_method='fixture',extraction_version='new-fixture')
        self.actor.user_permissions.add(Permission.objects.get(codename='confirm_catalog_link',content_type__app_label='core'))
        payload=self.payload(op='confirm');rid=payload['revision_ids'][0]
        payload['resolutions']={rid:{'demo_binding_pending':{'reason':'Synthetic proof','evidence_id':str(proof.id)}}}
        self.assertEqual(self.post(payload).status_code,200);self.assertIn(str(proof.id),self.link().evidence_ids)

    def test_malformed_requests_have_controlled_errors(self):
        for payload in [None,[],{}, {'revision_ids':[{}]}, {**self.payload(),'operation':'propose'}, {**self.payload(),'idempotency_key':'bad'}]:
            with self.subTest(payload=payload):self.assertEqual(self.post(payload).status_code,422)

    def test_help_stylesheet_and_history_are_real_routes(self):
        self.assertContains(self.client.get('/help/'),'批量合并/拆分')
        self.assertContains(self.client.get('/history/'),'Synthetic only')
        response=self.client.get('/assets/workbench.css');self.assertEqual(response.status_code,200);response.close()

