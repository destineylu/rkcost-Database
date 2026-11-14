"""Editable engineering quotation workbook; monetary control is the existing Decimal service."""
import io
from decimal import Decimal
from .services import summary,pricing_summary,fail


def export_quote(quote):
    from scripts.ingest_native_reorganized_excel import load_workbook
    from openpyxl import Workbook
    from openpyxl.styles import Font,PatternFill,Alignment
    from openpyxl.utils import get_column_letter
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from backend.workbench.templatetags.ui_labels import stage_label,kind_label
    result=summary(quote);pricing=pricing_summary(quote,result)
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
    est=pricing['estimate'];label_total='报价总价' if pricing['ready'] else '含费用报价总价（估算）'
    ws.append(['措施费',est['measures_note'],None,None,None,None,None,numeric(est['measures'])])
    ws.append(['规费',est['fees_note'],None,None,None,None,None,numeric(est['fees'])])
    ws.append(['税费口径',{'unset':'未设置（按默认税率估算）','included':'已含税，不另计','add':'另计税费'}[pricing['tax_basis']],pricing['tax_rate'] or est['tax_rate']])
    ws.append(['增值税',est['tax_note'],None,None,None,None,None,numeric(est['tax'])])
    ws.append([label_total,'' if pricing['ready'] else '未明确的费用按系统默认费率估算，仅供参考'+('；'+incomplete if incomplete else ''),None,None,None,None,None,numeric(est['total'])])
    ws.append(['精度说明','超过Excel15位有效数字的数值按原始文本保留，以数据库金额核算为准。'])
    ws.append(['编辑说明','本页汇总保留导出时数据库核算结果。修改清单后请查看“编辑后重算”表；修改不会回写系统草稿。'])
    editable=wb.create_sheet('编辑后重算');editable.append(['项目','编辑后公式计算','导出时数据库值'])
    editable.append(['使用说明','本表跟随工程报价书清单编辑重算；措施费、规费按导出时费率，增值税按下列税率。超过15位有效数字需另行精确核算。'])
    last_line=7+len(result['rows'])
    editable.append(['清单合计',f"=SUM('工程报价书'!H8:H{last_line})" if result['rows'] else '=0',numeric(result['total'])])
    m_rate=numeric(est['measures_rate']) if est['measures_rate'] else None
    editable.append(['措施费',f'=ROUND(B3*{m_rate}/100,2)' if isinstance(m_rate,(int,float)) else numeric(est['measures']),numeric(est['measures'])])
    editable.append(['规费',f"=ROUND(B3*{numeric(est['fees_rate'])}/100,2)",numeric(est['fees'])])
    editable.append(['增值税率（百分数）',numeric(est['tax_rate'])])
    editable.append(['已含税子目（不计税）',numeric(est['tax_exempt'])])
    editable.append(['增值税','=ROUND((B3-B7+B4+B5)*B6/100,2)',numeric(est['tax'])])
    editable.append([label_total,'=SUM(B3:B5)+B8',numeric(est['total'])])
    trusted_formulas.update((editable.title,cell) for cell in ['B3','B4','B5','B8','B9'] if editable[cell].data_type=='f')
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
