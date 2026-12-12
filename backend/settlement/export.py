"""Professional editable settlement output; approval is read from original audit chain."""
import io
from decimal import Decimal
from .services import state,validate_settlement,chain_head,SETTLEMENT_SCHEMA

LABELS={'calculated':'已计算待审批','reviewed':'已复核待审批','approved':'已批准并冻结','returned':'已退回','withdrawn':'已撤回','superseded':'已由更正版本替代'}

def export_settlement(draft):
    from backend.workbench.templatetags.business_labels import business_state as zh
    from scripts.ingest_native_reorganized_excel import load_workbook
    from openpyxl import Workbook
    from openpyxl.styles import Font,PatternFill,Alignment
    from openpyxl.utils import get_column_letter
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    validate_settlement(draft);chain_head('settlement',draft.pk)
    current=state('settlement',draft.pk);work=draft.work_order;contract=work.agreement;data=draft.snapshot
    wb=Workbook();ws=wb.active;ws.title='工单结算书'
    watermark='模拟业务流程验收，不构成真实合同批准结算' if data['simulated_business'] else '正式批准结算记录' if current=='approved' else '未批准结算草稿，不得作为已批准结算'
    ws.append(['工程结算书']);ws.append(['性质',watermark]);repair=work.source_snapshot.get('repair') or {}
    ws.append(['项目',work.source_snapshot['project_name'],'供应商',contract.supplier_contract.supplier.name]+(['维修描述',repair.get('description','')] if repair else []))
    ws.append(['协议编号',contract.business_number,'协议版本',contract.version,'工单编号',work.key,'工单版本',work.revision])
    ws.append(['结算版本',draft.revision,'状态',LABELS.get(current,current),'实际工作日期',work.work_date.isoformat()]+(['维修位置',(repair.get('building','')+' '+repair.get('location','')).strip(),'提报人',repair.get('reporter','')] if repair else []))
    ws.append(['序号','工程类别','项目名称','规格','单位','实际工程量','计价单价（协议单价/人工补充报价）','约定调整系数','调整后单价','合价','补充理由及依据'])
    def number(raw):
        value=Decimal(str(raw));return float(value) if len(value.as_tuple().digits)<=15 else str(raw)
    for row in data['rows']:
        ws.append([row['position'],zh(row['category'])+('（协议外补充）' if row.get('supplementary') else ''),('【协议外补充】' if row.get('supplementary') else '')+row['name'],row['specification'],row['unit'],number(row['quantity']),number(row['unit_price']),'不适用' if row.get('supplementary') else number(row['rate_factor']),number(row['adjusted_unit_price']),number(row['amount']),row.get('reason','') if row.get('supplementary') else ''])
    for label,value in [('清单合计',data['net']),('每工单约定固定调整',data['fixed_adjustment']),('另计税费',data['tax']),('结算总额',data['total'])]:ws.append([label,None,None,None,None,None,None,None,None,number(value)])
    ws.append(['税费及舍入',zh(data['tax_mode']),data['tax_rate']+'%',zh(data['rounding'])]);ws.append(['快照SHA256',data['snapshot_sha256']]);ws.append(['使用说明','导出金额为数据库冻结核算快照；修改Excel不会改变已保存结算或审批状态。'])
    source=wb.create_sheet('来源与工程量依据');source.append(['序号','正式价格版本','批准发布编号','批准快照SHA256','工程量依据','依据文件SHA256','上传原件SHA256','原工作表','原行'])
    for row in data['rows']:
        uploaded=row.get('upload_evidence',{})
        source.append([row['position'],row.get('price_revision_id') or '协议外补充（无协议价格）',row.get('publication_id',''),row.get('published_price_sha256',''),row['measurement_evidence_id'],row['measurement_evidence_sha256'],uploaded.get('sha256',''),uploaded.get('sheet',''),uploaded.get('row','')])
    history=wb.create_sheet('审核及版本记录');history.append(['阶段','操作','人员','时间','业务依据','材料SHA256'])
    from .services import actions
    for kind,identity in [('rule',draft.rule_id),('work_order',work.pk),('settlement',draft.pk)]:
        for event in actions(kind,identity):history.append([zh(kind),zh(event.action),event.actor.username,event.created_at.isoformat(),event.reason,event.payload_sha256])
    totals=wb.create_sheet('工程类别汇总');totals.append(['工程类别','金额'])
    for category,amount in data['category_totals'].items():totals.append([zh(category),number(amount)])
    totals.append(['供应商',contract.supplier_contract.supplier.name]);totals.append(['结算总额',number(data['total'])])
    for sheet in wb:
        sheet.sheet_view.showGridLines=False
        for cells in sheet:
            for cell in cells:
                if isinstance(cell.value,str):cell.value=ILLEGAL_CHARACTERS_RE.sub('',cell.value);cell.data_type='s'
                cell.font=Font(name='Microsoft YaHei',size=10);cell.alignment=Alignment(vertical='top',wrap_text=True)
        header=6 if sheet is ws else 1
        for cell in sheet[header]:cell.fill=PatternFill('solid',fgColor='245645');cell.font=Font(name='Microsoft YaHei',size=10,bold=True,color='FFFFFF')
        for n in range(1,sheet.max_column+1):sheet.column_dimensions[get_column_letter(n)].width=22
        sheet.column_dimensions['C'].width=35;sheet.column_dimensions['D'].width=48
        sheet.freeze_panes='F7' if sheet is ws else 'B2';sheet.print_title_rows=f'1:{header}'
        sheet.sheet_properties.pageSetUpPr.fitToPage=True;sheet.page_setup.orientation='landscape';sheet.page_setup.fitToWidth=1;sheet.page_setup.fitToHeight=0
    ws.merge_cells('A1:J1');ws['A1'].font=Font(name='Microsoft YaHei',size=20,bold=True,color='245645');ws.row_dimensions[1].height=35
    for cells in ws.iter_rows(min_row=7,max_row=6+len(data['rows']),min_col=6,max_col=10):
        for cell in cells:cell.number_format='#,##0.00########'
    buffer=io.BytesIO();wb.save(buffer);return buffer.getvalue()
