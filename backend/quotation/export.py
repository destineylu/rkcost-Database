"""Editable engineering quotation workbook; monetary control is the existing Decimal service."""
import io
from decimal import Decimal
from .services import summary,pricing_summary,fail
from . import fee_calibration


def export_quote(quote):
    from scripts.ingest_native_reorganized_excel import load_workbook
    from openpyxl import Workbook
    from openpyxl.styles import Font,PatternFill,Alignment
    from openpyxl.utils import get_column_letter
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from backend.workbench.templatetags.ui_labels import stage_label,kind_label
    result=summary(quote)
    calibration=fee_calibration.calibrate(quote,result,category=quote.pricing_options.get('fee_category') or None) if result['rows'] else None
    pricing=pricing_summary(quote,result,calibration)
    pending=result['pending']
    incomplete=f'未完成：尚有{pending}行缺单价或工程量，合计不是完整报价' if pending else ''
    SOURCE={'MANUAL_BOQ':'导入清单（单价未选用）','MANUAL_REFERENCE':'人工参考，未批准','MANUAL':'本次手工录入','MANUAL_DRAFT':'本次手工录入','HISTORY':'已确认历史价格','PDF_FORMAL':'正式发布价格','NATIVE_FORMAL':'正式发布价格'}
    STATUS={'USER_UPLOADED_UNAPPROVED':'用户上传，未批准','MANUAL_REFERENCE':'人工参考，未批准','USER_ENTERED_UNVERIFIED':'手工录入，未核实','USER_SELECTED_REFERENCE_UNAPPROVED':'人工参考，未批准'}
    wb=Workbook();ws=wb.active;ws.title='工程报价书';trusted_formulas=set()
    from backend.workbench.runtime_config import current
    ws.append([current().get('quote_template_title') or '工程报价书']);ws.append(['工程项目',quote.name]);ws.append(['位置',quote.building,quote.floor])
    ws.append(['报价版本',quote.version]);ws.append(['报价说明',quote.notes,quote.pricing_options.get('notes','')])
    ws.append(['性质','报价草稿；人工参考不代表批准合同价格'+('；'+incomplete if incomplete else '')])
    headers=['序号','工程类别','项目名称','规格和项目特征','单位','工程量','单价','合价','来源及审核状态','备注']
    ws.append(headers);sources=wb.create_sheet('来源参考记录')
    sources.append(['清单序号','来源类型','来源标识','参考原文件','参考工作表/页','参考原行','参考SHA256','阶段','核验状态','原始参考单价','报价采用单价','上传清单原件','清单SHA256','清单工作表','清单原行'])
    def numeric(raw):
        if raw in (None,''):return None
        value=Decimal(str(raw))
        return float(value) if len(value.as_tuple().digits)<=15 else str(raw)
    for i,row in enumerate(result['rows'],1):
        data=row['data'];ref=data.get('reference_evidence',{});boq=data.get('boq_evidence',{})
        qty=numeric(row['line'].quantity);rate=numeric(data['unit_price']);amount=numeric(row['amount'])
        n=ws.max_row+1
        ws.append([i,row['discipline_label'],data['name'],data.get('specification',''),data['unit'],qty,rate,
            f'=ROUND(F{n}*G{n},2)' if isinstance(qty,(int,float)) and isinstance(rate,(int,float)) else amount,
            SOURCE['MANUAL_REFERENCE'] if data.get('source_type')=='MANUAL_REFERENCE' else data.get('stage_label',''),data.get('quote_notes','')])
        if isinstance(qty,(int,float)) and isinstance(rate,(int,float)):trusted_formulas.add((ws.title,f'H{n}'))
        sources.append([i,SOURCE.get(data.get('source_type','HISTORY'),'历史价格'),(kind_label(ref.get('kind',''))+'：'+ref.get('item_id','')) if ref else data.get('candidate_id',''),ref.get('path',data.get('source_file','')),
            ref.get('sheet',data.get('row_position','')),ref.get('row',''),ref.get('sha',data.get('source_sha256','')),
            stage_label(ref['stage']) if ref.get('stage') else data.get('stage_label',''),STATUS.get(data.get('status',''),data.get('status','')),ref.get('rate',data['unit_price']),data['unit_price'],
            data.get('source_file','') if boq else '',boq.get('sha256',''),boq.get('worksheet',''),boq.get('row','')])
    ws.append([]);ws.append(['专业汇总'])
    for sub in result['subtotals']:ws.append([sub['label'],None,None,None,None,None,None,numeric(sub['amount'])])
    ws.append(['清单合计（数据库核算）'+('——'+incomplete if incomplete else ''),None,None,None,None,None,None,numeric(result['total'])])
    est=pricing['estimate'];label_total='报价总价' if pricing['ready'] else '报价总价（估算）'
    blank=[None]*5;states=est['state_labels']
    ws.append(['报价状态',est['overall_label']+('；待按计价规定核对：'+'、'.join(est['regulation_pending']) if est['regulation_pending'] else '')])
    if est['all_fees']!='0.00':
        ws.append(['措施费、规费计取基数',f"分部分项 {est['base']} 扣除已含全部取费子目 {est['all_fees']}",*blank,numeric(est['fee_base'])])
    ws.append(['措施项目费',est['measures_note'],*blank,numeric(est['measures'])])
    if est['safety'] is not None:
        ws.append(['其中：安全文明施工费',('核定金额' if est['safety_fixed'] else est['safety_rate']+'%，按历史样本占分部分项比例估算')
                   +'；不可竞争费用；'+states['safety'],*blank,numeric(est['safety'])])
        ws.append(['其中：其他措施费',est['other_measures_rate']+'%',*blank,numeric(est['other_measures'])])
    if est['other_items']!='0.00':ws.append(['其他项目费','暂列金额、计日工、总承包服务费等',*blank,numeric(est['other_items'])])
    ws.append(['规费',est['fees_note']+'；'+states['fees'],*blank,numeric(est['fees'])])
    ws.append(['税费口径',{'unset':'未选计税方法（按一般计税估算）','included':'已含税，不另计','add':'另计税金'}[pricing['tax_basis']],pricing['tax_rate'] or est['tax_rate']])
    ws.append(['税金',est['tax_note']+'；'+states['tax'],*blank,numeric(est['tax'])])
    for check in est['source_checks']:
        ws.append(['计价口径核查',f"{check['count']} 行 · {check['amount']} 元：{check['text']}"
                   +(f"（潜在多计税金 {est['basis_check']['unknown_tax_risk']} 元）" if check['kind']=='unknown' else '')])
    ws.append([label_total,'' if pricing['ready'] else '措施费按历史样本推荐或默认费率、税金按计税方法估算，仅供参考'+('；'+incomplete if incomplete else ''),*blank,numeric(est['total'])])
    ws.append(['精度说明','超过Excel15位有效数字的数值按原始文本保留，以数据库金额核算为准。'])
    ws.append(['编辑说明','本页汇总保留导出时数据库核算结果。修改清单后请查看“编辑后重算”表；修改不会回写系统草稿。'])
    editable=wb.create_sheet('编辑后重算');editable.append(['项目','编辑后公式计算','导出时数据库值'])
    editable.append(['使用说明','本表跟随工程报价书清单编辑重算；措施费、规费按导出时费率，税金按下列税率。超过15位有效数字需另行精确核算。'])
    last_line=7+len(result['rows'])
    editable.append(['分部分项工程费',f"=SUM('工程报价书'!H8:H{last_line})" if result['rows'] else '=0',numeric(result['total'])])
    safety_rate=numeric(est['safety_rate']) if est['safety_rate'] else None
    other_rate=numeric(est['other_measures_rate']) if est['other_measures_rate'] else None
    single_rate=numeric(est['measures_rate']) if est['measures_rate'] and est['safety'] is None and est['measures_source']!='amount' else None
    editable.append(['安全文明施工费',f'=ROUND((B3-B12)*{safety_rate}/100,2)' if isinstance(safety_rate,(int,float)) and not est['safety_fixed']
                     else numeric(est['safety'] or '0'),numeric(est['safety'] or '0')])
    other_formula=(f'=ROUND((B3-B12)*{other_rate}/100,2)' if isinstance(other_rate,(int,float)) else
                   f'=ROUND((B3-B12)*{single_rate}/100,2)' if isinstance(single_rate,(int,float)) else numeric(est['other_measures']))
    editable.append(['其他措施费',other_formula,numeric(est['other_measures'])])
    editable.append(['其他项目费',numeric(est['other_items']),numeric(est['other_items'])])
    editable.append(['规费',f"=ROUND((B3-B12)*{numeric(est['fees_rate'])}/100,2)",numeric(est['fees'])])
    editable.append(['税率（百分数）',numeric(est['tax_rate'])])
    editable.append(['已含税子目（不计税）',numeric(est['tax_exempt'])])
    editable.append(['税金','=ROUND((B3-B9+B4+B5+B6+B7)*B8/100,2)',numeric(est['tax'])])
    editable.append([label_total,'=SUM(B3:B7)+B10',numeric(est['total'])])
    editable.append(['已含全部取费子目（不计措施费、规费）',numeric(est['all_fees']),numeric(est['all_fees'])])
    trusted_formulas.update((editable.title,cell) for cell in ['B3','B4','B5','B7','B10','B11'] if editable[cell].data_type=='f')
    basis=wb.create_sheet('费用测算依据');basis.append(['项目','内容'])
    if calibration:
        rec=calibration['recommended']
        basis.append(['工程类别',calibration['category_label']])
        basis.append(['工程规模（分部分项）',calibration['scale_label']])
        basis.append(['可用历史样本',f"{calibration['used_count']} 个（{calibration['project_count']} 个项目）"])
        basis.append(['数据可信度',calibration['credibility_label']+'：'+calibration['credibility_reason']])
        basis.append(['推荐措施费率',(f"安全文明施工费 {rec['safety_rate']}% + " if rec and rec['safety_rate'] is not None else '')+(f"其他措施费 {rec['other_measures_rate']}% = {rec['measures_rate']}%" if rec else '缺少可靠历史样本，不推荐')])
        basis.append(['本报价采用',est['measures_note']])
        basis.append(['税金',est['tax_note']])
        basis.append(['报价状态',est['overall_label']])
        for key,record in est['regulation'].items():
            basis.append(['计价规定核对：'+record['label'],f"{record['basis']}（{record['by']} {record['at']}）"+('' if record['fresh'] else '——核对后已变更，失效')])
        for warning in calibration['warnings']:basis.append(['提示',warning])
        basis.append(['计算规则','比例＝费用÷分部分项工程费，取自金额勾稽一致的原始报价汇总表；先同源、再同类同规模、再同类，不跨类别；措施费为0及离群样本不参与；取中位数；少于3个样本不推荐。'])
        basis.append([]);basis.append(['工程','匹配','阶段','分部分项（元）','措施比例%','安全文明比例%','其他措施比例%','计税','是否参与','原始文件','工作表','行','SHA-256'])
        allowed={str(i) for i in fee_calibration.exportable(quote.owner,[r['sample'] for r in calibration['samples']])}
        hidden=0
        for row in fee_calibration.sample_rows(calibration):
            if row['id'] not in allowed:
                hidden+=1;continue
            basis.append([row['project'],row['tier'],row['stage'],numeric(row['part']),numeric(row['measures_pct']),
                numeric(row['safety_pct']) if row['safety_pct'] is not None else '',numeric(row['other_pct']) if row['other_pct'] is not None else '',
                row['tax'],'参与' if row['used'] else '；'.join(row['flags']) or '未选入',row['path'],row['sheet'],row['row'],row['sha256']])
        if hidden:basis.append([f'另有 {hidden} 个样本无原件导出权限，明细未导出（推荐值统计已包含其比例）。'])
    else:
        basis.append(['说明','尚无子目，未进行费用测算。'])
    for sheet in wb:
        sheet.sheet_view.showGridLines=False
        for cells in sheet:
            for c in cells:
                if isinstance(c.value,str) and (sheet.title,c.coordinate) not in trusted_formulas:
                    c.value=ILLEGAL_CHARACTERS_RE.sub(lambda m:f'\\u{ord(m[0]):04x}',c.value);c.data_type='s'
                c.font=Font(name='Arial',size=11);c.alignment=Alignment(vertical='top',wrap_text=True)
        heading=7 if sheet is ws else 1
        for c in sheet[heading]:c.fill=PatternFill('solid',fgColor='245645');c.font=Font(name='Arial',size=11,bold=True,color='FFFFFF')
        for col in range(1,sheet.max_column+1):sheet.column_dimensions[get_column_letter(col)].width=22
        sheet.column_dimensions['C'].width=38;sheet.column_dimensions['D'].width=65
        sheet.freeze_panes='F8' if sheet is ws else 'C2'
        sheet.auto_filter.ref=f'A{heading}:{get_column_letter(sheet.max_column)}{7+len(result["rows"]) if sheet is ws else sheet.max_row}'
        sheet.print_title_rows=f'1:{heading}';sheet.sheet_properties.pageSetUpPr.fitToPage=True
        sheet.page_setup.orientation='landscape';sheet.page_setup.fitToWidth=1;sheet.page_setup.fitToHeight=0
    for row in ws.iter_rows(min_row=8,max_row=7+len(result['rows']),min_col=6,max_col=8):
        for c in row:c.number_format='#,##0.00########'
    buffer=io.BytesIO();wb.save(buffer);return buffer.getvalue()
