"""Plain-language labels for technical codes shown to business users."""
from django import template

register = template.Library()


from functools import lru_cache
from pathlib import Path
import json


@lru_cache(maxsize=1)
def price_glossary():
    filename = Path(__file__).resolve().parent.parent / 'english_price_labels.json'
    return json.loads(filename.read_text(encoding='utf-8'))


@register.filter
def price_item_zh(value):
    """Local Chinese display translation; original BOQ strings stay unchanged."""
    text = str(value or '').strip()
    return price_glossary().get(text, value)


@register.filter
def price_has_translation(value):
    return price_item_zh(value) != value


UNIT_DISPLAY = {
    'Sum': '总价项', 'Lump Sum': '总价项', 'Job': '项',
    'Sm': '㎡', 'Sqm': '㎡', 'SM': '㎡', 'm2': '㎡', 'M2': '㎡',
    'Lm': '延米', 'LM': '延米', 'M': '米', 'm': '米',
    'Nos': '个', 'No': '个', 'Sets': '套', 'Set': '套',
    'Pcs': '件', 'Pc': '件', 'Kg': '千克', 'kg': '千克',
}


@register.filter
def price_unit_zh(value):
    return UNIT_DISPLAY.get(str(value or '').strip(), value or '—')


STAGES = {
    'CONTRACT_ATTACHMENT': '合同附件', 'QUOTATION': '报价', 'BUDGET': '预算', 'TENDER_BASE': '招标控制价',
    'BID_SUBMISSION': '投标报价', 'BID_COMPARISON': '评标比价', 'SUPPLEMENT': '补充协议', 'CHANGE': '变更',
    'SETTLEMENT': '结算', 'OTHER': '其他资料', 'UNKNOWN': '阶段未知', 'UNAPPROVED_MACHINE_INTAKE': 'PDF识别',
    'FORMAL': '正式发布',
}
KINDS = {'NATIVE': 'Excel清单', 'PARTIAL': 'Excel单价', 'EXCEL': '旧Excel', 'PDF': 'PDF识别', 'FORMAL': '正式价格'}


@register.filter
def stage_label(value):
    code = str(value or '').strip()
    if not code:
        return '阶段未知'
    pending = code.endswith('_UNCONFIRMED')
    base = code[:-len('_UNCONFIRMED')] if pending else code
    label = STAGES.get(base)
    if label is None:
        return code
    return label + ('（待核）' if pending else '')


@register.filter
def kind_label(value):
    return KINDS.get(str(value), value)


@register.filter
def unknown_dash(value):
    text = '' if value is None else str(value).strip()
    return '—' if text in ('', 'UNKNOWN', 'unknown', 'None') else value


CHECKS = {
    'MONEY_MATCH': ('金额已复核', 'ok'), 'EXACT_MATCH': ('金额已复核', 'ok'),
    'DISPLAY_ROUNDING_ONLY': ('金额一致（显示舍入）', 'ok'),
    'CURRENT_UNIT_PRICE_ONLY': ('仅单价', 'info'), 'FRAMEWORK_COMPONENT_UNIT_RATE': ('框架协议组价单价', 'info'),
    'EXPLICIT_PRICE_MISSING_QTY_OR_AMOUNT': ('缺数量或合价', 'info'),
    'MACHINE_PREFLIGHT_HOLD': ('PDF识别待核', 'warn'), 'MACHINE_PREFLIGHT_SOURCE_REVIEW_NEXT': ('PDF识别待核原件', 'warn'),
    'MISSING_MEASUREMENT_UNIT': ('缺计量单位', 'warn'), 'EXPLICIT_PRICE_MISSING_UNIT': ('缺计量单位', 'warn'),
    'UNVALIDATED_NUMERIC_PRICE_CONTEXT': ('单价含义待核', 'warn'), 'EXPLICIT_RATE_CONTEXT_REVIEW': ('单价含义待核', 'warn'),
    'MONEY_MISMATCH_REVIEW': ('金额不一致', 'danger'),
}


def _check(value):
    code = str(value or '')
    if code.startswith('MULTI_CONTEXT_RATE'):
        return ('多口径单价', 'info')
    return CHECKS.get(code, ('待核', 'muted'))


@register.filter
def check_label(value):
    return _check(value)[0]


@register.filter
def check_level(value):
    return _check(value)[1]


@register.simple_tag(takes_context=True)
def page_query(context, number):
    """Current query string with only the page number replaced."""
    params = context['request'].GET.copy()
    params['page'] = number
    return '?' + params.urlencode()


