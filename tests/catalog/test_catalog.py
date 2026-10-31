"""Association decisions below are synthetic fixtures in an isolated memory DB."""
import copy
import uuid
from django.contrib.auth.models import Permission,User
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase,TestCase
from django.utils import timezone
from backend.core.models import (SourceAsset,SourceOccurrence,Evidence,SourceGrant,CaseCluster,
    ContractVersion,CatalogChange,DocumentLinkRevision,AuditEvent,PriceRevision,PricePublication,publication_blockers)
from backend.catalog.identity import observe_text,filename_observations,compare_identities
from backend.catalog.proposals import propose,relation_kind
from backend.catalog.linking import propose_links,change_links,undo_change,current_link,visible_catalog
from backend.ingestion.storage import IngestionError


def observation(field,value,basis='body_text'):
    return {'field':field,'value_raw':value,'basis':basis}


class IdentityTests(SimpleTestCase):
    def test_empty_body_number_not_filled_from_path(self):
        body=observe_text('合同编号：','proof',{'kind':'body','block':'B2'})
        path=filename_observations('2026年/RK-F-GC-2026-086 合同.docx','proof')
        self.assertIsNone(body[0]['value_raw'])
        self.assertEqual(path[0]['basis'],'filename_only_weak')

    def test_reference_standard_is_not_signing_date(self):
        values=observe_text('按照2021年《北京市标准》执行','proof',{'kind':'body','block':'B1'})
        self.assertEqual([v['field'] for v in values],['standard_reference_year'])
        values.append(observation('directory_year','2026'))
        self.assertEqual(compare_identities(values,[])['conflicts'],[])

    def test_directory_year_disagreement_requires_explicit_signing_date(self):
        values=observe_text('签约日期：2021年3月5日','proof',{'kind':'body','block':'B1'})
        values.append(observation('directory_year','2025'))
        self.assertIn('directory_year_differs_from_explicit_signing_date',compare_identities(values,[])['conflicts'])

    def test_planned_date_is_not_actual_date(self):
        values=observe_text('计划开工日期：2022年12月3日','proof',{'kind':'body','block':'B1'})
        self.assertEqual(values[0]['basis'],'计划开工日期')
        self.assertFalse(values[0]['business_confirmed'])

    def test_repeated_party_label_and_private_fields(self):
        self.assertEqual(observe_text('乙方：乙方：北京方能机电有限公司','p',{'kind':'body','block':'B1'})[0]['value_raw'],'北京方能机电有限公司')
        self.assertEqual(observe_text('银行账号：123456 电话：13900000000 税号：0001','p',{'kind':'body','block':'B2'}),[])

    def test_signature_form_and_multi_party_line_are_not_identity(self):
        for text in ['发包人：（盖章）     承包人：（盖章）','甲方：第一太平融科物业管理（北京）     乙方：北京方能机电有限公司','甲方：（盖章）']:
            with self.subTest(text=text):
                values=observe_text(text,'p',{'kind':'body','block':'B1'})
                self.assertTrue(values);self.assertTrue(all(v['field']=='party_form_line' for v in values))

    def test_party_punctuation_preserved_before_comparison(self):
        value='第一太平融科物业管理（北京）有限公司'
        row=observe_text('甲方：'+value,'p',{'kind':'body','block':'B1'})[0]
        self.assertEqual(row['value_raw'],value)
        self.assertEqual(compare_identities([row],[observation('party_a',value.replace('（','(').replace('）',')'))])['conflicts'],[])

    def test_labeled_money_keeps_string(self):
        values=observe_text('含税价：654028.43','p',{'kind':'body','block':'B1'})
        self.assertEqual(values[0]['value_raw'],'654028.43')
        self.assertIn('not_paid',values[0]['basis'])

    def root(self,observations=None,key='A'):
        return {'source_id':'anchor','observations':observations or [],'package_directories':['package'],
            'cluster_key':key,'contract_id':key+'-contract'}

    def source(self,observations=None,path='package/file.xlsx',ext='.xlsx'):
        return {'source_id':'attachment','observations':observations or [],'path':path,'extension':ext}

    def test_cross_directory_explicit_number_has_explanation(self):
        obs=[observation('contract_number','RK-F-GC-2026-086')]
        row=propose(self.source(obs,'elsewhere/file.pdf','.pdf'),[self.root(obs)])
        self.assertEqual(row['state'],'candidate')
        self.assertIn('explicit_contract_number_agrees',row['reasoning']['reasons'])
        self.assertFalse(row['reasoning']['authority_confirmed'])

    def test_same_number_different_parties_is_conflicted(self):
        number=observation('contract_number','RK-F-GC-2026-086')
        row=propose(self.source([number,observation('party_b','甲公司')]),[self.root([number,observation('party_b','乙公司')])])
        self.assertEqual(row['state'],'conflicted')
        self.assertIn('party_b_differs',row['reasoning']['blockers'])

    def test_one_matching_number_does_not_hide_second_number(self):
        obs=[observation('contract_number','RK-F-GC-2026-086'),observation('contract_number','RK-F-GC-2026-099')]
        row=propose(self.source(obs),[self.root(obs[:1])])
        self.assertEqual(row['state'],'conflicted')
        self.assertIn('contract_number_multiple_values',row['reasoning']['blockers'])

    def test_same_restoration_word_does_not_merge_different_floors(self):
        row=propose(self.source([observation('project_title','A座9层恢复')],'other/file.xlsx'),[self.root([observation('project_title','A座5层恢复')])])
        self.assertEqual(row['state'],'unknown')

    def test_equal_rank_is_unknown_not_mtime_or_price(self):
        source=self.source();source.update(mtime='2099-01-01',amount='1.00')
        row=propose(source,[self.root(key='A'),self.root(key='B')])
        self.assertEqual(row['state'],'unknown')
        self.assertEqual(row['reasoning']['candidate_count'],2)

    def test_directory_prefix_has_boundary(self):
        self.assertEqual(propose(self.source(path='package-other/file.xlsx'),[self.root()])['state'],'unknown')

    def test_unit_engineering_title_is_review_issue_not_identity_conflict(self):
        row=propose(self.source([observation('project_title','弱电工程')]),[self.root([observation('project_title','A座9层901-907恢复工程')])])
        self.assertEqual(row['state'],'candidate')
        self.assertIn('title_granularity_requires_review',row['reasoning']['blockers'])
        self.assertNotIn('project_title_differs',row['reasoning']['blockers'])

    def test_body_project_title_disagreement_remains_conflict(self):
        row=propose(self.source([observation('project_title','A座9层恢复')],ext='.docx'),[self.root([observation('project_title','A座5层恢复')])])
        self.assertEqual(row['state'],'conflicted')

    def test_legacy_packet_rule_keeps_initial_result(self):
        row=propose(self.source([observation('project_title','弱电工程')]),[self.root([observation('project_title','A座9层恢复')])],compare_excel_title_as_project=True)
        self.assertEqual(row['state'],'conflicted');self.assertEqual(row['reasoning']['rule_version'],'T09-proposals-v1')

    def test_attachment_types_and_two_a5_scopes_same_contract(self):
        for name,ext,kind in [('技术要求.doc','.doc','technical_requirement'),('报价说明.docx','.docx','pricing_explanation'),
                              ('正文.docx','.docx','contract_text'),('报价.pdf','.pdf','quote_attachment')]:
            with self.subTest(name=name):self.assertEqual(relation_kind(self.source(path='package/'+name,ext=ext),self.root()),kind)
        a=propose(self.source(path='package/506/清单.xlsx'),[self.root()])
        b=propose(self.source(path='package/513-518/清单.xlsx'),[self.root()])
        self.assertEqual(a['contract_id'],b['contract_id'])

    def test_summary_only_workbook_not_treated_as_unit_price_detail(self):
        source=self.source();source['worksheets']=['4.5 单项工程分部分项工程和单价措施项目报价汇总表']
        self.assertEqual(relation_kind(source,self.root()),'summary_attachment')
        source['worksheets']=['4.6 单位工程报价汇总表','4.7 分部分项清单与计价表']
        self.assertEqual(relation_kind(source,self.root()),'boq_detail')


