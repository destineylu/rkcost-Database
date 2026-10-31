"""Map fixed T04 candidates into a test database. Not a production ingestion command."""
import json
import re
from pathlib import Path
from backend.core.models import CaseCluster, ContractVersion, ScopeZone, SourceAsset, SourceOccurrence, Evidence, PriceLine, PriceRevision
from backend.core.validation import exact_decimal, canonical_digest

ROOT = Path(__file__).resolve().parents[2]


def read(p):
    return json.loads((ROOT / p).read_text(encoding='utf8'))


def seed_candidates():
    rows = read('eval/candidates/price-records.json')
    manifest = read('eval/candidates/build-manifest.json')
    a5 = read('eval/candidates/a5-project.json')
    # Known professional context is from source file grouping, not keyword inference.
    professions = {'F2141': 'low_voltage', 'F2142': 'demolition', 'F2143': 'electrical', 'F2145': 'decoration', 'F2146': 'hvac', 'F3529': 'water'}
    clusters = {}; contracts = {}; sources = {}
    for key, name, kind in [('A9-restoration', 'A9装修恢复合同候选', 'project'),
                            ('framework-086', '框架086协议候选（目录别名）', 'framework'),
                            ('A5-mixed-contract', 'A5混合区域合同候选', 'project')]:
        clusters[key], _ = CaseCluster.objects.get_or_create(key=key, defaults={'name': name, 'kind': kind})
    source_clusters = {r['evidence']['source_id']: r['cluster_id'] for r in rows}
    source_clusters.update({'F2140': 'A9-restoration', 'F2047': 'framework-086',
                            **{k: 'A5-mixed-contract' for k in ['F2214', 'F2215', 'F2220', 'F2225']}})
    for fid, source in manifest['source_originals'].items():
        asset, _ = SourceAsset.objects.get_or_create(sha256=source['sha256'], defaults={'size_bytes': source['bytes'], 'extension': source['extension']})
        occurrence, _ = SourceOccurrence.objects.get_or_create(registry_namespace='inventory-v1', registry_id=fid,
            defaults={'asset': asset, 'original_path': source['path'], 'cluster': clusters[source_clusters[fid]]})
        sources[fid] = occurrence
    for key, body_source in [('A9-restoration', 'F2140'), ('framework-086', 'F2047'), ('A5-mixed-contract', 'F2214')]:
        locator = {'kind': 'pdf', 'page': 3} if body_source == 'F2047' else {'kind': 'body', 'block': 'B29' if body_source == 'F2214' else 'B27:B32'}
        evidence, _ = Evidence.objects.get_or_create(occurrence=sources[body_source], key='contract-body', extraction_version='T05-mapping-v1',
            defaults={'locator_raw': 'PDF p3' if body_source == 'F2047' else locator['block'], 'locator': locator,
                      'extraction_method': 'source_registration_candidate', 'raw_observation': {'authority_confirmed': False}})
        snapshot = a5 if key == 'A5-mixed-contract' else {'cluster_alias': key, 'authority_confirmed': False, 'business_number_confirmed': False}
        contracts[key], _ = ContractVersion.objects.get_or_create(cluster=clusters[key], version=1,
            defaults={'name': clusters[key].name, 'primary_evidence': evidence, 'snapshot': snapshot,
                      'pricing_mode': 'fixed_total_with_fixed_component_prices_candidate' if key != 'framework-086' else 'unit_rate_candidate'})
    zones = {}
    for r in rows:
        key = (r['cluster_id'], r['zone'])
        if key not in zones:
            defaults = {'business_category': r['business_category_candidate'], 'location': {'zone_raw': r['zone']}, 'evidence': contracts[key[0]].primary_evidence}
            if key[0] == 'A5-mixed-contract':
                zone = next(z for z in a5['zones'] if z['zone'] == key[1])
                defaults.update(area_raw='约' + zone['area_approx_m2'], area_value=exact_decimal(zone['area_approx_m2']),
                                area_basis='contract_building_area', area_state='provided_unconfirmed',
                                scope={'category_evidence_locator': zone['locator']})
            zones[key], _ = ScopeZone.objects.get_or_create(contract=contracts[key[0]], key=key[1], defaults=defaults)
        e = r['evidence']; fid = e['source_id']; source_fact = r.get('source_fact', r)
        if r['text_kind'] == 'original_saved_excel_cells':
            match = re.search(r"!'?([^']+)$", e['locator'])
            locator = {'kind': 'excel', 'worksheet': source_fact['worksheet'], 'cell_range': match.group(1) if match else f"B{source_fact['row']}:H{source_fact['row']}"}
        else:
            locator = {'kind': 'pdf', 'page': source_fact['page'], 'source_code_candidate': source_fact['code']}
        evidence, _ = Evidence.objects.get_or_create(occurrence=sources[fid], key=r['id'], extraction_version='T04-candidate-v1',
            defaults={'locator_raw': e['locator'], 'locator': locator, 'extraction_method': r['text_kind'],
                      'raw_text': (r['name'] + '\n' + (r['specification'] or '')) if r['text_kind'] == 'original_saved_excel_cells' else None,
                      'raw_observation': {'candidate_name': r['name'], 'candidate_specification': r['specification'], 'row_image': r.get('row_image')}})
        line, _ = PriceLine.objects.get_or_create(contract=contracts[r['cluster_id']], source_line_key=r['id'],
            defaults={'zone': zones[key], 'line_kind': 'measure' if r['id'] == 'F2219-BOQ-r35' else 'detail'})
        digest = canonical_digest(r)
        if PriceRevision.objects.filter(line=line, snapshot_sha256=digest).exists():
            continue
        previous = PriceRevision.objects.filter(line=line).order_by('-revision').first()
        native = r['text_kind'] == 'original_saved_excel_cells'
        PriceRevision.objects.create(line=line, revision=previous.revision + 1 if previous else 1, supersedes=previous,
            input_key=r['id'], snapshot_sha256=digest, primary_evidence=evidence,
            field_evidence={k: str(evidence.pk) for k in ['price', 'unit', 'name', 'specification', 'quantity', 'amount']},
            code_raw=source_fact.get('code_raw', source_fact.get('code')),
            name_raw=r['name'] if native else None, specification_raw=r['specification'] if native else None,
            name_candidate=r['name'], specification_candidate=r['specification'], text_kind=r['text_kind'],
            stage=r['stage'], profession=r.get('profession_candidate', professions.get(fid, 'unclassified')),
            unit_raw=r['unit_raw'], unit_id=r['unit_normalized'], quantity_raw=r['quantity_raw'], quantity_value=exact_decimal(r['quantity_raw']),
            quantity_basis_kind='original_contract_quantity' if native else 'quote_basis_not_actual_work',
            unit_price_raw=r['unit_price_raw'], unit_price_value=exact_decimal(r['unit_price_raw']),
            amount_raw=r['amount_raw'], amount_value=exact_decimal(r['amount_raw']),
            pricing_mode=contracts[r['cluster_id']].pricing_mode,
            blocking_issues=r['blocking_issue_ids'], source_snapshot=r)
    return {'clusters': CaseCluster.objects.count(), 'contracts': ContractVersion.objects.count(),
            'zones': ScopeZone.objects.count(), 'assets': SourceAsset.objects.count(),
            'occurrences': SourceOccurrence.objects.count(), 'lines': PriceLine.objects.count(), 'revisions': PriceRevision.objects.count()}
