"""Read-only cross-database machine intake acceptance and formal-release blocker report."""
from pathlib import Path
import sqlite3,json
from datetime import datetime,timezone
R=Path(__file__).resolve().parents[1]
M=R/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
P=R/'runtime/registry/registry.sqlite3'
L=R/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance/v16-all-1349-source-ledger.sqlite3'

def ro(p):return sqlite3.connect('file:'+p.resolve().as_posix()+'?mode=ro',uri=True)
def scalar(c,q):return c.execute(q).fetchone()[0]
def main():
 machine,official,ledger=[ro(p) for p in (M,P,L)]
 count={t:scalar(machine,'SELECT count(*) FROM '+t) for t in ('observations','supplemental_candidates','quarantined_price_hypotheses','proposed_field_repairs','proposed_numeric_repairs','record_quality','source_hash_rechecks')}
 formal={t:scalar(official,'SELECT count(*) FROM '+t) for t in ('core_pricerevision','core_reviewdecision','core_pricepublication')}
 sources=scalar(ledger,'SELECT count(*) FROM sources')
 represented=scalar(machine,"SELECT count(*) FROM (SELECT source_sha256 FROM observations UNION SELECT source_sha256 FROM supplemental_candidates UNION SELECT source_sha256 FROM quarantined_price_hypotheses)")
 correct=(count=={'observations':9976,'supplemental_candidates':1625,'quarantined_price_hypotheses':479,'proposed_field_repairs':188,'proposed_numeric_repairs':98,'record_quality':11601,'source_hash_rechecks':504} and sources==1349 and represented==504)
 hash_pass=scalar(machine,"SELECT count(*) FROM source_hash_rechecks WHERE status='SHA256_RECHECK_MATCH'")
 gated=scalar(machine,'SELECT count(*) FROM record_quality WHERE eligible_for_formal_publication=1 OR source_row_truth_verified=1 OR contract_price_stage_verified=1')
 assert correct and hash_pass==504 and gated==0
 assert all(scalar(c,'PRAGMA quick_check')=='ok' for c in (machine,official,ledger))
 status={'as_of':datetime.now(timezone.utc).isoformat(),'machine_ingestion_acceptance':'PASS','catalogue_tables':count,'corpus_source_pdf_count':sources,'catalogue_source_pdf_count':represented,'machine_candidate_rows_queryable':count['observations']+count['supplemental_candidates'],'quarantined_not_as_prices':count['quarantined_price_hypotheses'],'all_numeric_hypotheses_accounted_for':count['supplemental_candidates']+count['quarantined_price_hypotheses'],'source_pdf_real_sha256_checks_passed':hash_pass,'official_database':formal,'formal_release_ready_count':0,'formal_release_blockers':['zero authorized price revisions','zero independent review decisions','zero source-contract/business-price attestations'],'machine_evidence_is_not_approved_historical_price':True,'official_database_writes':0}
 o=M.parent/'V29-MACHINE-INGESTION-ACCEPTANCE.json';o.write_text(json.dumps(status,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(status,ensure_ascii=False,indent=2))
 for db in (machine,official,ledger):db.close()
if __name__=='__main__':main()