class LinkTests(TestCase):
    def setUp(self):
        self.actor=User.objects.create_user('fixture-catalog-operator')
        self.actor.user_permissions.add(Permission.objects.get(codename='add_catalogchange',content_type__app_label='core'))
        self.sources=[];self.proofs=[]
        asset=SourceAsset.objects.create(sha256='a'*64,size_bytes=10,extension='.docx')
        for n in range(4):
            source=SourceOccurrence.objects.create(asset=asset,registry_namespace='fixture',registry_id='F'+str(n),original_path='fixture/'+str(n))
            proof=Evidence.objects.create(occurrence=source,key='body',locator_raw='B1',locator={'kind':'body','block':'B1'},extraction_method='synthetic',extraction_version='fixture')
            SourceGrant.objects.create(user=self.actor,occurrence=source,can_review=True)
            self.sources.append(source);self.proofs.append(proof)
        self.clusters=[];self.contracts=[]
        for n in range(2):
            cluster=CaseCluster.objects.create(key='fixture-'+str(n),name='fixture',kind='project')
            self.clusters.append(cluster)
            self.contracts.append(ContractVersion.objects.create(cluster=cluster,version=1,name='fixture',primary_evidence=self.proofs[n+2]))

    def entry(self,n=0,target=0,state='candidate',head=None):
        return {'occurrence_id':str(self.sources[n].id),'expected_revision_id':str(head.id) if head else None,
            'cluster_id':str(self.clusters[target].id),'contract_id':str(self.contracts[target].id),
            'relation_kind':'boq_detail','state':state,'reasoning':{'blockers':['binding_pending']},
            'evidence_ids':[str(self.proofs[n].id),str(self.proofs[target+2].id)]}

    def propose(self,entries=None,key=None):
        return propose_links(entries=entries or [self.entry()],actor=self.actor,reason='fixture proposal',idempotency_key=key or uuid.uuid4())

    def change(self,entries,operation='relink',key=None):
        return change_links(entries=entries,actor=self.actor,operation=operation,reason='fixture review',idempotency_key=key or uuid.uuid4())

    def error(self,code,fn):
        with self.assertRaises(IngestionError) as caught:fn()
        self.assertEqual(caught.exception.code,code)

    def confirmation_entry(self,target=0):
        self.actor.user_permissions.add(Permission.objects.get(codename='confirm_catalog_link',content_type__app_label='core'))
        item=self.entry(target=target,state='confirmed',head=current_link(self.sources[0].id))
        item['reasoning']['resolutions']={'binding_pending':{'reason':'fixture document review','evidence_id':str(self.proofs[0].id)}}
        return item

    def test_proposal_replay_does_not_add_facts(self):
        key=uuid.uuid4();first=self.propose(key=key)
        self.assertEqual(first.id,self.propose(key=key).id)
        self.assertEqual((CatalogChange.objects.count(),DocumentLinkRevision.objects.count(),AuditEvent.objects.count()),(1,1,1))

    def test_replay_different_body_or_actor_rejected(self):
        key=uuid.uuid4();self.propose(key=key)
        item=self.entry();item['reasoning']['extra']='changed'
        self.error('catalog_idempotency_conflict',lambda:self.propose([item],key))
        other=User.objects.create_user('fixture-other');other.user_permissions.add(Permission.objects.get(codename='add_catalogchange',content_type__app_label='core'))
        self.error('catalog_idempotency_conflict',lambda:propose_links(entries=[self.entry()],actor=other,reason='fixture proposal',idempotency_key=key))

    def test_proposal_cannot_confirm(self):
        self.error('catalog_confirm_permission_required',lambda:self.propose([self.entry(state='confirmed')]))

    def test_unknown_retains_no_target(self):
        item=self.entry(state='unknown');item.update(cluster_id=None,contract_id=None,evidence_ids=[str(self.proofs[0].id)])
        self.propose([item]);self.assertIsNone(current_link(self.sources[0].id).contract_id)

    def test_first_proposal_undo_with_foreign_anchor_preserves_history(self):
        first=self.propose();key=uuid.uuid4()
        undo=undo_change(first.id,actor=self.actor,reason='fixture undo',idempotency_key=key)
        self.assertEqual(undo.id,undo_change(first.id,actor=self.actor,reason='fixture undo',idempotency_key=key).id)
        row=current_link(self.sources[0].id)
        self.assertEqual(row.state,'retracted');self.assertIsNone(row.contract_id)
        self.assertEqual((row.revision,DocumentLinkRevision.objects.count()),(2,2))

    def test_relink_undo_restores_target_not_source_identity(self):
        self.propose();old=current_link(self.sources[0].id)
        move=self.change([self.entry(target=1,head=old)])
        undo_change(move.id,actor=self.actor,reason='fixture restore',idempotency_key=uuid.uuid4())
        row=current_link(self.sources[0].id)
        self.assertEqual(row.contract_id,self.contracts[0].id);self.assertEqual(row.revision,3)
        self.sources[0].refresh_from_db();self.assertIsNone(self.sources[0].cluster_id)

    def test_later_change_prevents_stale_undo(self):
        first=self.propose();self.change([self.entry(target=1,head=current_link(self.sources[0].id))])
        self.error('catalog_stale_revision',lambda:undo_change(first.id,actor=self.actor,reason='fixture',idempotency_key=uuid.uuid4()))

    def test_stale_multi_document_change_rolls_back_all(self):
        self.propose([self.entry(0),self.entry(1)])
        a=self.entry(0,1,head=current_link(self.sources[0].id));b=self.entry(1,1) # missing expected head
        self.error('catalog_stale_revision',lambda:self.change([a,b],operation='merge'))
        self.assertEqual(CatalogChange.objects.count(),1);self.assertEqual(DocumentLinkRevision.objects.count(),2)

    def test_merge_split_and_undo_group(self):
        self.propose([self.entry(0),self.entry(1)])
        split=self.change([self.entry(0,0,head=current_link(self.sources[0].id)),self.entry(1,1,head=current_link(self.sources[1].id))],operation='split')
        self.assertNotEqual(current_link(self.sources[0].id).contract_id,current_link(self.sources[1].id).contract_id)
        merge=self.change([self.entry(0,0,head=current_link(self.sources[0].id)),self.entry(1,0,head=current_link(self.sources[1].id))],operation='merge')
        undo_change(merge.id,actor=self.actor,reason='fixture undo merge',idempotency_key=uuid.uuid4())
        self.assertEqual(current_link(self.sources[1].id).contract_id,self.contracts[1].id)
        self.assertEqual(merge.revisions.count(),2);self.assertEqual(split.revisions.count(),2)

    def test_proposal_cannot_overwrite_human_revision(self):
        self.propose();self.change([self.entry(target=1,head=current_link(self.sources[0].id))])
        self.error('catalog_manual_revision_preserved',lambda:self.propose([self.entry(head=current_link(self.sources[0].id))]))

    def test_old_and_new_target_grants_required_on_move(self):
        self.propose();SourceGrant.objects.filter(occurrence=self.sources[2]).update(revoked_at=timezone.now())
        self.error('catalog_unavailable',lambda:self.change([self.entry(target=1,head=current_link(self.sources[0].id))]))

    def test_read_grant_is_not_review_grant(self):
        SourceGrant.objects.filter(occurrence=self.sources[0]).update(can_review=False)
        self.error('catalog_unavailable',lambda:self.change([self.entry()]))

    def test_confirmation_requires_permission_and_resolution(self):
        self.propose();item=self.entry(state='confirmed',head=current_link(self.sources[0].id))
        self.error('catalog_confirm_permission_required',lambda:self.change([item],'confirm'))
        self.actor.user_permissions.add(Permission.objects.get(codename='confirm_catalog_link',content_type__app_label='core'))
        self.error('catalog_unresolved:binding_pending',lambda:self.change([item],'confirm'))

    def test_confirmation_cannot_drop_existing_blockers(self):
        self.propose();item=self.confirmation_entry();item['reasoning']={'review':'fixture'}
        self.error('catalog_existing_blockers_required',lambda:self.change([item],'confirm'))

    def test_malformed_blockers_rejected(self):
        self.propose();item=self.confirmation_entry();item['reasoning']['blockers']='string'
        self.error('catalog_blockers_invalid',lambda:self.change([item],'confirm'))

    def test_confirmation_needs_specific_source_proof(self):
        file=Evidence.objects.create(occurrence=self.sources[0],key='file',locator_raw='whole',locator={'kind':'file'},extraction_method='synthetic',extraction_version='fixture')
        item=self.confirmation_entry();item['evidence_ids']=[str(file.id),str(self.proofs[2].id)]
        self.error('catalog_specific_source_proof_required',lambda:self.change([item],'confirm'))

    def test_confirmation_does_not_confirm_contract_or_price(self):
        self.propose();self.change([self.confirmation_entry()],'confirm')
        self.contracts[0].refresh_from_db()
        self.assertEqual(self.contracts[0].authority_state,'candidate');self.assertFalse(self.contracts[0].applicability_confirmed)
        self.assertEqual(PricePublication.objects.count(),0);self.assertEqual(PriceRevision.objects.count(),0)

    def test_revoked_replay_and_stale_disabled_actor_denied(self):
        key=uuid.uuid4();item=self.entry();self.change([item],key=key)
        SourceGrant.objects.filter(occurrence=self.sources[0]).update(revoked_at=timezone.now())
        self.error('catalog_unavailable',lambda:self.change([item],key=key))
        User.objects.filter(pk=self.actor.pk).update(is_active=False)
        self.error('catalog_unavailable',lambda:self.propose())
        self.assertEqual(visible_catalog(self.actor),[])

    def test_revoked_permission_cache_is_not_reused(self):
        self.assertTrue(self.actor.has_perm('core.add_catalogchange'));self.actor.user_permissions.clear()
        self.error('catalog_unavailable',lambda:self.propose())

    def test_same_hash_context_has_no_implicit_grant_or_admin_bypass(self):
        self.propose();viewer=User.objects.create_superuser('fixture-admin',password='fixture-only')
        SourceGrant.objects.create(user=viewer,occurrence=self.sources[1])
        self.assertEqual(visible_catalog(viewer),[])
        SourceGrant.objects.create(user=viewer,occurrence=self.sources[0])
        self.assertEqual(visible_catalog(viewer),[]) # anchor still hidden
        SourceGrant.objects.create(user=viewer,occurrence=self.sources[2])
        self.assertEqual(len(visible_catalog(viewer)),1)

    def test_wrong_context_does_not_disclose_target_metadata(self):
        item=self.entry();item['evidence_ids'].append(str(self.proofs[3].id))
        self.error('catalog_unavailable',lambda:self.change([item]))

    def test_snapshots_cannot_be_overwritten_or_deleted(self):
        receipt=self.propose();row=current_link(self.sources[0].id)
        row.state='conflicted'
        with self.assertRaises(ValidationError):row.save()
        with self.assertRaises(ValidationError):receipt.delete()
        receipt.reason='changed'
        with self.assertRaises(ValidationError):receipt.save()

    def test_malformed_wrapper_entries_return_controlled_error(self):
        for value in [None,{},[],[None],[{'state':[]}]]:
            with self.subTest(value=value):self.error('catalog_invalid_request',lambda:self.change(value,'merge'))


class PublicationBindingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from scripts.model.map_candidates import seed_candidates
        seed_candidates()

    def setUp(self):
        self.price=PriceRevision.objects.get(input_key='F2141-BOQ-r8')
        self.proof=self.price.primary_evidence;self.contract=self.price.line.contract
        self.price.field_evidence={k:str(self.proof.id) for k in ['price','unit','scope','stage','authority']}
        self.actor=User.objects.create_user('fixture-price-binding')
        self.actor.user_permissions.add(*Permission.objects.filter(content_type__app_label='core',codename__in=['add_catalogchange','confirm_catalog_link']))
        ids={self.proof.occurrence_id}
        if self.contract.primary_evidence_id:ids.add(self.contract.primary_evidence.occurrence_id)
        for source_id in ids:SourceGrant.objects.create(user=self.actor,occurrence_id=source_id,can_review=True)

    def item(self,state='candidate',contract=None):
        contract=contract or self.contract
        return {'occurrence_id':str(self.proof.occurrence_id),'expected_revision_id':None,'cluster_id':str(contract.cluster_id),
            'contract_id':str(contract.id),'relation_kind':'boq_detail','state':state,'reasoning':{'review':'synthetic'},'evidence_ids':[str(self.proof.id)]}

    def test_candidate_binding_blocks_price_publication(self):
        propose_links(entries=[self.item()],actor=self.actor,reason='fixture',idempotency_key=uuid.uuid4())
        self.assertIn('field_evidence_source_link_unconfirmed:price',publication_blockers(self.price,self.actor))

    def test_confirmed_same_cluster_other_contract_version_blocks(self):
        other=ContractVersion.objects.create(cluster=self.contract.cluster,version=2,name='fixture-version-2',primary_evidence=self.contract.primary_evidence)
        change_links(entries=[self.item('confirmed',other)],actor=self.actor,operation='confirm',reason='fixture',idempotency_key=uuid.uuid4())
        self.assertIn('field_evidence_wrong_contract_version:price',publication_blockers(self.price,self.actor))

    def test_confirmed_binding_still_requires_contract_authority(self):
        change_links(entries=[self.item('confirmed')],actor=self.actor,operation='confirm',reason='fixture',idempotency_key=uuid.uuid4())
        blockers=publication_blockers(self.price,self.actor)
        self.assertNotIn('field_evidence_source_link_unconfirmed:price',blockers)
        self.assertIn('contract_authority_not_confirmed',blockers)
        self.assertEqual(PricePublication.objects.count(),0)

    def test_retraction_blocks_existing_price_proof(self):
        change_links(entries=[self.item('confirmed')],actor=self.actor,operation='confirm',reason='fixture',idempotency_key=uuid.uuid4())
        item=self.item('retracted');item['expected_revision_id']=str(current_link(self.proof.occurrence_id).id)
        change_links(entries=[item],actor=self.actor,operation='retract',reason='fixture',idempotency_key=uuid.uuid4())
        self.assertIn('field_evidence_source_link_unconfirmed:price',publication_blockers(self.price,self.actor))
