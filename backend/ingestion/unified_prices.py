"""Database UNION over existing evidence stores, with no copied price facts."""
import json
import re
from django.db.models import Q, Value, CharField, IntegerField, F, Case, When
from django.db.models.functions import Cast, Coalesce, Concat
from backend.core.models import (NativeExcelPriceCandidate, NativeExcelPartialPriceEvidence,
                                 ExcelPriceIntake, MachinePriceIntake, PriceEvidenceRelation)

FIELDS = ('kind', 'item_id', 'item', 'spec', 'unit_value', 'qty', 'rate', 'amount_value', 'project',
          'path', 'sha', 'sheet', 'row', 'stage', 'building_value', 'status', 'context_text')
# Source policy: the 2025-2026 native Excel batch is the primary price basis (tier 1);
# first-batch Excel is supplementary (tier 2). Unapproved PDF machine candidates (tier 3)
# are kept for traceability and specialist queries only and never join daily search,
# recommendation or pricing unless explicitly requested.
PRIMARY_BATCH_MARK = '2025-2026'
TIER_LABELS = {1: '第二批原生Excel', 2: '第一批Excel', 3: '历史PDF识别'}


# The same unit and the same kind of work are written many ways in the source sheets. A filter on
# one spelling must find the others, otherwise correct records are silently left out.
UNIT_FAMILIES = (
    ('m2', 'M2', '㎡', 'm²', 'M²', '平米', '平方米', '平方'),
    ('m', 'M', '米', '延米', 'lm', 'Lm', 'LM'),
    ('m3', 'M3', 'm³', '立方米', '立方'),
)
SYNONYMS = (
    ('修复', '修补', '恢复', '修缮', '复原'),
)


def unit_variants(unit):
    unit = str(unit or '').strip()
    for family in UNIT_FAMILIES:
        if unit.lower() in [f.lower() for f in family]:
            return list(family)
    return [unit] if unit else []


UNIT_DISPLAY = ('㎡', 'm', 'm³')


def canonical_unit(unit):
    """One display spelling per equivalent unit group, so statistics do not split one unit in four."""
    text = str(unit or '').strip()
    for family, display in zip(UNIT_FAMILIES, UNIT_DISPLAY):
        if text.lower() in [f.lower() for f in family]:
            return display
    return text


def term_variants(term):
    for group in SYNONYMS:
        if term in group:
            return list(group)
    return [term]


TERM_SEPARATORS = r'[\s,，、;；。:：（）()【】\[\]“”"《》/]+'
# Bill wording joins the action and its object ("拆除地面"); history also writes "地面拆除" or
# "拆除原有地面", so these words split a term and every part must still match.
ACTION_WORDS = re.compile('(拆除|拆卸|铲除|凿除|保护)')
LOCATION_NOTE = re.compile(r'[（(][^（）()]*[）)]')
SPEC_LABELS = re.compile(r'(规格型号|做法说明|其中)[：:]')


def query_terms(value):
    terms = []
    for term in re.split(TERM_SEPARATORS, str(value or '').strip()[:150]):
        terms += [part for part in ACTION_WORDS.split(term) if part]
    return list(dict.fromkeys(terms))[:6]


def line_query(name):
    """Search words for a bill item; a location in brackets says where, not what was priced."""
    return ' '.join(query_terms(LOCATION_NOTE.sub('', str(name or '')).strip() or name))


def line_spec(specification):
    return ' '.join(query_terms(SPEC_LABELS.sub('', str(specification or ''))))


def includes_pdf(params):
    return params.get('kind') == 'PDF' or str(params.get('include_pdf', '')).lower() in ('1', 'yes', 'true', 'on')


