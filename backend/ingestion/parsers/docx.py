"""Ordered physical blocks, table cells and merge metadata; no invented page numbers."""
import re
from .package import Package, fragment
from backend.ingestion.storage import IngestionError

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


def paragraph(element):
    text, instructions, deleted, warnings = [], [], [], []
    def walk(node):
        tag = node.tag.split('}')[-1]
        if tag in ['pPr', 'rPr', 'sdtPr']:
            return  # Formatting properties are preserved in XML, not body text.
        if tag == 'del':
            deleted.append(''.join(t.text or '' for t in node.iter(W + 'delText'))); warnings.append('tracked_deletion'); return
        if tag in ['drawing', 'pict', 'object']:
            warnings.append('embedded_object_or_textbox'); return
        if tag == 'ins': warnings.append('tracked_insertion')
        if tag == 't': text.append(node.text or '')
        elif tag in ['tab']: text.append('\t')
        elif tag in ['br', 'cr']: text.append('\n')
        elif tag == 'instrText': instructions.append(node.text or '')
        for child in node: walk(child)
    walk(element)
    return {'kind': 'paragraph', 'text': ''.join(text), 'field_instructions_raw': instructions,
            'deleted_text_raw': deleted, 'warnings': sorted(set(warnings)), 'xml_fragment_normalized': fragment(element)}


def blocks(parent, part, prefix='B'):
    result = []
    for position, element in enumerate(parent, 1):
        anchor = f'{prefix}{position}'
        if element.tag == W + 'p':
            item = paragraph(element)
        elif element.tag in [W + t for t in ['sectPr', 'bookmarkStart', 'bookmarkEnd', 'commentRangeStart', 'commentRangeEnd', 'proofErr', 'permStart', 'permEnd']]:
            item = {'kind': 'structure_marker', 'tag': element.tag, 'xml_fragment_normalized': fragment(element)}
        elif element.tag == W + 'sdt':
            content = element.find(W + 'sdtContent')
            item = {'kind': 'content_control', 'blocks': blocks(content, part, anchor + '.S.B') if content is not None else [],
                    'xml_fragment_normalized': fragment(element)}
        elif element.tag == W + 'tbl':
            rows = []
            for ri, row in enumerate(element.findall(W + 'tr'), 1):
                cells, col = [], 0
                for ci, cell in enumerate(row.findall(W + 'tc'), 1):
                    props = cell.find(W + 'tcPr'); span = props.find(W + 'gridSpan') if props is not None else None
                    vm = props.find(W + 'vMerge') if props is not None else None
                    grid_span = int(span.get(W + 'val', '1')) if span is not None else 1
                    if not 0 < grid_span <= 10000: raise IngestionError('docx_grid_limit')
                    cells.append({'physical_cell': ci, 'grid_column': col, 'grid_span': grid_span,
                        'vertical_merge': vm.get(W + 'val', 'continue') if vm is not None else None,
                        'blocks': blocks(cell, part, anchor + f'.R{ri}.C{ci}.B'),
                        'properties_xml': fragment(props) if props is not None else None})
                    col += grid_span
                rows.append({'physical_row': ri, 'cells': cells,
                             'properties_xml': fragment(row.find(W + 'trPr')) if row.find(W + 'trPr') is not None else None})
            item = {'kind': 'table', 'rows': rows, 'xml_fragment_normalized': fragment(element)}
        else:
            item = {'kind': 'uninterpreted_block', 'tag': element.tag, 'xml_fragment_normalized': fragment(element)}
        item['anchor'] = anchor
        item['locator'] = {'kind': 'body', 'block': part + '#' + anchor}
        result.append(item)
        if len(result) > 10000: raise IngestionError('docx_block_limit')
    return result


def parse_docx(stream):
    pkg = Package(stream)
    try:
        document = pkg.xml('word/document.xml'); body = document.find(W + 'body')
        if body is None: raise IngestionError('docx_body_missing')
        main = blocks(body, 'word/document.xml')
        other = []
        for name in sorted(pkg.names):
            if re.fullmatch(r'word/(header\d*|footer\d*|footnotes|endnotes|comments)\.xml', name):
                root = pkg.xml(name)
                if root.tag in [W + 'footnotes', W + 'endnotes', W + 'comments']:
                    containers = []
                    for i, note in enumerate(root, 1):
                        containers.append({'kind': 'annotation_container', 'anchor': f'N{i}',
                            'locator': {'kind': 'body', 'block': name + f'#N{i}'}, 'attributes_raw': dict(note.attrib),
                            'blocks': blocks(note, name, f'N{i}.B')})
                    other.append({'part': name, 'blocks': containers})
                else:
                    other.append({'part': name, 'blocks': blocks(root, name)})
        warnings = []
        all_blocks = main + [b for p in other for b in p['blocks']]
        # Normalized fragments retain unsupported constructs in the original file,
        # but they are explicitly excluded from a claim of complete text extraction.
        def walk(items):
            for item in items:
                yield item
                if item.get('blocks'): yield from walk(item['blocks'])
                for row in item.get('rows', []):
                    for cell in row['cells']: yield from walk(cell['blocks'])
        for block in walk(all_blocks):
            if block['kind'] == 'uninterpreted_block' and block.get('tag') != W + 'sectPr':
                warnings.append('uninterpreted_block:' + block['locator']['block'])
            if block.get('warnings'): warnings.extend(block['warnings'])
            if block.get('tag') == W + 'altChunk': warnings.append('altchunk_not_followed')
        return {'format': 'wordprocessingml', 'state': 'partial' if warnings else 'parsed',
                'warnings': sorted(set(warnings)), 'body': main, 'other_parts': other,
                'relationships_raw': list(pkg.relationships('word/document.xml').values()),
                'parts_read': pkg.parts, 'package_parts_preserved_in_original': sorted(pkg.names),
                'page_numbers_inferred': False, 'fields_evaluated': False, 'macros_executed': False}
    finally:
        pkg.close()
