"""Prepare exactly one real task; never human-confirm it from a script."""
import json,os,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
os.environ['WORKBENCH_MODE']='registry'
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django
django.setup()
from django.contrib.auth import get_user_model
from backend.pricing.real_loop import prepare,CANDIDATE
from backend.pricing.access import visible_candidates
from backend.pricing.mapping import NUMERIC
from decimal import Decimal
from scripts.authority_service.state import capture,legacy_unchanged

destination=ROOT/'docs/real-price-loop-1'
baseline=json.loads((destination/'baseline.json').read_text(encoding='utf-8'))
assert legacy_unchanged(baseline['registry'],capture('registry')),'Existing real state changed; recheck before preparing'
User=get_user_model()
reviewer=User.objects.get(username='RK',is_active=True)
actor=User.objects.get(username='system-t07-private-parser',is_active=True)
revision=prepare(actor=actor,reviewer=reviewer)
meta=revision.snapshot['real_review'];packet=revision.snapshot['origin']
assert meta['status']=='AWAITING_HUMAN_REVIEW' and meta['actor_kind']=='program_preparation'
native={f['key']:f['source_text'] for f in packet['fields']}
assert Decimal(native['quantity_raw'])*Decimal(native['unit_price_raw'])==Decimal(native['amount_raw'])
report={'candidate_id':CANDIDATE,'visible_real_candidates':len(visible_candidates(reviewer)),
    'revision_id':str(revision.id),'revision':revision.revision,'status':meta['status'],
    'prepared_by':actor.username,'assigned_to':reviewer.username,'created_at':revision.created_at.isoformat(),
    'source_sha256':packet['source_sha256'],'native_fields':native,'review_fields':meta['fields'],
    'unresolved':meta['unresolved'],'baseline':meta['baseline'],
    'url':'http://127.0.0.1:8765/price-candidates/'+CANDIDATE+'/human-review/',
    'business_approved':False,'historical_reference_ready':False,'settlement_approved':False}
(destination/'selected-candidate.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({k:report[k] for k in ['candidate_id','visible_real_candidates','revision_id','status','prepared_by','assigned_to','url']},ensure_ascii=False))
