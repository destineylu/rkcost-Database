"""Register non-authoritative machine PDF row evidence in the official Registry.

Every machine candidate is linked to a controlled PDF SourceOccurrence. This adds
provenance-only Evidence instances, not PriceRevision or PricePublication.
Resumable and idempotent. Never masquerade machine OCR as a confirmed original cell.
"""
import os,sys,sqlite3,hashlib,json,argparse
from pathlib import Path
from datetime import datetime,timezone
from django.db import transaction
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
import django;django.setup()
from django.conf import settings
from backend.core.models import Evidence

DB=ROOT/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
VERSION='PDF-MACHINE-ROW-PROPOSAL-v1'
METHOD='machine_ocr_proposal_unverified'
def stable_key(kind,record_id):
    return 'machine-proposal-'+hashlib.sha256((kind+':'+record_id).encode('utf8')).hexdigest()[:40]

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--limit',type=int,default=11601)
    parser.add_argument('--dry-run',action='store_true')
    opt=parser.parse_args()
    if settings.WORKBENCH_MODE!='registry':raise RuntimeError('Registry mode required')
    machine=sqlite3.connect(DB);machine.row_factory=sqlite3.Row
    paths={r['source_sha256']:dict(r) for r in machine.execute('SELECT * FROM verified_source_registry_links')}
    assert len(paths)==504
    sql="""SELECT 'draft' AS kind,draft_id AS record_id,source_sha256,source_id,page,
      item_name,unit,quantity,unit_price,amount FROM observations
    UNION ALL SELECT 'supplement',candidate_id,source_sha256,source_id,page,
      item_name,unit,quantity,unit_price,amount FROM supplemental_candidates
    ORDER BY source_sha256,kind,record_id"""
    rows=[dict(r) for r in machine.execute(sql)]
    assert len(rows)==11601
    if not 1<=opt.limit<=len(rows):raise ValueError('limit out of range')
    subset=rows[:opt.limit]
    if opt.dry_run:
        print(json.dumps({'source_pdfs':len(paths),'candidate_rows':len(rows),'selected':len(subset),
            'will_create_machine_only_Evidence':True,'will_create_historical_price_publications':False},
            ensure_ascii=False,indent=2));return
    machine.execute('''CREATE TABLE IF NOT EXISTS machine_registry_row_evidence_links(
      kind TEXT NOT NULL,record_id TEXT NOT NULL,source_sha256 TEXT NOT NULL,
      evidence_uuid TEXT NOT NULL,source_occurrence_uuid TEXT NOT NULL,
      extraction_kind TEXT NOT NULL CHECK(extraction_kind='MACHINE_PROPOSAL_NOT_SOURCE_TRUTH'),
      PRIMARY KEY(kind,record_id))''')
    existing={(str(x.occurrence_id),x.key):x for x in Evidence.objects.filter(
       occurrence_id__in=[p['source_occurrence_id'] for p in paths.values()],
       extraction_version=VERSION)}
    count_created=0;linked=0
    for offset in range(0,len(subset),200):
        batch=subset[offset:offset+200]
        missing=[]
        targets={}
        for r in batch:
            sha=r['source_sha256']
            if sha not in paths:raise RuntimeError('Missing controlled PDF: '+sha)
            parent=paths[sha]
            key=stable_key(r['kind'],r['record_id'])
            locator={'kind':'pdf','page':int(r['page']),'machine_record_key':r['record_id'],
                     'printed_row_not_confirmed':True}
            fields={x:r[x] for x in ('item_name','unit','quantity','unit_price','amount')}
            snapshot={'source_sha256':sha,'source_id':r['source_id'],'machine_kind':r['kind'],
                      'machine_record_id':r['record_id'],'machine_fields':fields,
                      'controlled_whole_pdf_evidence_id':parent['whole_pdf_evidence_id'],
                      'machine_extraction_only':True,'source_row_truth_verified':False,
                      'business_price_stage_verified':False,'human_approval':False}
            previous=existing.get((parent['source_occurrence_id'],key))
            if previous:
                if previous.raw_observation!=snapshot or previous.locator!=locator or previous.extraction_method!=METHOD:
                    raise RuntimeError('Frozen PDF machine row Evidence mutated: '+r['record_id'])
            else:
                missing.append(Evidence(occurrence_id=parent['source_occurrence_id'],key=key,
                   locator_raw='Machine OCR candidate on PDF page '+str(r['page'])+'; not an approved original price',
                   locator=locator,extraction_method=METHOD,extraction_version=VERSION,raw_observation=snapshot))
            targets[(r['kind'],r['record_id'])]=(parent['source_occurrence_id'],key,sha)
        if missing:
            with transaction.atomic():
                Evidence.objects.bulk_create(missing,batch_size=200)
            count_created+=len(missing)
            added=Evidence.objects.filter(occurrence_id__in=[r.occurrence_id for r in missing],
                                         extraction_version=VERSION,key__in=[r.key for r in missing])
            for obj in added:existing[(str(obj.occurrence_id),obj.key)]=obj
        machine.execute('BEGIN IMMEDIATE')
        try:
            for pair,(occ,key,sha) in targets.items():
                proof=existing.get((occ,key))
                if proof is None:raise RuntimeError('Missing actual Evidence after import')
                item=(pair[0],pair[1],sha,str(proof.id),str(proof.occurrence_id),
                     'MACHINE_PROPOSAL_NOT_SOURCE_TRUTH')
                previous=machine.execute('SELECT * FROM machine_registry_row_evidence_links WHERE kind=? AND record_id=?',pair).fetchone()
                if previous:
                    if tuple(previous)!=item:raise RuntimeError('Machine evidence mapping conflict: '+pair[1])
                else:
                    machine.execute('INSERT INTO machine_registry_row_evidence_links VALUES(?,?,?,?,?,?)',item)
                    linked+=1
            machine.commit()
        except Exception:
            machine.rollback();raise
        if offset%1000==0 or offset+len(batch)==len(subset):
            print('linked',offset+len(batch),'/',len(subset),'RegistryEvidenceCreated',count_created,flush=True)
    total=machine.execute('SELECT count(*) FROM machine_registry_row_evidence_links').fetchone()[0]
    if opt.limit==11601 and total!=11601:raise RuntimeError('Not all machine evidence mapped')
    assert machine.execute('PRAGMA quick_check').fetchone()[0]=='ok'
    out={'at_utc':datetime.now(timezone.utc).isoformat(),'machine_rows_selected':len(subset),
         'machine_evidence_created':count_created,'new_link_records':linked,
         'all_machine_evidence_links':total,'controlled_pdfs':len(paths),
         'machine_original_values_unchanged':True,
         'human_source_fields_verified':0,'formal_prices_published':0}
    (DB.parent/'PDF-MACHINE-ROW-EVIDENCE-INGESTION.json').write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(out,ensure_ascii=False,indent=2));machine.close()
if __name__=='__main__':main()
