"""Synthetic sources in memory only; no real price, review or approval writes."""
import copy
import hashlib
import io
import json
import tempfile
import uuid
import zipfile
from pathlib import Path
from PIL import Image
from django.contrib.auth.models import User,Permission
from django.test import TestCase,SimpleTestCase,override_settings
from django.utils import timezone
from backend.core.models import SourceAsset,SourceOccurrence,Evidence,ExtractionSnapshot,SourceGrant,CaseCluster,ContractVersion,PriceLine,PriceRevision,PricePublication
from backend.core.validation import canonical_digest
from backend.catalog.linking import propose_links,current_link,change_links
from backend.ingestion.storage import LocalStorage,IngestionError
from backend.pricing.mapping import FIELDS,decimal_capacity,build_mapping,pointer_value
from backend.pricing.package import write_package,load_package


class CapacityTests(SimpleTestCase):
    def test_boundary_and_no_rounding(self):
        self.assertEqual(decimal_capacity('123456789012345678.1234567890')['state'],'fits_28_10')
        self.assertEqual(decimal_capacity('1234567890123456789')['state'],'integer_digits_exceed_18')
        self.assertEqual(decimal_capacity('134.63999999999999')['state'],'scale_exceeds_10')
        self.assertEqual(decimal_capacity('1.23000000000')['state'],'scale_exceeds_10')

    def test_unknown_zero_negative_separate(self):
        self.assertEqual(decimal_capacity(None),{'state':'unknown'})
        self.assertEqual(decimal_capacity('0')['sign'],0)
        self.assertEqual(decimal_capacity('-2')['sign'],-1)

    def test_float_nan_scientific_separators_and_extreme_inputs_rejected(self):
        for raw in [1.2,True,'NaN','Infinity','1e2','1e99999999','1,000',' 1 ','1'*121]:
            self.assertEqual(decimal_capacity(raw)['state'],'invalid_syntax')

    def test_pointer_escaping_and_bounds(self):
        self.assertEqual(pointer_value({'a/b':[{'~':'saved'}]},'/a~1b/0/~0'),'saved')
        for pointer in ['/a~1b/-1','/a~1b/01','/a~1b/1','../x']:
            with self.assertRaises(IngestionError):pointer_value({'a/b':[1]},pointer)


