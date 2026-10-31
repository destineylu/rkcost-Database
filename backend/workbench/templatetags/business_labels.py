from django import template
register=template.Library()
LABELS={'draft':'草稿','proposed':'待独立确认','approved':'已批准并冻结','confirmed_as_version':'已形成批准版本','calculated':'已计算待复核','submitted':'已提交待核量','quantity_accepted':'工程量已独立确认','returned':'已退回补证','withdrawn':'已撤回','reviewed':'已复核待审批','superseded':'已由更正版本替代','legacy_unprocessed':'原待核草稿',
    'review_1':'第一人审核','review_2':'第二人审核','accept':'通过','reject':'退回','needs_evidence':'待补证','included':'已含税','excluded':'未含税','add':'按约定另计税费','contractor_supplied':'承包方供料','owner_supplied':'甲方供料','mixed':'混合供料','true':'是','false':'否',
    'ROUND_HALF_UP':'逐行及税费到分四舍五入','ROUND_HALF_EVEN':'逐行及税费到分银行家舍入',
    'schema':'规则格式版本','creator_id':'提议人编号','tax_mode':'税费方式','tax_rate':'另计税率百分数','measurement_basis':'计量规则','rounding':'舍入方式','rounding_scope':'舍入范围','rate_factor':'协议单价调整系数','fixed_adjustment':'每工单固定调整金额','scope':'适用范围','evidence_id':'原件依据编号','contract_sha256':'协议材料指纹','adjustment_basis':'费用与调整依据','EACH_LINE_CENTS_THEN_TAX_CENTS':'先逐行到分再汇总，税费另行到分'}
LABELS.update({'active':'有效可办理','suspended':'已暂停办理','terminated':'已终止，仅供归档','pending':'适用性待确认'})
LABELS.update({'estimate':'估算价格','tender_initial':'首次投标报价','tender_revised':'修订投标报价',
    'contract_attachment_candidate':'合同附件价格（待业务确认）','contract_signed':'签署合同价格（须核对签署依据）',
    'change_submitted':'已报变更价格','audit_opinion':'审核意见价格','final_approved':'审定价格（须核对审批依据）',
    'paid':'已付款价格（须核对付款依据）','framework_quote_attachment':'框架协议报价附件'})
LABELS.update({'parsed':'已解析','work_order':'工单','supplement_approved':'协议外补充已额外审核','rule':'计价规则','settlement':'结算','agreement':'协议状态','demolition':'拆除工程','decoration':'装饰工程','hvac':'通风空调工程','electrical':'电气工程','other':'其他',
    'True':'是','False':'否','submitted_for_review':'已提交待审核','cancelled':'已取消','rejected':'已退回'})
@register.filter
def business_state(value):
    if isinstance(value,bool):return '是' if value else '否'
    return LABELS.get(str(value),value)


OBSERVATION_STATES={'DOCX_TEXT_EXTRACTED':'已提取Word正文','PATH_ONLY':'仅有文件名线索','BINARY_HINT_ONLY':'仅有旧版文件名线索，未读取正文','NATIVE_TEXT_OBSERVED':'已读取Excel单元格','READ_ERROR':'读取失败'}
EXTRACTION_METHODS={'source_preserving_parser':'原文保真解析','DOCX_SAVED_PARAGRAPH':'Word段落提取','BINARY_UTF16_NAME_HINT_UNVERIFIED':'旧版文件名线索（未核实）','NATIVE_SAVED_CELLS':'Excel单元格提取','FILE_NAME_HINT_UNVERIFIED':'文件名线索（未核实）'}


@register.filter
def observation_label(value):
    code=str(value or '')
    if code.startswith('READ_ERROR'):return OBSERVATION_STATES['READ_ERROR']
    return OBSERVATION_STATES.get(code,'未说明')


@register.filter
def method_label(value):
    return EXTRACTION_METHODS.get(str(value or ''),'未说明')


@register.filter
def locator_text(value):
    """Readable position of an extracted clue: sheet and cells, paragraph, or whole file."""
    if not isinstance(value,dict):return str(value or '')
    if value.get('worksheet'):return f"工作表“{value['worksheet']}” {value.get('cell_range','')}".strip()
    if value.get('block') not in (None,''):return f"正文第{value['block']}段"
    if value.get('page'):return f"第{value['page']}页"
    return '整份文件'


@register.filter
def package_label(value):
    """'<root>::<project folders>' to '第二批 · 装修恢复/A座实施/…' so same-titled packages can be told apart."""
    text=str(value or '').replace(chr(92),'/')
    root,_,rest=text.partition('::')
    batch='第二批原生Excel（2025-2026合同成本）' if '2025-2026' in root else '第一批'
    return f'{batch} · {rest}' if rest else batch
