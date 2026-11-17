"""Create isolated layout/formula fixtures under /acceptance only."""
import json
from pathlib import Path
import zipfile
import xml.etree.ElementTree as ET
import openpyxl
from openpyxl.styles import Alignment, Border, Side, PatternFill, Font

root=Path('/acceptance/samples')
book=openpyxl.Workbook();sheet=book.active;sheet.title='报价汇总'
sheet.merge_cells('A1:F2');sheet['A1']='工程报价汇总表（隔离测试）';sheet['A1'].font=Font(size=20,bold=True)
sheet['A1'].alignment=Alignment(horizontal='center',vertical='center')
sheet.row_dimensions[1].height=28;sheet.row_dimensions[2].height=20
for row in [['序号','项目','规格','单位','数量','金额'],[1,'走道装修','合并单元格','项',2,1250],[2,'中庭工程','彩色边框','项',1,999]]:
    sheet.append(row)
for row in sheet:
    for cell in row:
        cell.border=Border(*(Side(style='thin',color='334455') for _ in range(4)))
        cell.alignment=Alignment(horizontal='center',vertical='center',wrap_text=True)
for c in 'ABCDEF':sheet.column_dimensions[c].width=18
for cell in sheet[3]:cell.fill=PatternFill('solid',fgColor='CCEADD')
sheet.print_area='A1:F8';sheet.sheet_properties.pageSetUpPr.fitToPage=True
sheet.page_setup.fitToWidth=1;sheet.page_setup.fitToHeight=1
wide=book.create_sheet('横向宽表无打印区域')
for r in range(1,25):
    for c in range(1,31):
        cell=wide.cell(r,c,'测试'+str(c) if r==1 else r*c)
        cell.border=Border(*(Side(style='thin') for _ in range(4)))
wide['Z10000'].fill=PatternFill('solid',fgColor='FFFFFF')
formula=book.create_sheet('缓存公式')
formula['A1']='缓存应为999而不是重算3';formula['A2']='=1+2';formula.column_dimensions['A'].width=42
formula.merge_cells('A4:D5');formula['A4']='保留合并区域'
formula.print_area='A1:D6'
p=root/'synthetic-layout.xlsx';book.save(p)
with zipfile.ZipFile(p) as src:
    entries=[(i.filename,src.read(i)) for i in src.infolist()]
ns='{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
with zipfile.ZipFile(p,'w',zipfile.ZIP_DEFLATED) as dst:
    for name,data in entries:
        if name=='xl/worksheets/sheet3.xml':
            node=ET.fromstring(data)
            for cell in node.iter(ns+'c'):
                if cell.find(ns+'f') is not None:cell.find(ns+'v').text='999'
            data=ET.tostring(node)
        dst.writestr(name,data)
# Same workbook with missing formula cache must fail rather than calculate.
book.save(root/'synthetic-missing-cache.xlsx')
(root/'synthetic-corrupt.docx').write_bytes(b'not a zip document')
with zipfile.ZipFile(root/'synthetic-external.docx','w') as z:
    z.writestr('word/_rels/document.xml.rels','<Relationships><Relationship TargetMode="External" Target="http://127.0.0.1:80/private"/></Relationships>')

document='''<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>
<w:p><w:r><w:rPr><w:b/><w:sz w:val="36"/></w:rPr><w:t>工程合同排版验收（合成）</w:t></w:r></w:p>
<w:p><w:r><w:t>此文件用于隔离测试，检查段落、页面尺寸和嵌套表格。</w:t></w:r></w:p>
<w:tbl><w:tblPr><w:tblBorders><w:top w:val="single" w:sz="8"/><w:bottom w:val="single" w:sz="8"/><w:left w:val="single" w:sz="8"/><w:right w:val="single" w:sz="8"/><w:insideH w:val="single" w:sz="8"/><w:insideV w:val="single" w:sz="8"/></w:tblBorders></w:tblPr><w:tblGrid><w:gridCol w:w="4500"/><w:gridCol w:w="4500"/></w:tblGrid>
<w:tr><w:tc><w:p><w:r><w:t>合同项目</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>金额（合成）</w:t></w:r></w:p></w:tc></w:tr>
<w:tr><w:tc><w:p><w:r><w:t>内部嵌套表格</w:t></w:r></w:p><w:tbl><w:tblGrid><w:gridCol w:w="2000"/></w:tblGrid><w:tr><w:tc><w:p><w:r><w:t>嵌套内容保留</w:t></w:r></w:p></w:tc></w:tr></w:tbl><w:p/></w:tc><w:tc><w:p><w:r><w:t>999.00</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
<w:p/><w:sectPr><w:headerReference w:type="default" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" r:id="rH"/><w:footerReference w:type="default" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" r:id="rF"/><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="720" w:footer="720"/></w:sectPr></w:body></w:document>'''
with zipfile.ZipFile(root/'synthetic-nested.docx','w',zipfile.ZIP_DEFLATED) as z:
    z.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/word/header1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/><Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/></Types>')
    z.writestr('_rels/.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
    z.writestr('word/document.xml',document)
    z.writestr('word/_rels/document.xml.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rH" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="header1.xml"/><Relationship Id="rF" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/></Relationships>')
    for name,label in [('header','合同页眉 · 隔离测试'),('footer','合同页脚 · 仅供验收')]:
        tag='hdr' if name=='header' else 'ftr'
        z.writestr('word/'+name+'1.xml','<w:'+tag+' xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:p><w:r><w:t>'+label+'</w:t></w:r></w:p></w:'+tag+'>')
with zipfile.ZipFile(root/'synthetic-nested.docx') as src,zipfile.ZipFile(root/'synthetic-overpages.docx','w',zipfile.ZIP_DEFLATED) as dst:
    for item in src.infolist():
        data=src.read(item)
        if item.filename=='word/document.xml':
            pages=''.join('<w:p><w:r><w:t>隔离页数上限测试 '+str(i)+'</w:t>' + ('<w:br w:type="page"/>' if i<200 else '') + '</w:r></w:p>' for i in range(201))
            data=('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'+pages+'</w:body></w:document>').encode()
        dst.writestr(item.filename,data)
with (root/'synthetic-oversized.doc').open('wb') as stream:stream.truncate(41*1024*1024)
print('Synthetic layout, formula, nested Word and failure fixtures prepared; no live changes')
