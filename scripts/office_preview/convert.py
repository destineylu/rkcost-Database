"""Disposable UNO conversion. Never save the source; never evaluate Excel formulas."""
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
import zipfile
import xml.etree.ElementTree as ET

VERSION = Path('/office/build-version').read_text().strip() if Path('/office/build-version').is_file() else 'office-preview-v1'
MAX_BYTES = 40 * 1024 * 1024
MAX_PAGES = 200
MAX_CELLS = 200000
NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'

class UnsafeOffice(Exception):
    pass

def bounded_zip(path):
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        if len(infos) > 5000 or sum(i.file_size for i in infos) > 200 * 1024 * 1024:
            raise UnsafeOffice('Office 压缩内容超过安全上限')
        if any(i.flag_bits & 1 or i.file_size > 40 * 1024 * 1024 for i in infos):
            raise UnsafeOffice('文档加密或内部文件超过安全上限')
        for item in infos:
            if item.filename.endswith('.rels'):
                for relation in ET.fromstring(z.read(item)):
                    if relation.get('TargetMode','').lower() == 'external' and not relation.get('Type','').endswith('/hyperlink'):
                        raise UnsafeOffice('文件包含外部链接或资源引用；隔离预览不加载外部内容，请提供嵌入资源的副本')
            if item.filename == 'word/document.xml':
                text = z.read(item).decode('utf-8',errors='replace').upper()
                if any(word in text for word in ('INCLUDETEXT','INCLUDEPICTURE','DDEAUTO')):
                    raise UnsafeOffice('Word 含外部字段引用，隔离预览拒绝加载')

def freeze_xlsx(source, target):
    """Replace formula XML with its original cached scalar, retaining all layout XML."""
    bounded_zip(source)
    count = 0
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            data = src.read(item)
            if item.filename.startswith('xl/worksheets/') and item.filename.endswith('.xml'):
                root = ET.fromstring(data)
                for cell in root.iter(NS + 'c'):
                    formula = cell.find(NS + 'f')
                    if formula is None:
                        continue
                    value = cell.find(NS + 'v')
                    kind = cell.get('t', 'n')
                    if value is None or (value.text is None and kind != 'str') or kind == 'e':
                        raise UnsafeOffice('工作簿含缺失或错误的公式缓存值；为避免重算报价，停止预览，请用原软件核实并保存缓存')
                    cell.remove(formula)
                    count += 1
                data = ET.tostring(root, encoding='utf-8', xml_declaration=True)
            dst.writestr(item.filename, data)
    return count

def xlsx_manifest(path):
    import openpyxl
    book = openpyxl.load_workbook(path, read_only=False, data_only=True, keep_links=False)
    sheets = []
    total = 0
    try:
        if len(book.worksheets) > 64:
            raise UnsafeOffice('工作表数量超过64张的安全上限')
        for sheet in book.worksheets:
            # XML dimensions may describe a million formatted blank rows. Iterate real cells.
            cells = [(c.row - 1, c.column - 1, c.value) for c in sheet._cells.values()
                     if c.value is not None]
            total += len(sheet._cells)
            if total > MAX_CELLS:
                raise UnsafeOffice('工作簿单元格数量超过安全上限')
            points = [(r, c) for r, c, _ in cells]
            for merged in sheet.merged_cells.ranges:
                points.extend([(merged.min_row - 1, merged.min_col - 1),
                               (merged.max_row - 1, merged.max_col - 1)])
            endr = max((r for r, c in points), default=0)
            endc = max((c for r, c in points), default=0)
            if endr >= 30000 or endc >= 256:
                raise UnsafeOffice('工作表内容超过30000行或256列，停止自动分页')
            sheets.append({'name': sheet.title, 'visible': sheet.sheet_state == 'visible',
                'end_row': endr, 'end_col': endc, 'cells': cells})
    finally:
        book.close()
    return sheets

def xls_manifest(path):
    import xlrd
    book = xlrd.open_workbook(path, on_demand=True)
    sheets = []
    try:
        if book.nsheets > 64:
            raise UnsafeOffice('工作表数量超过64张的安全上限')
        total = 0
        for sheet in book.sheets():
            if sheet.nrows > 30000 or sheet.ncols > 256:
                raise UnsafeOffice('工作表内容超过30000行或256列')
            cells = []
            for r in range(sheet.nrows):
                for c in range(sheet.row_len(r)):
                    cell = sheet.cell(r, c)
                    if cell.ctype == xlrd.XL_CELL_ERROR:
                        raise UnsafeOffice('工作簿含公式错误缓存，停止预览')
                    if cell.ctype not in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                        cells.append((r, c, cell.value))
            total += len(cells)
            if total > MAX_CELLS:
                raise UnsafeOffice('工作簿单元格数量超过安全上限')
            sheets.append({'name': sheet.name, 'visible': sheet.visibility == 0,
                'end_row': max((r for r,c,v in cells), default=0),
                'end_col': max((c for r,c,v in cells), default=0), 'cells': cells})
    finally:
        book.release_resources()
    return sheets

