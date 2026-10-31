"""Frozen pre-rework authority vs batch, using a disposable real registry copy."""
import copy,hashlib,json,os,shutil,sqlite3,sys,tempfile,uuid
from contextlib import closing,ExitStack
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
os.environ['WORKBENCH_MODE']='registry';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django;django.setup()
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connections,transaction,connection,reset_queries
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from backend.pricing import history_query,access
from backend.pricing.batch_authority import BatchAuthority
from backend.pricing.real_loop import check_baseline,save_review
from backend.core.models import (PriceDraftRevision,DocumentLinkRevision,Evidence,
    ExtractionSnapshot,ContractVersion,SourceGrant)
from backend.core.validation import canonical_digest
from backend.quotation import services as quotes,search_index as index
from backend.ingestion.storage import IngestionError,LocalStorage
from backend.workbench.services import authorized_revision
from scripts.authority_service.state import capture

OUT=ROOT/'docs/fast-search-rework';checks=[]
def check(name,ok):
    assert ok,name
    checks.append({'check':name,'passed':True});print('PASS: '+name,flush=True)
def blocked(name,call):
    try:call()
    except IngestionError:check(name,True)
    else:check(name,False)
def normalized(records):return {r['revision_id']:r for r in records}
def clone_row(obj,**overrides):
    # Deliberate corrupt-head test is exclusively in the disposable database.
    values={f.attname:copy.deepcopy(getattr(obj,f.attname)) for f in obj._meta.concrete_fields if f.name not in ['id','created_at']}
    values.update(overrides);values['id']=uuid.uuid4()
    copyrow=type(obj)(**values);type(obj).objects.bulk_create([copyrow]);return copyrow

