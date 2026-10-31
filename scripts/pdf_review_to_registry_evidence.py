"""Resume reviewed PDF evidence creation for previously signed human-review rows.

Does not sign, approve contracts, or publish historical prices.
Dry run reports current blockers, apply bridges only fully verified two-review rows.
"""
import os,sys,argparse,sqlite3,collections,json
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
import django;django.setup()
from django.conf import settings
from backend.workbench.pdf_row_reviews import REVIEWS
from backend.workbench.pdf_review_evidence_bridge import eligibility,bridge
from backend.core.models import Evidence

def main():
    cli=argparse.ArgumentParser()
    cli.add_argument('--apply',action='store_true')
    cli.add_argument('--limit',type=int,default=11601)
    args=cli.parse_args()
    if settings.WORKBENCH_MODE!='registry':raise RuntimeError('Registry-only')
    if not 1<=args.limit<=11601:raise ValueError('limit out of range')
    keys=[]
    if REVIEWS.exists():
        db=sqlite3.connect('file:'+REVIEWS.resolve().as_posix()+'?mode=ro',uri=True)
        try:keys=list(db.execute("SELECT kind,record_id FROM signatures WHERE stage='second' ORDER BY kind,record_id LIMIT ?",(args.limit,)))
        finally:db.close()
    counts=collections.Counter();eligible=0;new=0
    for kind,rid in keys:
        status=eligibility(kind,rid)
        if status['eligible']:
            eligible+=1
            if args.apply:
                result=bridge(kind,rid)
                if result.get('created'):new+=1
                if result.get('blockers'):counts.update(result['blockers'])
        else:counts.update(status['blockers'])
    report=dict(utc=datetime.now(timezone.utc).isoformat(),mode='APPLY' if args.apply else 'READ_ONLY_PREFLIGHT',
        distinct_real_second_signed_records=len(keys),verified_bridge_eligible=eligible,
        new_reviewed_Registry_evidence_created=new,blocked_reasons=dict(counts),
        total_human_reviewed_pdf_evidence=Evidence.objects.filter(extraction_version='PDF-HUMAN-TWO-REVIEW-ROW-v1').count(),
        historical_Prices_published=0)
    print(json.dumps(report,ensure_ascii=False,indent=2))
    (ROOT/'runtime/registry/machine-price-catalog/PDF-REVIEW-TO-REGISTRY-EVIDENCE-STATUS.json').write_text(
        json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
if __name__=='__main__':main()
