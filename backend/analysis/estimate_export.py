"""Excel version of the engineering cost report: the same sections as the page, with prices and
amounts as numbers and every calculation written beside its result."""
import math
from decimal import Decimal, InvalidOperation
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

HEAD_FONT = Font(bold=True, color='FFFFFF')
HEAD_FILL = PatternFill('solid', fgColor='17365D')
TITLE_FONT = Font(bold=True, size=13)
TOP = Alignment(vertical='top', wrap_text=True)
MONEY = '#,##0.00'
TAX_LABELS = {'included': '含税', 'excluded': '不含税'}


def amount(value):
    try:
        return float(Decimal(str(value)))
    except (InvalidOperation, ValueError):
        return value


class Sheet:
    """Rows written top to bottom; decimal strings passed in `numbers` stay real numbers."""

    def __init__(self, sheet, widths):
        self.sheet, self.widths, self.row = sheet, widths, 0
        for index, width in enumerate(widths, 1):
            sheet.column_dimensions[get_column_letter(index)].width = width

    def put(self, values, head=False, numbers=()):
        self.row += 1
        for column, value in enumerate(values, 1):
            cell = self.sheet.cell(row=self.row, column=column)
            if column in numbers and value not in ('', None):
                cell.value = amount(value)
                cell.number_format = MONEY
            elif isinstance(value, int):
                cell.value = value
            else:
                cell.value = '' if value is None else str(value)
                cell.data_type = 's'
            cell.alignment = TOP
            if head:
                cell.font, cell.fill = HEAD_FONT, HEAD_FILL
        return self.row

    def title(self, text):
        self.put([])
        self.put([text])
        self.sheet.cell(row=self.row, column=1).font = TITLE_FONT

    def wide(self, label, text):
        """Label in column A, text across the other columns, height sized to the text."""
        self.put([label, text])
        self.sheet.merge_cells(start_row=self.row, start_column=2, end_row=self.row, end_column=len(self.widths))
        self.sheet.row_dimensions[self.row].height = max(18, 15 * math.ceil(len(str(text or '')) / (sum(self.widths[1:]) * 1.1)) + 3)


def main_sheet(sheet, report):
    from .local_intent import describe
    e = report.payload['estimate']
    out = Sheet(sheet, [30, 12, 12, 14, 14, 14, 14, 44])
    out.put(['工程造价参考报告'])
    sheet.cell(row=1, column=1).font = TITLE_FONT
    out.wide('工程需求', report.requirement)
    out.wide('成果状态', '造价参考，不是业务批准价或合理价')
    out.wide('生成时间', report.created_at.strftime('%Y-%m-%d %H:%M'))
    for key, value in describe(report.requirement).items():
        out.wide(key, value)
    out.wide('审阅范围', f'{e["corpus_count"]} 条历史价格中审阅 {e["reviewed_count"]} 条，已回读原表；{e["method"]["model"]}')
    out.wide('分析方式', '；'.join(f'{call["stage"]} {call["seconds"]}秒' for call in e.get('model_run', {}).get('calls', [])) or '本地分析，未调用大模型')
    if e.get('model_run', {}).get('calls'):
        out.wide('分工说明', '大模型完成需求拆解、可比性判断、工艺差异分析；分组、统计和金额结论由程序生成。')
    narrative = e.get('narrative') or {}
    out.title('一、综合结论')
    if narrative.get('conclusion'):
        out.wide('专业结论', narrative['conclusion'])
    for text in e['conclusions']:
        out.wide('', text)
    for label, key in (('工程概况', 'overview'), ('需求拆解', 'breakdown'), ('价格比较', 'comparison'), ('工艺差异', 'craft'), ('费用测算', 'cost')):
        if narrative.get(key):
            out.wide(label, narrative[key])
    if e.get('adoption'):
        out.title('可采用的参考价格')
        out.put(['分项', '等级', '价格依据', '最低', '中位数', '最高', '样本/来源', '适用条件及测算'], head=True)
        for entry in e['adoption']:
            for row in entry['rows']:
                out.put([entry['title'], row['level'], row['name'], row['low'], row['median'], row['high'], f'{row["samples"]}/{row["sources"]}', '；'.join(filter(None, [row['condition'], row['amount']]))], numbers=(4, 5, 6))
            if not entry['rows']:
                out.put([entry['title'], '无', '', '', '', '', '', entry['gap']])
            if entry.get('note'):
                out.put(['', '', '', '', '', '', '', entry['note']])
    out.title('二、工程内容拆解')
    out.put(['分项', '类别', '工程量', '单位', '定价状态', '工程量依据', '', '说明'], head=True)
    for item in e['work_items']:
        out.put([item['title'], item['category'], item['quantity'] or '—', item['unit'], item['status_label'], item['quantity_basis'], '', item['note']])
    out.title('三、历史案例比较')
    out.put(['分项', '同范围原始记录', '去重后价格', '可用于测算', '独立来源', '满足条件的档位', '仅参考价格', '不可比的主要原因'], head=True)
    for item in e['work_items']:
        if item['required']:
            reasons = '；'.join(f'{reason}（{count}条）' for reason, count in item['reference_reasons'].items())
            out.put([item['title'], item['comparable_records'], item['comparable_samples'], item['usable_samples'], item['comparable_sources'], item['reliable_cohorts'], item['reference_distinct'], reasons])
    out.title('四、价格分析')
    out.put(['分项 / 档位', '有效样本', '独立来源', '最低', '中位数', '最高', '倍数', '差异条件'], head=True)
    for item in e['work_items']:
        for cohort in item['cohorts']:
            if cohort['reliable']:
                held = [f'{h["source"]} 内 {" / ".join(h["prices"])}' for h in cohort['within_source']]
                out.put([cohort['name'], cohort['samples'], cohort['sources'], cohort['low'], cohort['median'], cohort['high'], cohort['spread'],
                         '；'.join(cohort['differences'] + held) or '最低与最高价的品牌、型号、阶段相同，差异原因原表未载明'], numbers=(4, 5, 6, 7))
    out.title('五、费用测算')
    if e['cost']['lines']:
        out.put(['可测算分项', '工程量', '单位', '单价中位', '金额最低', '金额中位', '金额最高', '计算式'], head=True)
        for line in e['cost']['lines']:
            out.put([line['title'], line['quantity'], line['unit'], line['unit_median'], line['amount_low'], line['amount_median'], line['amount_high'],
                     f'{line["formula_low"]}；{line["formula_median"]}；{line["formula_high"]}'], numbers=(4, 5, 6, 7))
    if e['cost']['scenarios']:
        out.put(['规格档位（每行一种假设）', '供货单价最低', '供货单价中位', '供货单价最高', '合计最低', '合计中位', '合计最高', '计算式（供货，中位）'], head=True)
        for line in e['cost']['scenarios']:
            out.put([line['name'], line['unit_low'], line['unit_median'], line['unit_high'], line['subtotal_low'], line['subtotal_median'], line['subtotal_high'], line['formula_median']], numbers=(2, 3, 4, 5, 6, 7))
    for text in e.get('cost_basis', []):
        out.wide('测算依据', text)
    if e['cost']['total']:
        out.wide('测算合计', f'{e["cost"]["total"]["low"]} 至 {e["cost"]["total"]["high"]} 元，中位 {e["cost"]["total"]["median"]} 元')
    else:
        out.wide('未形成完整总价', '以上金额是已定价分项的小计，不是工程总价。')
        for gap in e['cost']['gaps']:
            out.wide('未计入', f'{gap["title"]}：{gap["reason"]}')
        for title in e['cost']['open_items']:
            out.wide('待规格确认', title)
    for row in e['sensitivity']:
        out.wide('参考情景（不计入）', f'{row["title"]}：{row["formula"]} = {row["amount"]} 元；来源 {row["source"]}（{row["stage"]}，{row["project"]}）；{row["reason"]}')
    if e['bundled']:
        out.wide('单价校核（不计入）', f'包工包料或未注明范围的整灯价格 {e["bundled"]["count"]} 个，{e["bundled"]["low"]} 至 {e["bundled"]["high"]} 元')
    for item in e['work_items']:
        if not item['required']:
            out.wide('其他工序（不计入）', f'{item["title"]}：{item["note"]}；历史相关记录 {item["reference_records"]} 条')
    out.title('六、风险提示')
    for text in (narrative.get('risks') or []) + e['risks']:
        out.wide('', text)
    out.title('七、需要确认的条件')
    for text in e['questions']:
        out.wide('', text)
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = 'landscape'
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0