class MappingTests(TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        override=override_settings(WORKBENCH_ROOT=self.root);override.enable();self.addCleanup(override.disable)
        self.originals=self.root/'originals';self.originals.mkdir();store=LocalStorage(self.root/'evidence')
        self.actor=User.objects.create_user('synthetic-pricing-reader',password='synthetic-only')
        self.actor.user_permissions.add(Permission.objects.get(codename='add_catalogchange',content_type__app_label='core'))
        self.sources={};self.registrations={}
        for sid,ext in [('FIXN','.xlsx'),('FIXS','.pdf'),('FIXA','.pdf')]:
            path=self.originals/(sid+ext)
            if ext=='.xlsx':
                with zipfile.ZipFile(path,'w') as z:
                    z.writestr('[Content_Types].xml','<Types/>');z.writestr('xl/workbook.xml','<workbook/>')
            else:
                image=Image.new('RGB',(100,150),'white');image.save(path,'PDF');image.close()
            raw=path.read_bytes();sha=hashlib.sha256(raw).hexdigest();key,_=store.ingest(self.originals,{'path':path.name,'sha256':sha,'bytes':len(raw),'extension':ext})
            asset,_=SourceAsset.objects.get_or_create(sha256=sha,defaults={'size_bytes':len(raw),'extension':ext,'storage_key':key,'verified_sha256':sha})
            source=SourceOccurrence.objects.create(asset=asset,registry_namespace='inventory-v1',registry_id=sid,original_path='PRIVATE/'+path.name)
            proof=Evidence.objects.create(occurrence=source,key='registration',locator_raw='whole file',locator={'kind':'file'},extraction_method='source_registration',extraction_version='T06-registration-v1')
            SourceGrant.objects.create(user=self.actor,occurrence=source,can_review=True);self.sources[sid]=source;self.registrations[sid]=proof
        anchor=Evidence.objects.create(occurrence=self.sources['FIXA'],key='p1',locator_raw='p1',locator={'kind':'pdf','page':1},extraction_method='fixture',extraction_version='fixture-v1')
        cluster=CaseCluster.objects.create(key='fixture',name='合成测试合同',kind='project')
        self.contract=ContractVersion.objects.create(cluster=cluster,version=1,name='synthetic',primary_evidence=anchor)
        cells=[];self.records=[];self.refs=[];self.differences=[]
        for n,values in [(8,['<script>alert(1)</script>','synthetic scope','m','2','134.63999999999999','269.27999999999997']),
                         (9,['unknown synthetic',None,'m',None,None,None])]:
            row_cells={};locators={}
            for key,column,value in zip(FIELDS,['C','D','E','F','G','H'],values):
                locator={'kind':'excel','worksheet':'4.7 detail','cell_range':column+str(n)}
                locators[key]=locator;row_cells[column+str(n)]={'locator':locator,'value':value,'formula':None,'number_format':'General'}
            cells.append({'cells':row_cells})
            rec={'id':'FIXN-BOQ-r'+str(n),'cluster_id':'fixture','zone':'synthetic','stage':'contract_attachment_candidate','text_kind':'original_saved_excel_cells',
                'evidence':{'source_id':'FIXN','sha256':self.sources['FIXN'].asset.sha256},'business_approved':False,'publishable':False,**dict(zip(FIELDS,values))}
            if n==8:
                for field,candidate,column in [('unit_price_raw','134.64','G'),('amount_raw','269.28','H')]:
                    self.differences.append({'candidate_id':rec['id'],'field':field,'source_id':'FIXN','original_xml_token':rec[field],
                        'previous_candidate_reader_text':candidate,'coordinate':column+str(n)})
                    rec[field]=candidate
            self.records.append(rec);self.refs.append({'candidate_id':rec['id'],'source_id':'FIXN','field_locators':locators})
        payload={'state':'parsed','data':{'sheets':[{'rows':cells}]}};sha=canonical_digest(payload)
        self.snapshot=ExtractionSnapshot.objects.create(occurrence=self.sources['FIXN'],input_sha256=self.sources['FIXN'].asset.sha256,parser_version='T07-native-v2',state='parsed',payload=payload,payload_sha256=sha)
        for index,ref in enumerate(self.refs):
            proof=Evidence.objects.create(occurrence=self.sources['FIXN'],key='row'+str(index),locator_raw='detail r'+str(index+8),locator={'kind':'excel','worksheet':'4.7 detail','cell_range':'A'+str(index+8)+':H'+str(index+8)},
                extraction_method='source_preserving_parser',extraction_version='T07-native-v2',raw_text='SYNTHETIC ROW',
                raw_observation={'extraction_id':str(self.snapshot.id),'payload_sha256':sha,'payload_pointer':'/data/sheets/0/rows/'+str(index),'extraction_state':'parsed'})
            ref.update(row_evidence_id=str(proof.id),snapshot_id=str(self.snapshot.id))
        self.records.append({'id':'FIXS-3.84','cluster_id':'fixture','zone':'synthetic','stage':'framework_quote_attachment','text_kind':'visual_summary_not_verbatim',
            'evidence':{'source_id':'FIXS','sha256':self.sources['FIXS'].asset.sha256},'source_fact':{'code':'3.84','page':1},'business_approved':False,'publishable':False,
            'name':'synthetic scan summary','specification':'synthetic DN200','unit_raw':'个','quantity_raw':None,'unit_price_raw':None,'amount_raw':None})
        self.annotations=[{'code':'3.84','versions':{'FIXS':{'page':1,'source_sha256':self.sources['FIXS'].asset.sha256}}}]
        entries=[]
        for source in self.sources.values():
            entries.append({'occurrence_id':str(source.id),'expected_revision_id':None,'cluster_id':str(cluster.id),'contract_id':str(self.contract.id),
                'relation_kind':'quote_attachment' if source.registry_id=='FIXS' else 'boq_detail' if source.registry_id=='FIXN' else 'contract_text',
                'state':'candidate','reasoning':{'blockers':[]},'evidence_ids':[str(self.registrations[source.registry_id].id),str(anchor.id)]})
        propose_links(entries=entries,actor=self.actor,reason='synthetic fixture only',idempotency_key=uuid.uuid4())
        self.package=self.build();self.package_root=self.root/'price-candidates';self.sha=write_package(self.package_root,self.package)
        self.client.force_login(self.actor)

    def build(self,records=None,refs=None,differences=None,annotations=None):
        return build_mapping(records if records is not None else self.records,refs if refs is not None else self.refs,
            differences if differences is not None else self.differences,annotations if annotations is not None else self.annotations,{})

    def test_original_tokens_unknowns_and_gap_levels_preserved(self):
        row=self.package['records'][0];price=next(f for f in row['fields'] if f['key']=='unit_price_raw')
        self.assertEqual((price['source_text'],price['candidate_text']),('134.63999999999999','134.64'))
        self.assertEqual((row['numeric_difference_count'],row['precision_issue_count']),(2,2))
        self.assertIsNone(self.package['records'][1]['unit_price_candidate'])
        scan=self.package['records'][2]
        self.assertTrue(all(f['evidence_id'] is None and f['status']=='scan_field_evidence_missing' for f in scan['fields']))
        self.assertFalse(scan['publishable']);self.assertIn('quote_quantity_not_actual_work',scan['gaps'])

    def test_replay_identical_and_no_price_rows_created(self):
        before=sorted(self.package_root.glob('*'));self.assertEqual(write_package(self.package_root,self.build()),self.sha)
        self.assertEqual(before,sorted(self.package_root.glob('*')));self.assertEqual(load_package(self.package_root),self.package)
        for model in [PriceLine,PriceRevision,PricePublication]:self.assertEqual(model.objects.count(),0)

    def test_wrong_source_sha_duplicate_and_approval_flags_rejected(self):
        for mutate in [lambda r:r[0]['evidence'].update(sha256='0'*64),lambda r:r.append(r[0]),lambda r:r[0].update(publishable=True),lambda r:r[0].update(unit_price_raw=134.64)]:
            records=copy.deepcopy(self.records);mutate(records)
            with self.assertRaises(IngestionError):self.build(records=records)

    def test_cross_source_evidence_and_bad_cell_pointer_rejected(self):
        refs=copy.deepcopy(self.refs);refs[0]['row_evidence_id']=str(self.registrations['FIXS'].id)
        with self.assertRaises(IngestionError):self.build(refs=refs)
        refs=copy.deepcopy(self.refs);refs[0]['field_locators']['unit_price_raw']['cell_range']='G99'
        with self.assertRaises(IngestionError):self.build(refs=refs)

    def test_all_differences_must_be_resolved_to_originals(self):
        differences=copy.deepcopy(self.differences);differences[0]['original_xml_token']='134.65'
        with self.assertRaises(IngestionError):self.build(differences=differences)
        differences=copy.deepcopy(self.differences);differences.append(dict(differences[0],candidate_id='unseen'))
        with self.assertRaises(IngestionError):self.build(differences=differences)

    def test_wrong_pdf_page_and_missing_annotation_rejected(self):
        annotations=copy.deepcopy(self.annotations);annotations[0]['versions']['FIXS']['page']=2
        with self.assertRaises(IngestionError):self.build(annotations=annotations)
        with self.assertRaises(IngestionError):self.build(annotations=[])

    def test_snapshot_payload_corruption_rejected(self):
        payload=copy.deepcopy(self.snapshot.payload);payload['data']['sheets'][0]['rows'][0]['cells']['G8']['value']='999'
        ExtractionSnapshot.objects.filter(pk=self.snapshot.pk).update(payload=payload)
        with self.assertRaises(IngestionError):self.build()
        self.assertNotContains(self.client.get('/price-candidates/'),'FIXN-BOQ-r8')

    def test_package_corruption_and_unsafe_pointer_fail_closed(self):
        (self.package_root/(self.sha+'.json')).write_text('{}',encoding='utf8')
        self.assertEqual(self.client.get('/price-candidates/').status_code,503)
        (self.package_root/'active.json').write_text(json.dumps({'sha256':'../private','schema':self.package['schema']}),encoding='utf8')
        with self.assertRaises(IngestionError):load_package(self.package_root)

    def test_http_source_text_and_diff_are_distinct_escaped_and_read_only(self):
        response=self.client.get('/price-candidates/FIXN-BOQ-r8/')
        self.assertContains(response,'134.63999999999999');self.assertContains(response,'134.64')
        self.assertContains(response,'超过现有10位');self.assertNotContains(response,'<script>alert(1)</script>')
        self.assertContains(response,'&lt;script&gt;');self.assertNotContains(response,'PRIVATE/')
        self.assertNotContains(response,'保存价格');self.assertNotContains(response,'批准价格</button>')
        self.assertEqual(self.client.post('/price-candidates/FIXN-BOQ-r8/',{'unit_price':'999'}).status_code,405)

    def test_native_and_scan_unknown_not_zero(self):
        for cid in ['FIXN-BOQ-r9','FIXS-3.84']:
            response=self.client.get('/price-candidates/'+cid+'/');self.assertContains(response,'未知');self.assertNotContains(response,'>0.00<')
        self.assertContains(self.client.get('/price-candidates/FIXS-3.84/'),'扫描字段尚无独立核实的证据')

    def test_filters_and_bad_field(self):
        self.assertContains(self.client.get('/price-candidates/?issue=unknown'),'2 条结果')
        self.assertContains(self.client.get('/price-candidates/?kind=scan'),'1 条结果')
        self.assertContains(self.client.get('/price-candidates/?issue=tokens'),'1 条结果')
        self.assertEqual(self.client.get('/price-candidates/FIXN-BOQ-r8/?field=private').status_code,404)

    def test_revoked_source_and_anchor_hide_counts_and_direct_detail(self):
        SourceGrant.objects.filter(user=self.actor,occurrence=self.sources['FIXA']).update(revoked_at=timezone.now())
        self.assertContains(self.client.get('/price-candidates/'),'0 条结果')
        self.assertEqual(self.client.get('/price-candidates/FIXN-BOQ-r8/').status_code,404)

    def test_disabled_account_and_unauthenticated(self):
        User.objects.filter(pk=self.actor.pk).update(is_active=False)
        self.assertEqual(self.client.get('/price-candidates/').status_code,302)

    def test_superuser_without_grants_cannot_read_candidates(self):
        admin=User.objects.create_superuser('synthetic-admin',password='synthetic-only');self.client.force_login(admin)
        self.assertContains(self.client.get('/price-candidates/'),'0 条结果')
        self.assertEqual(self.client.get('/price-candidates/FIXN-BOQ-r8/').status_code,404)

    def test_new_association_hides_stale_packet_until_rebuilt(self):
        row=current_link(self.sources['FIXN'].id)
        change_links(entries=[{'occurrence_id':str(row.occurrence_id),'expected_revision_id':str(row.id),'cluster_id':str(row.cluster_id),
            'contract_id':str(row.contract_id),'relation_kind':row.relation_kind,'state':'candidate','reasoning':row.reasoning,'evidence_ids':row.evidence_ids}],
            actor=self.actor,operation='relink',reason='synthetic changed context',idempotency_key=uuid.uuid4())
        self.assertEqual(self.client.get('/price-candidates/FIXN-BOQ-r8/').status_code,404)
        self.assertContains(self.client.get('/price-candidates/'),'1 条结果')
        write_package(self.package_root,self.build());self.assertEqual(self.client.get('/price-candidates/FIXN-BOQ-r8/').status_code,200)

    def test_tampered_field_or_anchor_in_rehashed_package_not_trusted(self):
        packet=copy.deepcopy(self.package);packet['records'][0]['fields'][0]['source_text']='invented source text'
        write_package(self.package_root,packet);self.assertEqual(self.client.get('/price-candidates/FIXN-BOQ-r8/').status_code,404)
        packet=copy.deepcopy(self.package);packet['records'][0]['source_evidence_id']=str(self.registrations['FIXS'].id)
        write_package(self.package_root,packet);self.assertEqual(self.client.get('/price-candidates/FIXN-BOQ-r8/').status_code,404)

    def test_same_sha_other_occurrence_does_not_inherit_permission(self):
        reader=User.objects.create_user('other-context',password='synthetic-only')
        alternate=SourceOccurrence.objects.create(asset=self.sources['FIXS'].asset,registry_namespace='alternate',registry_id='ALT',original_path='other source')
        SourceGrant.objects.create(user=reader,occurrence=alternate);self.client.force_login(reader)
        self.assertContains(self.client.get('/price-candidates/'),'0 条结果')
        self.assertEqual(self.client.get('/price-candidates/FIXS-3.84/').status_code,404)

    def test_missing_package_does_not_read_real_registry(self):
        with tempfile.TemporaryDirectory() as empty:
            with override_settings(WORKBENCH_ROOT=Path(empty),WORKBENCH_MODE='demo'):
                self.assertContains(self.client.get('/price-candidates/'),'0 条结果')

    def test_controlled_copy_corruption_blocks_price_detail(self):
        asset=self.sources['FIXN'].asset;path=self.root/'evidence'/asset.storage_key;path.write_bytes(b'corrupted fixture')
        self.assertEqual(self.client.get('/price-candidates/FIXN-BOQ-r8/').status_code,503)
