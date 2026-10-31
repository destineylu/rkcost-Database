"""Create repeatable V3 synthetic candidates through existing review services."""
import copy, hashlib, json, os, sys, uuid
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'backend.settings_isolated_e2e_final')
import django
django.setup()
from django.contrib.auth.models import User
from backend.core.models import ContractVersion
from django.conf import settings
from backend.pricing.access import authorized_candidate
from backend.core.validation import canonical_digest
import scripts.price_workflow.fixtures as factory
from scripts.price_workflow.fixtures import grant_permissions
from backend.pricing import real_loop
from backend.pricing.real_loop import prepare, save_review

ROOT = Path(__file__).resolve().parents[1] / 'AI-PRE-ACCEPTANCE-01' / 'isolated-write-e2e-final'
CANDIDATES = [
    ('ISOLATED_TEST_ONLY-A', '50mm', 'm', '120.00'),
    ('ISOLATED_TEST_ONLY-B', '100mm', 'm', '180.00'),
    ('ISOLATED_TEST_ONLY-C', '100mm', '项', '600.00'),
]

def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    assert Path(settings.DATABASES['default']['NAME']).resolve() == (ROOT/'ISOLATED_TEST_ONLY_V3.sqlite3').resolve()
    if User.objects.exists():
        raise RuntimeError('Fixture requires a fresh V3 database; preserve existing evidence')
    loader = grant_permissions(User.objects.create_user('e2e-v3-loader', password='fixture-only'), ['add_sourceasset','add_extractionsnapshot'])
    reviewer = grant_permissions(User.objects.create_user('e2e-v3-reviewer', password='fixture-only'), ['add_pricedraftrevision','propose_contract_authority','confirm_contract_authority','add_catalogchange','confirm_catalog_link'])
    second = grant_permissions(User.objects.create_user('e2e-v3-second', password='fixture-only'), ['add_reviewdecision'])
    approver = grant_permissions(User.objects.create_user('e2e-v3-approver', password='fixture-only'), ['add_reviewdecision','publish_price'])
    reader = User.objects.create_user('e2e-v3-reader', password='fixture-only')
    outputs=[]; fixtures=[]
    for candidate, spec, unit, price in CANDIDATES + [('ISOLATED_TEST_ONLY-U', 'unreviewed', 'm', '999.00')]:
        values={**factory.VALUES, 'specification':f'合成线槽安装 {spec}', 'unit_raw':unit, 'unit_price_raw':price,
                'amount_raw':price, 'quantity_raw':'1'}
        fixture=factory.make(ROOT, loader=loader, first=reviewer, second=second, approver=approver, reader=reader,
            values=values, fixture_namespace=candidate, candidate_id=candidate)
        fixtures.append((candidate,spec,unit,price,fixture))
    # An isolated frozen review batch is the existing supported entry point for
    # non-production candidate IDs, not an alteration to selected-real guards.
    batch=ROOT/'price-review-batch'; batch.mkdir(exist_ok=True)
    manifest={'schema':'real-price-review-batch-v1','total':len(fixtures),'reviewer_id':reviewer.pk,
        'rows':[{'id':c,'packet_sha256':canonical_digest(authorized_candidate(reviewer,c)['packet'])} for c,_,_,_,_ in fixtures]}
    raw=json.dumps(manifest,ensure_ascii=False,sort_keys=True).encode('utf-8')
    (batch/'manifest.json').write_bytes(raw)
    (batch/'manifest.sha256').write_text(hashlib.sha256(raw).hexdigest())
    for candidate,spec,unit,price,fixture in fixtures[:3]:
        contract=ContractVersion.objects.get(pk=fixture['contract_id'])
        assignment=prepare(actor=loader, reviewer=reviewer, candidate_id=candidate,
            proof_ids=[fixture['row_proof_id'], str(contract.primary_evidence_id)],
            scope_evidence_id=str(contract.primary_evidence_id), unresolved=['ISOLATED_TEST_ONLY synthetic review'])
        fields=copy.deepcopy(assignment.snapshot['real_review']['fields'])
        for item in fields.values():
            if item['value'] is not None:
                item['state']='confirmed'; item['reason']='ISOLATED_TEST_ONLY synthetic evidence check'
        payload={'base_sha256':canonical_digest(assignment.snapshot['origin']),'expected_revision_id':str(assignment.id),
            'idempotency_key':str(uuid.uuid4()),'fields':fields,'unresolved':[],
            'reason':'ISOLATED_TEST_ONLY synthetic human-review path; not production approval.','human_checked':True}
        confirmed=save_review(reviewer,candidate,payload)
        outputs.append({'candidate_id':candidate,'specification':spec,'unit':unit,'unit_price':price,'revision_id':str(confirmed.id),'status':confirmed.snapshot['real_review']['status']})
    (ROOT/'fixture-summary.json').write_text(json.dumps(outputs,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(outputs,ensure_ascii=False))
if __name__=='__main__': main()