def sample_sheet(sheet, e):
    out = Sheet(sheet, [20, 26, 10, 8, 34, 34, 24, 8, 14, 14, 14, 14, 14, 14, 14, 54, 16, 8, 24])
    names = ['品牌', '规格', '单位', '供料范围', '施工工艺', '价格阶段', '含税口径']
    out.put(['分项', '档位', '单价（元）', '单位', '清单项目', '规格特征', '来源', '相同记录', *names, '原文件', '工作表', '行号', 'SHA256'], head=True)
    for item in e['work_items']:
        for cohort in item['cohorts']:
            for sample in cohort['rows']:
                checks = {check['name']: check['value'] for check in sample['checks']}
                out.put([item['title'], cohort['name'], sample['rate2'], sample['unit_value'], sample['item'], sample['spec'], sample['independent'], sample['duplicates'],
                         *[checks.get(name, '') for name in names], sample['path'], sample['sheet'], sample['row'], sample['sha']], numbers=(3,))
    sheet.auto_filter.ref = f'A1:{get_column_letter(len(out.widths))}{out.row}'
    sheet.freeze_panes = 'A2'


def reference_sheet(sheet, e):
    out = Sheet(sheet, [20, 10, 8, 36, 12, 28, 46, 54, 16, 8])
    out.put(['分项', '单价（元）', '单位', '清单项目', '阶段', '来源', '不可比原因', '原文件', '工作表', '行号'], head=True)
    for item in e['work_items']:
        for row in item['references'] + item.get('excluded', []):
            out.put([item['title'], row['rate2'], row['unit_value'], row['item'], row['stage_label'], row['project_folder'], row['reason'], row['path'], row['sheet'], row['row']], numbers=(2,))
    sheet.auto_filter.ref = f'A1:{get_column_letter(len(out.widths))}{out.row}'
    sheet.freeze_panes = 'A2'


def source_sheet(sheet, e):
    out = Sheet(sheet, [30, 80, 40, 10, 66])
    out.put(['项目', '原文件', '工作表', '引用记录', 'SHA256'], head=True)
    for source in e['sources']:
        out.put([source['project'], source['path'], '、'.join(source['sheets']), source['records'], source['sha']])


def add_sheets(book, report):
    """The report sheets, placed ahead of the appendix that already sits in the workbook."""
    e = report.payload['estimate']
    main_sheet(book.create_sheet('工程造价参考报告', 0), report)
    sample_sheet(book.create_sheet('可比样本', 1), e)
    reference_sheet(book.create_sheet('仅参考案例', 2), e)
    source_sheet(book.create_sheet('原始资料依据', 3), e)
    book.active = 0