@register.filter
def bar_step(percent):
    """Percent (0–100) to the nearest .w0–.w10 width class step."""
    try:
        return max(0, min(10, round(float(percent) / 10)))
    except (TypeError, ValueError):
        return 0


@register.filter
def filename(path):
    return str(path or '').replace('\\', '/').rstrip('/').rsplit('/', 1)[-1]


@register.filter
def dirname(path):
    text = str(path or '').replace('\\', '/').rstrip('/')
    return text.rsplit('/', 1)[0] if '/' in text else ''


QUOTE_OPERATIONS = {
    'create': '新建报价', 'edit': '修改工程量/专业', 'remove': '删除子目', 'reference': '引用已确认历史价格',
    'reference_existing': '引用已确认历史价格', 'replace': '更换引用价格', 'manual_add': '手工添加子目',
    'manual_update': '编辑手工子目', 'candidate_reference': '价格库选价（人工参考）', 'import_boq': '导入工程量清单',
    'configure': '设置费用参数', 'restore': '恢复已删除子目',
}


@register.filter
def quote_operation(value):
    code = str(value or '')
    return QUOTE_OPERATIONS.get(code.split('.', 1)[-1], code)


@register.filter
def tier_label(value):
    from backend.ingestion.unified_prices import TIER_LABELS
    try:
        return TIER_LABELS.get(int(value), '')
    except (TypeError, ValueError):
        return ''


AUDIT_EXACT = {
    'source.parse': '原件解析入库', 'source.import': '原件登记导入', 'source.ocr': 'PDF文字识别（历史）',
    'price.real_loop.prepare_review': '准备价格人工核对', 'price.real_loop.human_review': '价格人工核对',
    'price.file_review.confirm': '按文件批量核对确认', 'price.batch.package_check': '价格批次技术检查',
    'pdf.historical_price.publish': '发布PDF历史价格', 'analysis.report_created': '生成造价参考分析报告', 'analysis.question': '向AI提问分析报告',
    'catalog.propose': '提出资料归属关联', 'catalog.confirm': '确认资料归属关联（含系统自动登记提报附件）', 'catalog.undo': '撤回资料归属关联',
    'dev_access.enable': '开启开发调试权限', 'system.configure': '修改系统设置',
    'system.backup_restore_verified': '备份恢复验证', 'system.user_create': '创建用户',
}
AUDIT_PREFIX = [
    ('quotation.', '报价：'), ('system.user_', '用户权限：'), ('business.master.', '主数据确权：'),
    ('contract.authority.', '合同权威：'), ('integration_review.', '审核中心：'), ('price.draft.', '价格更正：'),
    ('price.', '价格：'), ('business.', '业务：'), ('catalog.', '资料关联：'), ('system.', '系统：'),
]
ENTITY_LABELS = {
    'QuoteDraft': '报价', 'CostAnalysisReport': '分析报告', 'SourceOccurrence': '原件',
    'PriceDraftRevision': '价格修订', 'ContractVersion': '合同版本', 'User': '用户',
    'ImportBatch': '导入批次', 'ExtractionSnapshot': '解析记录', 'CatalogChange': '资料归属变更',
    'BusinessMasterCandidate': '主数据候选', 'IntegrationReviewDecision': '审核决定',
    'PricePublication': '价格发布', 'RegistryBackup': '数据库备份', 'ReviewPreparation': '审核准备',
    'SystemConfiguration': '系统设置', 'WorkOrder': '工单', 'SettlementDraft': '结算单',
    'RuleVersion': '计价规则', 'SupplierContract': '供应商合同', 'Supplier': '供应商',
    'SupplierProject': '合作项目', 'ContractPriceSubmission': '合同价格提交',
    'SettlementIndicatorCandidate': '造价指标候选', 'MachinePriceIntake': 'PDF识别候选',
    'NativeExcelSource': 'Excel来源', 'NativeExcelPriceCandidate': 'Excel价格',
}