def unified_queryset(params, allowed_pdf=None, source_keys=None, actor=None, access_action=None):
    native = NativeExcelPriceCandidate.objects.exclude(technical_resolution__disposition='COST_ANALYSIS_NOT_BOQ')
    partial = NativeExcelPartialPriceEvidence.objects.all()
    old = ExcelPriceIntake.objects.all()
    pdf = MachinePriceIntake.objects.all()
    from backend.workbench import document_access
    if document_access.enabled():
        from backend.workbench.document_middleware import current_actor, current_action
        from backend.workbench.document_access import filter_price_sources
        native, partial, old, pdf = filter_price_sources(native, partial, old, pdf,
            actor if actor is not None else current_actor.get(), access_action or current_action.get())
    if source_keys is not None:
        native_ids=[s[7:] for s in source_keys if s.startswith('NATIVE:')]
        native=native.filter(source_id__in=native_ids);partial=partial.filter(source_id__in=native_ids)
        old=old.filter(source_id__in=[s for s in source_keys if ':' not in s])
        pdf=pdf.filter(source_sha256__in=[s[4:] for s in source_keys if s.startswith('PDF:')])
    if allowed_pdf is not None:
        pdf = pdf.filter(source_sha256__in=allowed_pdf)
    aliases = PriceEvidenceRelation.objects.filter(relation__in=['EXACT_DUPLICATE', 'MATCHED_EXCEL'])
    old = old.exclude(id__in=aliases.filter(left_kind='EXCEL').values('left_key'))
    partial = partial.exclude(id__in=aliases.filter(left_kind='PARTIAL').values('left_key'))
    pdf = pdf.exclude(id__in=aliases.filter(left_kind='PDF').values('left_key'))
    pdf = pdf.exclude(id__in=PriceEvidenceRelation.objects.filter(left_kind='PDF',
        relation='NON_PRICE_OR_DUPLICATE_SUMMARY',basis__auto_suppress=True,
        basis__exclusion_evidence_verified=True).values('left_key'))
    sources = [
        ('NATIVE', native, {'item': 'item_name', 'spec': 'specification', 'unit_value': 'unit', 'qty': 'quantity_raw',
          'rate': 'unit_price_raw', 'amount_value': 'amount_raw', 'project': 'source__project_group_candidate',
          'path': 'source__relative_path', 'sha': 'source__source_sha256', 'sheet': 'worksheet', 'row': 'source_row',
          'stage': 'price_stage_candidate', 'building_value': 'building', 'status': 'amount_check', 'context_text': 'source_columns'}),
        ('PARTIAL', partial, {'item': 'item_name', 'spec': 'specification', 'unit_value': 'unit_raw', 'qty': 'quantity_raw',
          'rate': 'unit_price_raw', 'amount_value': 'amount_raw', 'project': 'source__project_group_candidate',
          'path': 'source__relative_path', 'sha': 'source__source_sha256', 'sheet': 'worksheet', 'row': 'source_row',
          'stage': 'source__document_stage_candidate', 'building_value': 'building', 'status': 'evidence_kind', 'context_text': 'source_columns'}),
        ('EXCEL', old, {'item': 'item_name', 'spec': 'specification', 'unit_value': 'unit', 'qty': 'quantity_raw',
          'rate': 'unit_price_raw', 'amount_value': 'amount_raw', 'project': 'source_path', 'path': 'source_path',
          'sha': 'source_sha256', 'sheet': 'worksheet', 'row': 'original_row', 'stage': 'price_stage',
          'status': 'amount_validation'}),
        ('PDF', pdf, {'item': 'item_name', 'unit_value': 'unit_raw', 'qty': 'quantity_raw', 'rate': 'unit_price_raw',
          'amount_value': 'amount_raw', 'project': 'group_key', 'path': 'occurrence__original_path',
          'sha': 'source_sha256', 'row': 'page', 'stage': 'publication_status', 'status': 'preliminary_preflight'}),
    ]
    queries = []
    for kind, queryset, mapping in sources:
        if params.get('kind') and params['kind'] != kind:
            continue
        if kind == 'PDF' and not includes_pdf(params):
            continue
        ann = {'kind': Value(kind), 'item_id': Cast('id', CharField())}
        if kind in ('NATIVE', 'PARTIAL'):
            ann['tier'] = Case(When(source__original_root__contains=PRIMARY_BATCH_MARK, then=Value(1)),
                               default=Value(2), output_field=IntegerField())
        else:
            ann['tier'] = Value(2 if kind == 'EXCEL' else 3, output_field=IntegerField())
        for key in FIELDS[2:]:
            ann[key] = Cast(F(mapping[key]), IntegerField() if key == 'row' else CharField()) if key in mapping else Value('')
        if kind == 'NATIVE':
            ann['rate'] = Case(When(technical_resolution__disposition='COLUMN_ALIGNED_ARITHMETIC',
                then=F('technical_resolution__verified_rate_raw')), default=F('unit_price_raw'), output_field=CharField())
        if kind in ('NATIVE', 'PARTIAL'):
            ann['context_text'] = Concat(Cast('source_columns', CharField()), Value(' '),
                Cast('source__findings', CharField()), Value(' '), F('source__contract_codes_candidate'), output_field=CharField())
        queryset = queryset.annotate(**ann)
        if params.get('sha'):
            queryset=queryset.filter(sha=params['sha'][:64])
        if params.get('record'):
            import uuid
            try:record_id=uuid.UUID(str(params['record']))
            except (ValueError,AttributeError,TypeError):queryset=queryset.none()
            else:queryset=queryset.filter(pk=record_id)
        if params.get('unit'):
            unit_query = Q()
            for variant in unit_variants(params['unit'][:100]):
                unit_query |= Q(unit_value__iexact=variant)
            queryset=queryset.filter(unit_query)
        for term in query_terms(params.get('spec', '')):
            # Source sheets often keep the specification inside the item name.
            queryset = queryset.filter(Q(spec__icontains=term) | Q(item__icontains=term))
        own_text = Q()
        name_text = Q()
        for key in ('q', 'project', 'contract', 'supplier', 'floor', 'area', 'year', 'category'):
            value = params.get(key, '').strip()[:150]
            # Keywords separated by spaces or Chinese punctuation must all match.
            terms = query_terms(value) if key == 'q' else ([value] if value else [])
            for term in terms:
                # Each word may be written in any of its equivalent forms; every word must still match.
                condition = Q()
                own_term = Q()
                name_term = Q()
                for variant in (term_variants(term) if key == 'q' else [term]):
                    if key == 'q':
                        own_term |= Q(item__icontains=variant) | Q(spec__icontains=variant)
                        name_term |= Q(item__icontains=variant)
                    escaped = json.dumps(variant, ensure_ascii=True)[1:-1]
                    condition |= (Q(item__icontains=variant) | Q(spec__icontains=variant) |
                        Q(project__icontains=variant) | Q(path__icontains=variant) | Q(context_text__icontains=variant) |
                        Q(context_text__icontains=escaped))
                queryset = queryset.filter(condition)
                if key == 'q':
                    own_text &= own_term
                    name_text &= name_term
        if params.get('building'):
            value = params['building'][:40]
            queryset = queryset.filter(Q(building_value=value) | Q(path__icontains=value))
        if params.get('stage'):
            queryset = queryset.filter(stage__icontains=params['stage'][:60])
        if own_text.children:
            # A preferred specification only orders the rows; it never removes a valid price.
            preferred = name_text
            for term in query_terms(params.get('prefer', '')):
                preferred &= Q(spec__icontains=term) | Q(item__icontains=term)
            queryset = queryset.annotate(basis=Case(When(own_text, then=Value(0)), default=Value(1), output_field=IntegerField()),
                name_fit=Case(When(preferred, then=Value(0)), When(name_text, then=Value(1)), default=Value(2), output_field=IntegerField()))
        else:
            queryset = queryset.annotate(basis=Value(0, output_field=IntegerField()), name_fit=Value(0, output_field=IntegerField()))
        queries.append(queryset.order_by().values(*FIELDS, 'tier', 'basis', 'name_fit'))
    if not queries:
        return sources[0][1].none().annotate(kind=Value('')).values('kind')
    return queries[0].union(*queries[1:], all=True).order_by('basis', 'tier', 'name_fit', 'path', 'sheet', 'row', 'kind', 'item_id')
