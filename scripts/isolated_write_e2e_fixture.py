"""Build and publish one legal synthetic historical price in the V2 isolated DB."""
import copy, json, os, shutil, sys, uuid
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'backend.settings_isolated_e2e_correction')
import django
django.setup()
from django.contrib.auth.models import User, Permission
import scripts.price_workflow.fixtures as fixture_factory
from scripts.price_workflow.fixtures import make, grant_permissions
from backend.pricing import real_loop
from backend.pricing.real_loop import prepare, save_review
from backend.pricing.access import authorized_candidate
from backend.core.validation import canonical_digest
from backend.core.models import ContractVersion

ROOT = Path(__file__).resolve().parents[1] / 'AI-PRE-ACCEPTANCE-01' / 'isolated-write-e2e-correction'
ISOLATED_CANDIDATE = 'F2141-BOQ-r9'

def main():
    package_dir = ROOT / 'price-candidates'
    # The package is derived test output; rebuild it with the freshly migrated
    # isolated database so stale UUIDs can never be reused.
    shutil.rmtree(package_dir, ignore_errors=True)
    loader = grant_permissions(User.objects.create_user('e2e-v2-loader', password='fixture-only'), ['add_sourceasset','add_extractionsnapshot'])
    first = grant_permissions(User.objects.create_user('e2e-v2-reviewer', password='fixture-only'), ['add_pricedraftrevision','propose_contract_authority','confirm_contract_authority','add_catalogchange','confirm_catalog_link'])
    second = grant_permissions(User.objects.create_user('e2e-v2-second', password='fixture-only'), ['add_reviewdecision'])
    approver = grant_permissions(User.objects.create_user('e2e-v2-approver', password='fixture-only'), ['add_reviewdecision','publish_price'])
    reader = User.objects.create_user('e2e-v2-reader', password='fixture-only')
    # Reuse an existing production-selected candidate key only as an identifier
    # in this fresh SQLite database. No production record is read or modified.
    fixture_factory.CANDIDATE = ISOLATED_CANDIDATE
    fixture = make(ROOT, loader=loader, first=first, second=second, approver=approver, reader=reader)
    # Use the existing real-review boundary so quotation search sees only a
    # genuine HUMAN_CONFIRMED PriceDraftRevision, never a hand-edited flag.
    # The fixture candidate is deliberately synthetic and is not part of the
    # production selected-real sample allowlist. Extend only this in-memory
    # test process; no production module or data is changed.
    contract = ContractVersion.objects.get(pk=fixture['contract_id'])
    assignment = prepare(actor=loader, reviewer=first, candidate_id=ISOLATED_CANDIDATE,
        proof_ids=[fixture['row_proof_id'], str(contract.primary_evidence_id)],
        scope_evidence_id=str(contract.primary_evidence_id),
        unresolved=['ISOLATED_TEST_ONLY synthetic review scope'])
    meta = copy.deepcopy(assignment.snapshot['real_review'])
    for key, item in meta['fields'].items():
        if item['value'] is not None:
            item['state'] = 'confirmed'
            item['reason'] = 'ISOLATED_TEST_ONLY synthetic evidence check'
    meta['unresolved'] = []
    fields = meta['fields']
    review_payload = {
        'base_sha256': canonical_digest(assignment.snapshot['origin']),
        'expected_revision_id': str(assignment.id),
        'idempotency_key': str(uuid.uuid4()),
        'fields': fields,
        'unresolved': [],
        'reason': 'ISOLATED_TEST_ONLY synthetic human-review path; not production approval.',
        'human_checked': True,
    }
    confirmed = save_review(first, ISOLATED_CANDIDATE, review_payload)
    print(json.dumps({'candidate_id':ISOLATED_CANDIDATE,'revision_id':str(confirmed.id),
        'status':confirmed.snapshot['real_review']['status'],'fixture':fixture},ensure_ascii=False,default=str))

if __name__ == '__main__': main()
