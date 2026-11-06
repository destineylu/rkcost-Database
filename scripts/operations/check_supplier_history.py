"""Read-only checks after build_supplier_history: duplicates, links, original files and the separation of amounts.

Run with the same settings as the service, e.g.
  set WORKBENCH_MODE=registry
  python scripts/operations/check_supplier_history.py
Exits 1 when a check fails."""
import collections, hashlib, json, os, sys
from decimal import Decimal
sys.path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parents[2]))
os.environ['DJANGO_SETTINGS_MODULE'] = 'backend.settings_managed_local'
import django
django.setup()
from django.conf import settings
from backend.suppliers import contract_amounts as ca, history
from backend.suppliers.models import (BusinessMasterCandidate, BusinessMasterDecision, HistoricalContract, Supplier, SupplierChangeLog,
                                      SupplierContract)
from backend.suppliers.services import effective_contracts

out = {'database': str(settings.DATABASES['default']['NAME'])}
rows = list(HistoricalContract.objects.prefetch_related('candidates'))
out['historical_contracts'] = len(rows)
out['states'] = dict(collections.Counter(r.state for r in rows))
out['amount_states'] = dict(collections.Counter(r.amount_state for r in rows))
# Duplicates
suppliers = list(Supplier.objects.all())
out['suppliers'] = len(suppliers)
out['suppliers_HIS'] = sum(s.supplier_code.startswith('HIS-') for s in suppliers)
out['duplicate_supplier_aliases'] = [k for k, n in collections.Counter(history.alias_key(history.clean_name(s.name)) for s in suppliers).items() if n > 1]
out['duplicate_supplier_codes'] = [k for k, n in collections.Counter(s.supplier_code for s in suppliers).items() if n > 1]
out['non_party_suppliers'] = [s.name for s in suppliers if history.role(history.clean_name(s.name)) != 'party']
out['suppliers_without_contract'] = [s.name for s in suppliers if not s.historical_contracts.exists()]
out['duplicate_codes'] = [c for c, n in collections.Counter(r.code for r in rows if r.key.startswith('code:')).items() if n > 1]
links = collections.Counter(c.pk for r in rows for c in r.candidates.all())
real = BusinessMasterCandidate.objects.filter(kind='contract').exclude(title__contains='【模拟').count()
out['candidates_linked'] = len(links)
out['candidates_real_contract'] = real
out['candidates_in_two_contracts'] = sum(1 for n in links.values() if n > 1)
out['copies_sum'] = sum(r.copies for r in rows)
# Attribution consistency
out['auto_without_supplier'] = sum(1 for r in rows if r.state == 'auto' and r.supplier_id is None)
out['non_auto_with_supplier'] = sum(1 for r in rows if r.state in ('pending', 'unidentified') and r.supplier_id)
# Amounts: separate and never formal
t = ca.totals(HistoricalContract.objects.all())
out['totals'] = {'verified': str(t['verified']), 'verified_n': t['verified_n'], 'extracted': str(t['extracted']), 'extracted_n': t['extracted_n'], 'anomaly_n': t['anomaly_n']}
out['anomaly_batches'] = dict(t['by_reason'])
out['ledger_contracts'] = SupplierContract.objects.count()
out['decisions'] = BusinessMasterDecision.objects.count()
out['effective_contracts'] = len(effective_contracts())
out['extracted_without_cross_check'] = sum(1 for r in rows if r.amount_state == 'extracted' and not r.amount_evidence.get('cross_check'))
out['extracted_evidence_not_in_sources'] = sum(1 for r in rows if r.amount_state == 'extracted' and r.amount_evidence.get('sha256') not in {s['sha256'] for s in r.sources})
out['cross_check'] = dict(collections.Counter(r.amount_evidence.get('cross_check') for r in rows if r.amount_state == 'extracted'))
# Original files of attributed contracts and amount evidence: exist and fingerprint matches
missing = mismatch = checked = 0
for r in rows:
    if r.state not in ('auto', 'confirmed'):
        continue
    for s in r.sources:
        checked += 1
        try:
            with open(s['path'], 'rb') as f:
                if hashlib.file_digest(f, 'sha256').hexdigest() != s['sha256']:
                    mismatch += 1
        except OSError:
            missing += 1
out['files_checked'], out['files_missing'], out['files_hash_mismatch'] = checked, missing, mismatch
out['change_log_entries'] = SupplierChangeLog.objects.count()
print(json.dumps(out, ensure_ascii=False, indent=1, default=str))
problems = [k for k in ('duplicate_supplier_aliases', 'duplicate_supplier_codes', 'non_party_suppliers', 'duplicate_codes') if out[k]]
problems += [k for k in ('candidates_in_two_contracts', 'auto_without_supplier', 'non_auto_with_supplier', 'extracted_without_cross_check',
                         'extracted_evidence_not_in_sources', 'files_missing', 'files_hash_mismatch') if out[k]]
if out['candidates_linked'] != out['candidates_real_contract']:
    problems.append('candidates_linked')
print('PROBLEMS: ' + ', '.join(problems) if problems else 'ALL CHECKS PASSED')
sys.exit(1 if problems else 0)
