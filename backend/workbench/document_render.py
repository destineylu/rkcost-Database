"""Server-side, bounded document rendering. No originals or text in image responses."""
import io
import textwrap
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from django.core.exceptions import ValidationError
from PIL import Image, ImageDraw, ImageFont, ImageOps

MAX_TEXT = 400000
LINES_PER_PAGE = 44

def font(size):
    for path in ('C:/Windows/Fonts/msyh.ttc', 'C:/Windows/Fonts/simsun.ttc', 'C:/Windows/Fonts/arial.ttf',
                 '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc'):
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()

def document_text(path):
    try:
        return _document_text(path)
    except ValidationError:
        raise
    except Exception:
        raise ValidationError('文档损坏、加密或格式不受支持，未返回原件') from None


def _document_text(path):
    ext = path.suffix.lower()
    if ext == '.docx':
        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo('word/document.xml')
            if info.file_size > 8 * 1024 * 1024:
                raise ValidationError('文档过大，不能安全预览')
            root = ET.fromstring(archive.read(info))
            ns = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
            return '\n'.join(''.join(t.text or '' for t in p.iter(ns + 't')) for p in root.iter(ns + 'p'))[:MAX_TEXT]
    if ext in ('.xlsx', '.xls'):
        lines = []
        if ext == '.xlsx':
            import openpyxl
            book = openpyxl.load_workbook(path, read_only=True, data_only=True, keep_links=False)
            try:
                for sheet in book.worksheets[:30]:
                    lines.append('【' + sheet.title + '】')
                    for i, row in enumerate(sheet.iter_rows(max_row=3000, max_col=30, values_only=True), 1):
                        lines.append(str(i) + '  ' + ' | '.join(str(v if v is not None else '')[:200] for v in row))
                        if sum(map(len, lines)) > MAX_TEXT:
                            return '\n'.join(lines)[:MAX_TEXT]
            finally:
                book.close()
        else:
            import xlrd
            book = xlrd.open_workbook(str(path), on_demand=True)
            try:
                for sheet in book.sheets()[:30]:
                    lines.append('【' + sheet.name + '】')
                    for i in range(min(sheet.nrows, 3000)):
                        lines.append(str(i + 1) + '  ' + ' | '.join(str(v if v is not None else '')[:200] for v in sheet.row_values(i)[:30]))
            finally:
                book.release_resources()
        return '\n'.join(lines)[:MAX_TEXT]
    if ext == '.doc':
        from backend.assistant.tools import doc_text
        return str(doc_text(path))[:MAX_TEXT]
    if ext == '.pdf':
        import pypdfium2
        book = pypdfium2.PdfDocument(str(path))
        try:
            return '\n'.join(book[i].get_textpage().get_text_range() for i in range(min(len(book), 40)))[:MAX_TEXT]
        finally:
            book.close()
    raise ValidationError('此格式不提供文字预览')

def render_image(path, page, watermark):
    try:
        return _render_image(path, page, watermark)
    except ValidationError:
        raise
    except Exception:
        raise ValidationError('文档损坏、加密或格式不受支持，未返回原件') from None


def _render_image(path, page, watermark):
    if not 1 <= page <= 200:
        raise ValidationError('页码超出预览限制')
    ext = path.suffix.lower()
    if ext == '.pdf':
        import pypdfium2
        book = pypdfium2.PdfDocument(str(path))
        try:
            total = min(len(book), 200)
            if page > total:
                raise ValidationError('页码不存在')
            pdf_page = book[page - 1]
            width, height = pdf_page.get_size()
            scale = min(1.5, 1800 / max(width, height))
            bitmap = pdf_page.render(scale=scale)
            try:
                img = bitmap.to_pil().convert('RGB')
            finally:
                bitmap.close()
                pdf_page.close()
        finally:
            book.close()
    elif ext in ('.png', '.jpg', '.jpeg', '.bmp', '.tif', '.tiff', '.webp'):
        with Image.open(path) as source:
            if source.width * source.height > 40_000_000:
                raise ValidationError('图片尺寸超过安全限制')
            total = min(getattr(source, 'n_frames', 1), 200)
            if page > total:
                raise ValidationError('页码不存在')
            source.seek(page - 1)
            img = ImageOps.exif_transpose(source).convert('RGB')
            img.thumbnail((1800, 1800))
    elif ext in ('.doc', '.docx', '.xls', '.xlsx'):
        text = document_text(path)
        lines = []
        for line in text.splitlines():
            lines.extend(textwrap.wrap(line, 65, replace_whitespace=False) or [''])
        total = max(1, min(200, (len(lines) + LINES_PER_PAGE - 1) // LINES_PER_PAGE))
        if page > total:
            raise ValidationError('页码不存在')
        img = Image.new('RGB', (1400, 1900), 'white')
        draw = ImageDraw.Draw(img)
        for i, line in enumerate(lines[(page - 1) * LINES_PER_PAGE:page * LINES_PER_PAGE]):
            draw.text((45, 65 + i * 39), line, font=font(22), fill='#172435')
        draw.text((45, 1840), '文字内容预览 · 不还原Office排版 / Excel仅显示已有缓存值', font=font(20), fill='#697587')
    else:
        raise ValidationError('此格式不能安全预览；需要原件下载授权，不会以原件代替预览')
    if img.width < 700 or img.height < 500:
        canvas = Image.new('RGB', (max(700, img.width), max(500, img.height)), 'white')
        canvas.paste(img, ((canvas.width-img.width)//2, (canvas.height-img.height)//2))
        img = canvas
    overlay = Image.new('RGBA', img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    for y in range(25, img.height, 190):
        for x in range(-80, img.width, 500):
            draw.text((x, y), watermark, font=font(20), fill=(85, 105, 135, 100))
    draw.text((max(0, (img.width-500)//2), max(0, img.height//2-10)), watermark, font=font(20), fill=(85, 105, 135, 100))
    img = Image.alpha_composite(img.convert('RGBA'), overlay).convert('RGB')
    output = io.BytesIO()
    img.save(output, format='PNG')
    output.seek(0)
    return output, total