BUSINESS_ACTIONS = {
    'agreement.active': '协议生效', 'contract.authority': '确认合同适用性', 'prices.submit': '提交合同价格审核',
    'prices.review_1': '价格第一人独立审核', 'prices.review_2': '价格第二人独立审核', 'prices.confirm': '价格一人确认发布', 'prices.publish': '正式发布价格',
    'rule.proposed': '提出计价规则', 'rule.approved': '独立确认计价规则', 'rule.confirmed_as_version': '计价规则形成批准版本',
    'work_order.draft': '保存工单草稿', 'work_order.submitted': '提交工单', 'work_order.quantity_accepted': '独立核定工程量',
    'settlement.calculated': '生成结算计算', 'settlement.reviewed': '结算独立复核', 'settlement.approved': '结算批准并冻结',
    'source.explicit_grant': '授予原件访问权限', 'source.explicit_grant_revoked': '撤销原件访问权限', 'master.confirmed': '确认合同主数据', 'master.rejected': '退回合同主数据',
}


@register.filter
def audit_label(value):
    code = str(value or '')
    if code in AUDIT_EXACT:
        return AUDIT_EXACT[code]
    if code.startswith('business.') and code[len('business.'):] in BUSINESS_ACTIONS:
        return BUSINESS_ACTIONS[code[len('business.'):]]
    for prefix, label in AUDIT_PREFIX:
        if code.startswith(prefix):
            rest = code[len(prefix):]
            return label + QUOTE_OPERATIONS.get(rest, rest.replace('_', ' '))
    return code


@register.filter
def entity_label(value):
    return ENTITY_LABELS.get(str(value), '其他记录')


RELATION_LABELS = {
    'EXACT_DUPLICATE': ('完全重复', '同一文件内容、同一位置的重复记录，已折叠，只计一次'),
    'IDENTICAL_FILE_CONTENT': ('相同文件内容', '不同路径下的文件内容完全一致，不能重复当作不同成交价'),
    'IDENTICAL_CELL_CONTEXT_REVIEW': ('相同单元格待核', '多处出现相同单元格内容，需确认是否为同一价格'),
    'CONTRACT_CODE_CANDIDATE': ('合同编号相同（候选）', '新旧文件含相同合同编号，只是线索，尚未确认为同一合同'),
    'VERSION_OR_SUPPLIER_REVIEW': ('版本或供应商待核', '可能是同一报价的不同版本或不同供应商，需人工区分'),
    'PDF_EXCEL_CONFLICT': ('PDF识别与Excel不一致', '历史PDF识别结果与原生Excel数值不同，以原生Excel为准核对'),
    'PDF_ONLY': ('仅有PDF识别', '没有对应的原生Excel，只能作历史追溯'),
    'NON_PRICE_OR_DUPLICATE_SUMMARY': ('汇总或非价格行', '合计、小计等行，不是单项价格'),
    'UNRESOLVED': ('未建立对应', '尚未证明与其他记录是同一业务明细，保留为独立候选'),
}
KIND_NAMES = {'PARTIAL': 'Excel独立单价', 'NATIVE': 'Excel清单价格', 'EXCEL': '旧Excel', 'PDF': 'PDF识别', 'FILE': '文件',
              'SOURCE': '来源', 'OLD_FILE': '旧文件', 'EXCEL_FILE': 'Excel文件', 'EXCEL_CANDIDATES': 'Excel候选',
              'FORMAL': '正式价格'}
BASIS_LABELS = {
    'source_sha256': '文件指纹', 'same_content': '内容相同', 'business_identity_confirmed': '业务身份已确认',
    'approval': '已批准', 'shared_codes': '共同合同编号', 'new_stage': '新资料阶段', 'old_stage': '旧资料阶段',
    'pdf_sha256': 'PDF文件指纹', 'pdf_source_id': 'PDF来源编号',
}


@register.filter
def relation_title(value):
    return RELATION_LABELS.get(str(value), (str(value), ''))[0]


@register.filter
def relation_note(value):
    return RELATION_LABELS.get(str(value), ('', ''))[1]


@register.filter
def kind_name(value):
    return KIND_NAMES.get(str(value), value)


@register.filter
def basis_lines(basis):
    """Relation evidence as readable label/value pairs; unknown keys fall back to their name."""
    if not isinstance(basis, dict):
        return []
    rows = []
    for key, value in basis.items():
        if isinstance(value, bool):
            value = '是' if value else '否'
        elif isinstance(value, (list, tuple)):
            value = '、'.join(str(v) for v in value)
        elif isinstance(value, dict):
            value = '；'.join(f'{BASIS_LABELS.get(k, k)}：{v}' for k, v in value.items())
        elif str(key).endswith('stage'):
            value = stage_label(value)
        rows.append((BASIS_LABELS.get(key, key), value))
    return rows