before={m:capture(m) for m in ['registry','demo']};original_name=connections['default'].settings_dict['NAME']
try:
 with tempfile.TemporaryDirectory(prefix='rk-batch-authority-') as folder,ExitStack() as cleanup:
    cleanup.callback(connections.close_all);temp=Path(folder)
    with closing(sqlite3.connect(original_name)) as db,closing(sqlite3.connect(temp/'registry.sqlite3')) as target:db.backup(target)
    for sub in ['evidence','price-candidates','price-review-batch']:shutil.copytree(settings.WORKBENCH_ROOT/sub,temp/sub)
    connections.close_all();connections['default'].settings_dict['NAME']=temp/'registry.sqlite3';settings.DATABASES['default']['NAME']=temp/'registry.sqlite3'
    with override_settings(WORKBENCH_ROOT=temp):
        rk=get_user_model().objects.get(username='RK')
        # Execute frozen source with original default single-row helpers, not the new batch loader.
        old_access={'__name__':'backend.pricing.frozen_access','__package__':'backend.pricing'}
        exec((OUT/'access-legacy.txt').read_text(encoding='utf-8'),old_access)
        old_history={'__name__':'backend.pricing.frozen_history','__package__':'backend.pricing'}
        exec((OUT/'history_query-legacy.txt').read_text(encoding='utf-8'),old_history)
        old_history['visible_candidates']=old_access['visible_candidates'];legacy=old_history['confirmed_records']
        original=legacy(rk);bykey={r['candidate_id']:r for r in original};keys=sorted(normalized(original))
        check('26 actual confirmations full facts match frozen legacy',len(original)==26 and normalized(original)==normalized(history_query.confirmed_records(rk)))
        for revision_id in keys:
            reset_queries()
            check('per-revision authority identical '+revision_id,
                normalized(legacy(rk,revision_ids=[revision_id]))==normalized(history_query.confirmed_records(rk,revision_ids=[revision_id])))
        # Same baseline and Association objects must have identical semantics.
        drafts=list(PriceDraftRevision.objects.filter(pk__in=keys));metas=[d.snapshot['real_review'] for d in drafts]
        context=BatchAuthority(rk)
        entries=access.visible_candidates(rk,candidate_ids=set(bykey),authority=context,review_metas=metas,association_ids=[d.association_id for d in drafts])
        for entry in entries:
            d=next(v for v in drafts if v.candidate_key==entry['packet']['id'])
            new={str(p.id) for p in context.check_baseline(entry,d.snapshot['real_review'])}
            old={str(p.id) for p in check_baseline(rk,entry,d.snapshot['real_review'])}
            check('proof graph and baseline identical '+d.candidate_key,new==old)
        check('batch Association authorization equals required_occurrences legacy',all(context.authorized_revision(v.id).id==authorized_revision(rk,v.id).id for v in context.links.values()))
        from backend.catalog.policy import required_occurrences
        # Also test the original cluster fallback, even when an exact contract has no primary proof.
        sample_link=DocumentLinkRevision.objects.get(pk=drafts[0].association_id)
        for variant in ['no_exact_contract','contract_without_primary']:
            with transaction.atomic():
                if variant=='no_exact_contract':DocumentLinkRevision.objects.filter(pk=sample_link.id).update(contract_id=None)
                else:ContractVersion.objects.filter(pk=sample_link.contract_id).update(primary_evidence_id=None)
                fallback=BatchAuthority(rk);fallback.prepare([],association_ids=[sample_link.id])
                row=fallback.links[str(sample_link.id)]
                required=required_occurrences(row.occurrence,row.contract,row.cluster,row.evidence_ids)
                check('cluster fallback required sources identical '+variant,required==fallback.required_occurrences(row))
                denied=next(iter(required))
                SourceGrant.objects.filter(user=rk,occurrence_id=denied).update(revoked_at=timezone.now())
                fallback=BatchAuthority(rk);fallback.prepare([],association_ids=[sample_link.id])
                blocked('legacy denies fallback missing grant '+variant,lambda:authorized_revision(rk,row.id))
                blocked('batch denies fallback missing grant '+variant,lambda:fallback.authorized_revision(row.id))
                transaction.set_rollback(True)
        index.ensure_index(rk)
        with patch.object(access,'visible_rows',side_effect=AssertionError('must not load unrelated associations')):
            reset_queries()
            with CaptureQueriesContext(connection) as sql:rows=quotes.search(rk,'风机盘管')
            check('search skips unrelated visible_rows and refreshes actor once',len(rows)==5 and sum('FROM "auth_user"' in q['sql'] for q in sql)==1)
            check('five and 26 result authority DB queries stay below 100',len(sql)<100)
        actual_open=LocalStorage.open_verified
        opened=[]
        def traced_open(storage,key,sha,size):
            opened.append((str(storage.root),key,sha,size));return actual_open(storage,key,sha,size)
        with patch.object(LocalStorage,'open_verified',traced_open):
            check('wide query returns all genuine facts',len(quotes.search(rk))==26)
        check('each distinct original is fully hashed once in this query',len(opened)==len(set(opened)) and len(opened)>=3)
        second=[]
        def second_open(storage,key,sha,size):second.append(key);return actual_open(storage,key,sha,size)
        with patch.object(LocalStorage,'open_verified',second_open):quotes.search(rk)
        check('next query re-verifies originals without persistent trusted cache',len(second)==len(opened))
        raw=PriceDraftRevision.objects.get(pk=bykey['F2219-BOQ-r8']['revision_id'])
        entry=access.authorized_candidate(rk,'F2219-BOQ-r8');proof=entry['proof'];association=entry['association']['id']
        def equivalent(name,missing_key=None):
            reset_queries();old=normalized(legacy(rk));reset_queries();new=normalized(history_query.confirmed_records(rk))
            check(name+' full legacy/batch facts identical',old==new)
            if missing_key:check(name+' affected price excluded',missing_key not in {v['candidate_id'] for v in new.values()})
            return new
        with transaction.atomic():
            SourceGrant.objects.filter(user=rk,occurrence=proof.occurrence).update(revoked_at=timezone.now())
            equivalent('current grant revoked','F2219-BOQ-r8');transaction.set_rollback(True)
        # Contract primary evidence grant is separately required, not just the row grant.
        contract=ContractVersion.objects.select_related('primary_evidence__occurrence').get(pk=entry['packet']['association']['contract_id'])
        with transaction.atomic():
            SourceGrant.objects.filter(user=rk,occurrence=contract.primary_evidence.occurrence).update(revoked_at=timezone.now())
            equivalent('contract evidence grant revoked','F2219-BOQ-r8');transaction.set_rollback(True)
        source=temp/'evidence'/proof.occurrence.asset.storage_key;saved=source.read_bytes()
        try:
            source.unlink();equivalent('source missing','F2219-BOQ-r8')
            source.write_bytes(saved[:-1]+bytes([saved[-1]^1]));equivalent('source same-size content corrupt','F2219-BOQ-r8')
        finally:source.write_bytes(saved)
        with transaction.atomic():
            Evidence.objects.filter(pk=proof.id).update(raw_text='isolated changed evidence text')
            equivalent('Evidence manifest changed','F2219-BOQ-r8');transaction.set_rollback(True)
        with transaction.atomic():
            loc=copy.deepcopy(proof.locator);loc['cell_range']='A8:L9'
            Evidence.objects.filter(pk=proof.id).update(locator=loc)
            equivalent('original row locator changed','F2219-BOQ-r8');transaction.set_rollback(True)
        with transaction.atomic():
            ExtractionSnapshot.objects.filter(pk=entry['packet']['extraction_snapshot_id']).update(payload_sha256='0'*64)
            equivalent('ExtractionSnapshot digest changed','F2219-BOQ-r8');transaction.set_rollback(True)
        with transaction.atomic():
            DocumentLinkRevision.objects.filter(pk=association).update(state='conflicted')
            equivalent('current association conflicted','F2219-BOQ-r8');transaction.set_rollback(True)
        with transaction.atomic():
            ContractVersion.objects.filter(pk=contract.id).update(name='isolated changed contract')
            equivalent('ContractVersion changed','F2219-BOQ-r8');transaction.set_rollback(True)
        with transaction.atomic():
            PriceDraftRevision.objects.filter(pk=raw.id).update(request_sha256='0'*64)
            equivalent('request digest corrupt','F2219-BOQ-r8');transaction.set_rollback(True)
        with transaction.atomic():
            PriceDraftRevision.objects.filter(pk=raw.id).update(snapshot_sha256='0'*64)
            equivalent('candidate snapshot digest corrupt','F2219-BOQ-r8');transaction.set_rollback(True)
        with transaction.atomic():
            clone_row(raw,revision=raw.revision+100,supersedes_id=None,idempotency_key=uuid.uuid4())
            equivalent('multiple current price heads','F2219-BOQ-r8');transaction.set_rollback(True)
        with transaction.atomic():
            link=DocumentLinkRevision.objects.get(pk=association)
            clone_row(link,revision=link.revision+100,supersedes_id=None)
            equivalent('multiple current association heads','F2219-BOQ-r8');transaction.set_rollback(True)
        # New valid confirmations / review / excluded are saved through actual existing program only in this clone.
        original_draft=PriceDraftRevision.objects.get(pk=bykey['F2218-BOQ-r9']['revision_id'])
        fields=copy.deepcopy(original_draft.snapshot['real_review']['fields'])
        def save(fields,disposition='review'):
            selected=access.authorized_candidate(rk,'F2218-BOQ-r9')
            current=PriceDraftRevision.objects.get(candidate_key='F2218-BOQ-r9',next_revision__isnull=True)
            return save_review(rk,'F2218-BOQ-r9',{'base_sha256':canonical_digest(selected['packet']),
                'expected_revision_id':str(current.id),'idempotency_key':str(uuid.uuid4()),'fields':fields,
                'unresolved':current.snapshot['real_review']['unresolved'],'reason':'隔离副本权威等价技术验证，非生产判断。','human_checked':True,'disposition':disposition})
        with transaction.atomic():
            changed=copy.deepcopy(fields);changed['name']['state']='needs_review';save(changed)
            equivalent('NEEDS_REVIEW','F2218-BOQ-r9')
            old_id=str(original_draft.id)
            check('superseded revision no fallback in either path',legacy(rk,revision_ids=[old_id])==history_query.confirmed_records(rk,revision_ids=[old_id])==[])
            new=save(fields);now=equivalent('new HUMAN_CONFIRMED')
            check('only new current confirmation returned',str(new.id) in now and old_id not in now)
            save(fields,'exclude');equivalent('EXCLUDED','F2218-BOQ-r9');transaction.set_rollback(True)
        index.ensure_index(rk,force=True);path,_=index.ensure_index(rk)
        with closing(sqlite3.connect(path)) as db:
            db.execute('UPDATE documents SET name=?,full_text=? WHERE revision_id=?',('污染索引','污染索引',str(raw.id)))
            db.execute("INSERT INTO terms(terms) VALUES ('rebuild')");db.commit()
        check('polluted FTS text cannot produce authoritative match',quotes.search(rk,'污染索引')==[])
        equivalent('polluted FTS does not change fact authority')
        # Search and reference must each create an independent verification context.
        quote=quotes.create(rk,'仅隔离引用复核验证');index.ensure_index(rk,force=True)
        check('price first searchable',len(quotes.search(rk,'天棚 喷刷'))==1)
        with transaction.atomic():
            occurrence=original_draft.occurrence_id
            SourceGrant.objects.filter(user=rk,occurrence_id=occurrence).update(revoked_at=timezone.now())
            blocked('reference rechecks grant after search and refuses revoked price',lambda:quotes.reference(rk,quote.id,str(original_draft.id),quote.version))
            transaction.set_rollback(True)
        check('restored all 26 facts remain identical',normalized(legacy(rk))==normalized(history_query.confirmed_records(rk))==normalized(original))
finally:
    connections.close_all();connections['default'].settings_dict['NAME']=original_name;settings.DATABASES['default']['NAME']=original_name
check('production and demo authority untouched',all(capture(m)==before[m] for m in before))
(OUT/'authority-equivalence.json').write_text(json.dumps({'passed':len(checks),'checks':checks,
    'method':'Frozen pre-rework history/access code, per-revision full-record equality, all fault writes in disposable registry copy only.',
    'production_business_writes':0},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print(json.dumps({'passed':len(checks),'production_business_writes':0}))