def prop(name, value):
    from com.sun.star.beans import PropertyValue
    p = PropertyValue(); p.Name = name; p.Value = value
    return p

def uno_desktop(profile):
    import uno
    pipe = 'office' + str(os.getpid())
    subprocess.Popen(['libreoffice', '-env:UserInstallation=' + profile.as_uri(), '--headless',
        '--nologo', '--nodefault', '--norestore', '--nofirststartwizard',
        '--accept=pipe,name=' + pipe + ';urp;StarOffice.ComponentContext'],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    local = uno.getComponentContext()
    resolver = local.ServiceManager.createInstanceWithContext('com.sun.star.bridge.UnoUrlResolver', local)
    for _ in range(120):
        try:
            ctx = resolver.resolve('uno:pipe,name=' + pipe + ';urp;StarOffice.ComponentContext')
            return ctx.ServiceManager.createInstanceWithContext('com.sun.star.frame.Desktop', ctx)
        except Exception:
            time.sleep(.1)
    raise UnsafeOffice('Office 转换进程启动失败')

def export_pdf(doc, target, calc=False):
    doc.storeToURL(target.as_uri(), (prop('FilterName', 'calc_pdf_Export' if calc else 'writer_pdf_Export'),
        prop('Overwrite', True), prop('FilterData', (prop('ExportBookmarks', False),
        prop('ExportNotes', False), prop('ExportFormFields', False), prop('SinglePageSheets', False),
        prop('ReduceImageResolution', True), prop('MaxImageResolution', 150)))))

def fallback_print_area(doc,sheet,info):
    area=sheet.getCellRangeByPosition(0,0,info['end_col'],info['end_row']).getRangeAddress()
    sheet.setPrintAreas((area,))
    style=doc.getStyleFamilies().getByName('PageStyles').getByName(sheet.PageStyle)
    width=sum(sheet.getColumns().getByIndex(c).Width for c in range(info['end_col']+1))
    available=max(1,style.Width-style.LeftMargin-style.RightMargin)
    description='实际内容范围'
    if width>available*1.25:
        w,h=style.Width,style.Height
        style.IsLandscape=True;style.Width=max(w,h);style.Height=min(w,h)
        available=max(1,style.Width-style.LeftMargin-style.RightMargin)
        description+='、横向页面'
        if width>available*1.8:
            style.Width=42000;style.Height=29700
            available=max(1,style.Width-style.LeftMargin-style.RightMargin)
            description+='（A3）'
    # Never reduce a very wide table to illegible tiny text just to claim one page.
    across=max(1,math.ceil(width/(available*1.5)))
    style.ScaleToPagesX=across;style.ScaleToPagesY=0
    return info['name']+'：未设置打印区域，预览副本按'+description+'分页，横向'+str(across)+'页；原件未修改'

def convert(source, output, scratch):
    from pypdf import PdfReader, PdfWriter
    ext = source.suffix.lower()
    if source.stat().st_size > MAX_BYTES:
        raise UnsafeOffice('文件超过40MB预览上限')
    if ext in ('.xlsx', '.docx'):
        with source.open('rb') as stream:
            if stream.read(8)==b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1':
                raise UnsafeOffice('Office 文件已加密，无法在线预览；请由有权限的人在原软件生成解密副本')
        bounded_zip(source)
    else:
        raw = source.read_bytes()
        for encoding in ('ascii','utf-16-le'):
            for marker in ('INCLUDETEXT','INCLUDEPICTURE','DDEAUTO','file://'):
                if marker.encode(encoding).lower() in raw.lower():
                    raise UnsafeOffice('旧版 Office 含外部资源或链接，隔离预览拒绝加载；请提供无外部引用的副本')
    warnings = []
    formulas = 0
    manifest = None
    loaded = source
    if ext == '.xlsx':
        loaded = scratch / 'frozen.xlsx'
        formulas = freeze_xlsx(source, loaded)
        manifest = xlsx_manifest(loaded)
    elif ext == '.xls':
        manifest = xls_manifest(source)
    elif ext not in ('.doc', '.docx'):
        raise UnsafeOffice('不支持的 Office 文件格式')
    desktop = uno_desktop(scratch / 'profile')
    # Reject all interaction requests, including passwords and external content prompts.
    import unohelper
    from com.sun.star.task import XInteractionHandler
    class Reject(unohelper.Base, XInteractionHandler):
        def handle(self, request):
            for option in request.getContinuations():
                if option.queryInterface(__import__('uno').getTypeByName('com.sun.star.task.XInteractionAbort')):
                    option.select(); return
    doc = desktop.loadComponentFromURL(loaded.as_uri(), '_blank', 0, (
        prop('Hidden', True), prop('ReadOnly', True), prop('Silent', True),
        prop('MacroExecutionMode', 0), prop('UpdateDocMode', 0),
        prop('InteractionHandler', Reject())))
    if doc is None:
        raise UnsafeOffice('文档加密、损坏或无法安全打开；未返回原件')
    writer = PdfWriter()
    mapping = []
    try:
        if manifest is not None:
            doc.enableAutomaticCalculation(False)
            sheets = doc.getSheets()
            # Freeze XLS formula cells to BIFF cached values BEFORE export. Never call calculate().
            for info in manifest:
                sheet = sheets.getByName(info['name'])
                cached = {(r,c): value for r,c,value in info['cells']}
                ranges = sheet.queryContentCells(16).getRangeAddresses()
                for area in ranges:
                    for r in range(area.StartRow, area.EndRow + 1):
                        for c in range(area.StartColumn, area.EndColumn + 1):
                            cell = sheet.getCellByPosition(c,r)
                            if cell.getType().value != 'FORMULA':
                                continue
                            if (r,c) not in cached:
                                raise UnsafeOffice('公式缓存缺失，停止预览以避免重算报价')
                            value = cached[(r,c)]
                            if isinstance(value, (float,int)):
                                cell.setValue(float(value))
                            else:
                                cell.setString(str(value))
                            formulas += 1
                # Verify numeric cached inputs survived import/freeze, without exposing values.
                for r,c,value in info['cells']:
                    if isinstance(value, (int,float)) and not isinstance(value,bool):
                        actual = sheet.getCellByPosition(c,r).getValue()
                        if not math.isfinite(actual) or not math.isclose(actual,float(value), rel_tol=1e-12, abs_tol=1e-9):
                            raise UnsafeOffice('转换值与原缓存不一致；停止预览，未静默采用重算金额')
            visible = [i for i in manifest if i['visible']]
            if not visible:
                raise UnsafeOffice('工作簿没有可见工作表')
            # Calc may export hidden sheets with explicit print ranges. Materialize the
            # already-frozen temporary document, then export a single-sheet copy.
            frozen = scratch/'cached.ods'
            doc.storeToURL(frozen.as_uri(),(prop('FilterName','calc8'),prop('Overwrite',True)))
            for index, info in enumerate(visible):
                part = scratch / ('sheet-' + str(index) + '.pdf')
                isolated = desktop.loadComponentFromURL(frozen.as_uri(),'_blank',0,(
                    prop('Hidden',True),prop('ReadOnly',True),prop('MacroExecutionMode',0),
                    prop('UpdateDocMode',0),prop('InteractionHandler',Reject())))
                if isolated is None:raise UnsafeOffice('工作表隔离副本打开失败')
                try:
                    isolated.enableAutomaticCalculation(False)
                    isolated_sheets=isolated.getSheets()
                    sheet=isolated_sheets.getByName(info['name']);sheet.IsVisible=True
                    for other in manifest:
                        if other['name']!=info['name']:isolated_sheets.removeByName(other['name'])
                    if not sheet.getPrintAreas():
                        warnings.append(fallback_print_area(isolated,sheet,info))
                    export_pdf(isolated,part,True)
                finally:
                    isolated.close(True)
                reader = PdfReader(part)
                if not reader.pages or len(writer.pages) + len(reader.pages) > MAX_PAGES:
                    raise UnsafeOffice('输出超过200页或为空；请核实打印范围，未自动截断或返回文本')
                first = len(writer.pages) + 1
                for page in reader.pages:
                    writer.add_page(page)
                mapping.append({'name':info['name'], 'first_page':first, 'last_page':len(writer.pages)})
            warnings.append('Excel 公式使用原文件已有缓存值，预览不重新计算；缓存可能不是最新业务金额')
        else:
            part = scratch / 'word.pdf'; export_pdf(doc,part)
            reader = PdfReader(part)
            if not reader.pages or len(reader.pages) > MAX_PAGES:
                raise UnsafeOffice('输出超过200页或为空，停止预览')
            for page in reader.pages:
                writer.add_page(page)
        with output.open('wb') as f:
            writer.write(f)
        return {'pages':len(writer.pages),'sheets':mapping,'warnings':warnings,
                'formula_cached_values_frozen':formulas,'converter':VERSION}
    finally:
        doc.close(True)
        desktop.terminate()

if __name__ == '__main__':
    source, output, scratch = map(lambda x:Path(x).resolve(),sys.argv[1:4])
    try:
        result = convert(source,output,scratch)
    except UnsafeOffice as exc:
        result = {'error':str(exc)}
    except Exception:
        result = {'error':'Office 文档损坏、加密或转换失败；未返回原件或文本替代'}
    (scratch/'result.json').write_text(json.dumps(result,ensure_ascii=False))
