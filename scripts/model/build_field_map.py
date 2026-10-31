"""Map all T03 conceptual fields to concrete models or explicit JSON slots."""
import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAP = {
 'request': {
 'request_id':'RequestSnapshot.request_key', 'intent':'RequestSnapshot.intent', 'raw_description':'RequestSnapshot.raw_description',
 'business_category':'RequestSnapshot.business_category', 'site_location':'RequestSnapshot.location', 'work_family':'RequestSnapshot.work_family',
 'scope_boundary':'RequestSnapshot.conditions.scope_boundary', 'quantity_value':'RequestSnapshot.quantity_value', 'quantity_state':'RequestSnapshot.quantity_state',
 'unit_raw':'RequestSnapshot.unit_raw', 'unit_id':'RequestSnapshot.unit_id', 'measurement_basis':'RequestSnapshot.conditions.measurement_basis',
 'attributes':'RequestSnapshot.attributes', 'work_date':'RequestSnapshot.work_date; RequestSnapshot.work_date_state',
 'agreement_version_id':'RequestSnapshot.agreement_version', 'allowed_price_stages':'RequestSnapshot.conditions.allowed_price_stages',
 'zero_reason':'RequestSnapshot.zero_reason', 'confirmation_actor_time':'RequestSnapshot.confirmation_actor; RequestSnapshot.confirmed_at'},
 'price_fact': {
 'fact_version_id':'PriceRevision.id', 'case_cluster_id':'PriceRevision.line.contract.cluster', 'source_occurrence_id':'PriceRevision.primary_evidence.occurrence',
 'source_line_locator':'PriceRevision.primary_evidence.locator', 'code_raw':'PriceRevision.code_raw', 'name_raw':'PriceRevision.name_raw',
 'specification_raw':'PriceRevision.specification_raw', 'professional_context':'PriceRevision.profession', 'business_stage':'PriceRevision.stage',
 'quantity_basis_kind':'PriceRevision.quantity_basis_kind', 'quantity_raw':'PriceRevision.quantity_raw', 'unit_raw_and_id':'PriceRevision.unit_raw; PriceRevision.unit_id',
 'unit_price_raw':'PriceRevision.unit_price_raw', 'unit_price_decimal':'PriceRevision.unit_price_value', 'amount_raw_and_decimal':'PriceRevision.amount_raw; PriceRevision.amount_value',
 'currency':'PriceRevision.currency', 'tax_basis':'PriceRevision.tax_basis', 'pricing_mode':'PriceRevision.pricing_mode',
 'supply_and_service_scope':'PriceRevision.supply_mode; PriceRevision.scope', 'components_raw':'PriceRevision.components_raw',
 'included_excluded_scope':'PriceRevision.scope', 'business_date_and_kind':'PriceRevision.business_date; PriceRevision.business_date_kind',
 'authority_version_state':'PriceRevision.line.contract.authority_state; PriceRevision.field_states.authority',
 'field_review_state':'PriceRevision.field_states; PriceRevision.reviews', 'issue_ids':'PriceRevision.blocking_issues',
 'publication_state':'PriceRevision.publication; AuditEvent.operation'},
 'evidence': {
 'source_id':'Evidence.occurrence.id', 'content_sha256':'Evidence.occurrence.asset.sha256',
 'original_path_and_name':'Evidence.occurrence.original_path', 'parent_archive_chain':'SourceOccurrence.parent; SourceOccurrence.member_path',
 'locator':'Evidence.locator; Evidence.locator_raw', 'extraction_method_and_version':'Evidence.extraction_method; Evidence.extraction_version',
 'raw_value_and_normalized_value':'Evidence.raw_observation; PriceRevision.source_snapshot', 'controlled_copy_uri':'Evidence.occurrence.asset.storage_key',
 'access_scope':'SourceGrant.occurrence; SourceGrant.user; SourceGrant.revoked_at', 'review_record_ids':'ReviewDecision.evidence'},
 'settlement_line': {
 'line_version_id':'SettlementLine.id; SettlementLine.draft.revision', 'request_item_id':'SettlementLine.request',
 'measurement_record':'SettlementLine.measurement_record', 'single_price_fact_version_id':'SettlementLine.price',
 'measurement_derivation':'SettlementLine.derivation', 'line_amount':'SettlementLine.amount_value',
 'missing_price_request':'SettlementLine.missing_price_request', 'applicable_rule_version':'SettlementLine.draft.rule', 'readiness_reasons':'SettlementLine.readiness_reasons'}}
FUTURE = {
 'request.scope_boundary':'JSON slot; typed scope confirmation T12/T24',
 'request.measurement_basis':'JSON slot; semantic matching T13',
 'request.allowed_price_stages':'JSON slot; stage filtering T13',
 'price_fact.publication_state':'Publication record represents release; withdrawal event/read projection T10, freeze T19',
 'price_fact.field_review_state':'Review structure present; blind-label UI/transactional approval T10',
 'evidence.raw_value_and_normalized_value':'Per-field parser observations T07/T08; price raw/typed already stored',
 'settlement_line.measurement_record':'Structured snapshot slot; confirmation T18',
 'settlement_line.measurement_derivation':'Structured snapshot slot; approved geometry T17/T18',
 'settlement_line.missing_price_request':'Structured snapshot slot; missing-price workflow T24',
 'settlement_line.line_amount':'Nullable storage only; calculation T17/T18, approval T19',
 'settlement_line.readiness_reasons':'Storage only; production readiness aggregation T24'}
with (ROOT / 'docs/domain/field-dictionary.csv').open(encoding='utf-8-sig', newline='') as f:
    source = list(csv.DictReader(f))
rows = []
for item in source:
    key = item['entity'] + '.' + item['field']
    target = MAP[item['entity']][item['field']]
    rows.append({'concept':key, 'model_path':target, 'implementation_boundary':FUTURE.get(key, 'Storage contract present; business/API workflow implemented in its scheduled task'),
                 'unknown_policy':item['unknown_policy'], 'source_example':item['source_example']})
with (ROOT / 'docs/data-model/field-map.csv').open('w', encoding='utf-8-sig', newline='') as f:
    writer = csv.DictWriter(f, fieldnames=list(rows[0])); writer.writeheader(); writer.writerows(rows)
print({'conceptual_fields_mapped':len(rows)})