EVIDENCE_KINDS = {
    'CURRENT_UNIT_PRICE_ONLY': '仅有当前单价（无工程量和合价）',
    'EXPLICIT_PRICE_MISSING_QTY_OR_AMOUNT': '有明确单价，缺工程量或合价',
    'EXPLICIT_PRICE_MISSING_UNIT': '有明确单价，缺计量单位',
    'EXPLICIT_RATE_CONTEXT_REVIEW': '明确单价列，口径待核',
    'FRAMEWORK_COMPONENT_UNIT_RATE': '框架协议组成单价',
    'MISSING_MEASUREMENT_UNIT': '缺计量单位',
    'UNVALIDATED_NUMERIC_PRICE_CONTEXT': '数值单价，数量金额关系未验证',
    'PREVIOUS_CONTRACT_PRICE_REFERENCE': '往期合同参考价',
}
AMOUNT_CHECKS = {
    'MATCH_WITHOUT_UNIT': '数量×单价与合价一致（原表无单位）',
    'NOT_APPLICABLE': '不适用（缺数量或合价）',
    'MULTI_CONTEXT_REVIEW': '多口径单价，需分别核实',
    'UNVALIDATED_NUMERIC_SEGMENT': '数量、单价、合价关系未验证',
    'UNIT_RATE_COMPONENTS_MATCH': '单价组成项相加一致',
    'MONEY_MISMATCH_REVIEW': '金额不一致，待核',
}
REVIEW_STATES = {'INCOMPLETE_REVIEW_ONLY': '信息不完整，仅供核对（未批准）'}
COLUMN_ROLES = (('name', '名称'), ('unit', '单位'), ('qty', '工程量'), ('rate', '单价'), ('amount', '合价'))


@register.filter
def evidence_kind_label(value):
    code = str(value or '')
    if code.startswith('MULTI_CONTEXT_RATE_COL_'):
        return f'多口径单价（原表第{code.rsplit("_", 1)[-1]}列）'
    return EVIDENCE_KINDS.get(code, '其他单价证据')


@register.filter
def amount_check_label(value):
    return AMOUNT_CHECKS.get(str(value or ''), '其他核验结果')


@register.filter
def review_state_label(value):
    return REVIEW_STATES.get(str(value or ''), '待核')


@register.filter
def columns_text(value):
    """Which original sheet column held each field, e.g. 名称第3列 · 单位第6列 · 单价第11列."""
    if not isinstance(value, dict):
        return ''
    parts = [f'{label}第{value[key] + 1}列' for key, label in COLUMN_ROLES if isinstance(value.get(key), int)]
    return ' · '.join(parts) or '未记录'


@register.filter
def match_project(match):
    from backend.analysis.work_steps import project_folder
    try:
        return project_folder(match)
    except Exception:
        return ''


@register.filter
def source_name(value):
    """File name of a registered Excel source given its stored id such as NATIVE:<uuid>."""
    from backend.core.models import NativeExcelSource
    raw = str(value or '').split(':')[-1]
    try:
        return filename(NativeExcelSource.objects.get(pk=raw).relative_path)
    except Exception:
        return '来源文件（编号见审计）'


STATUS_TAGS = {'priced': 'tag-ok', 'scenario': 'tag-info', 'unit_only': 'tag-info', 'limited': 'tag-warn', 'dispersed': 'tag-warn', 'auxiliary_only': 'tag-info', 'unpriceable': 'tag-danger'}


@register.filter
def report_outdated(report):
    from backend.analysis.services import outdated_reason
    return bool(outdated_reason(report.payload))


@register.filter
def status_tag(value):
    return STATUS_TAGS.get(str(value), '')


@register.filter
def required_items(items):
    return [item for item in items if item['required']]


@register.filter
def other_items(items):
    return [item for item in items if not item['required']]


@register.filter
def priced_items(items):
    return [item for item in items if item['required'] and item['status'] in ('priced', 'scenario', 'unit_only')]


@register.filter
def usable_samples(items):
    """Samples in cohorts that met every condition; the rest are observations only."""
    return sum(cohort['samples'] for item in items for cohort in item['cohorts'] if cohort['reliable'] and cohort.get('tier') != 'auxiliary')


@register.filter
def observed_samples(items):
    return sum(cohort['samples'] for item in items for cohort in item['cohorts'] if not cohort['reliable'])


@register.filter
def unreliable_cohorts(cohorts):
    return [cohort for cohort in cohorts if not cohort['reliable']]
