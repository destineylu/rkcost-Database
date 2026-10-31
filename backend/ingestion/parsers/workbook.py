"""Read saved SpreadsheetML directly: numbers stay lexical strings, no recalculation."""
from decimal import Decimal, InvalidOperation
import re
from backend.ingestion.storage import IngestionError
from .package import Package, fragment

S = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
R = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
BUILTINS = {0: 'General', 1: '0', 2: '0.00', 3: '#,##0', 4: '#,##0.00', 9: '0%', 10: '0.00%',
            11: '0.00E+00', 12: '# ?/?', 13: '# ??/??', 14: 'mm-dd-yy', 15: 'd-mmm-yy', 16: 'd-mmm',
            17: 'mmm-yy', 18: 'h:mm AM/PM', 19: 'h:mm:ss AM/PM', 20: 'h:mm', 21: 'h:mm:ss', 22: 'm/d/yy h:mm',
            37: '#,##0 ;(#,##0)', 38: '#,##0 ;[Red](#,##0)', 39: '#,##0.00;(#,##0.00)',
            40: '#,##0.00;[Red](#,##0.00)', 45: 'mm:ss', 46: '[h]:mm:ss', 47: 'mmss.0', 48: '##0.0E+0', 49: '@'}


def coordinate(value):
    match = re.fullmatch(r'([A-Z]{1,3})([1-9][0-9]{0,6})', value or '')
    if not match:
        raise IngestionError('invalid_cell_coordinate')
    col = 0
    for char in match[1]:
        col = col * 26 + ord(char) - 64
    if col > 16384 or int(match[2]) > 1048576:
        raise IngestionError('cell_coordinate_limit')
    return int(match[2]), col


def rich_text(element):
    if element is None:
        return None
    # Phonetic annotations are not duplicated into source text.
    return ''.join(t.text or '' for child in element if child.tag != S + 'rPh' for t in
                   ([child] if child.tag == S + 't' else child.iter(S + 't')))


def role(name):
    if '人材机' in name: return 'resource_composition_candidate'
    if '清单与计价表' in name: return 'boq_candidate'
    if '汇总' in name: return 'rollup_candidate'
    return 'unclassified'


def row_role(cells):
    values = [c['value'] for c in cells.values() if c['kind'] == 'string' and c['value']]
    for term in ['小计', '合计', '总计']:
        if any(term in text for text in values):
            return {'kind': 'subtotal_candidate', 'basis': term, 'business_confirmed': False}
    if any('项目编码' in text or '项目名称' in text for text in values):
        return {'kind': 'header_candidate', 'basis': 'original_header_words', 'business_confirmed': False}
    return {'kind': 'unclassified', 'basis': None, 'business_confirmed': False}


def _cell(element, strings, styles, formats, worksheet):
    ref = element.get('r'); coordinate(ref)
    typ = element.get('t', 'n'); val = element.find(S + 'v'); f = element.find(S + 'f')
    raw = val.text if val is not None else None
    style_id = int(element.get('s', '0'))
    if style_id < 0 or style_id >= len(styles):
        raise IngestionError('invalid_style_reference')
    if typ not in ['n', 's', 'str', 'inlineStr', 'b', 'e', 'd']:
        raise IngestionError('unsupported_cell_type')
    fmt_id = int(styles[style_id].get('numFmtId', '0'))
    kind, value = 'blank', None
    if typ == 'inlineStr':
        kind, value = 'string', rich_text(element.find(S + 'is'))
    elif typ == 's' and raw is not None:
        try: value = strings[int(raw)]
        except (ValueError, IndexError): raise IngestionError('invalid_shared_string') from None
        if int(raw) < 0: raise IngestionError('invalid_shared_string')
        kind = 'string'
    elif typ == 'str' and val is not None:
        kind, value = 'string', raw or ''
    elif raw is not None:
        if typ == 'n':
            try:
                if not Decimal(raw).is_finite(): raise InvalidOperation
            except InvalidOperation: raise IngestionError('invalid_numeric_value') from None
            kind, value = 'number', raw
        elif typ == 'b' and raw in ['0', '1']:
            kind, value = 'boolean', raw == '1'
        elif typ in ['e', 'd']:
            kind, value = ('error' if typ == 'e' else 'iso_date'), raw
        else:
            raise IngestionError('unsupported_cell_type')
    cache_state = 'not_formula'
    if f is not None:
        cache_state = ('missing' if val is None else 'empty_string' if typ == 'str' and raw is None else
                       'empty_unresolved' if raw is None else 'error' if typ == 'e' else 'present')
    return {'coordinate': ref, 'locator': {'kind': 'excel', 'worksheet': worksheet, 'cell_range': ref},
        'attributes_raw': dict(element.attrib), 'type_raw': typ, 'value_element_present': val is not None,
        'raw_value': raw, 'kind': kind, 'value': value,
        'inline_or_shared_text_xml': fragment(element.find(S + 'is')) if typ == 'inlineStr' and element.find(S + 'is') is not None else None,
        'formula': {'text_raw': f.text, 'attributes_raw': dict(f.attrib)} if f is not None else None,
        'cache_state': cache_state, 'cache_freshness': 'not_recalculated' if f is not None else None,
        'style_id': style_id, 'num_format_id': fmt_id,
        'number_format': formats.get(fmt_id, BUILTINS.get(fmt_id)), 'style_raw': styles[style_id]}


def parse_workbook(stream):
    pkg = Package(stream)
    try:
        book = pkg.xml('xl/workbook.xml')
        if book.tag != S + 'workbook': raise IngestionError('unsupported_spreadsheet_namespace')
        rels = pkg.relationships('xl/workbook.xml')
        strings, styles, formats = [], [{'numFmtId': '0'}], {}
        for relation in rels.values():
            if relation.get('Type', '').endswith('/sharedStrings'):
                strings = [rich_text(si) for si in pkg.xml(pkg.target('xl/workbook.xml', relation)).findall(S + 'si')]
            if relation.get('Type', '').endswith('/styles'):
                st = pkg.xml(pkg.target('xl/workbook.xml', relation))
                formats = {int(n.get('numFmtId')): n.get('formatCode') for n in st.findall(S + 'numFmts/' + S + 'numFmt')}
                styles = [dict(x.attrib) for x in st.findall(S + 'cellXfs/' + S + 'xf')] or styles
        sheets, warnings, count = [], [], 0
        definitions = book.findall(S + 'sheets/' + S + 'sheet')
        if not definitions or len(definitions) > 300: raise IngestionError('sheet_count_limit')
        for definition in definitions:
            name = definition.get('name'); relation = rels.get(definition.get(R + 'id'))
            if not name or not relation: raise IngestionError('missing_sheet_relationship')
            target = pkg.target('xl/workbook.xml', relation)
            if not relation.get('Type', '').endswith('/worksheet'):
                sheets.append({'name': name, 'state': definition.get('state', 'visible'), 'part': target,
                               'rows': [], 'unsupported_sheet_type': relation.get('Type')})
                warnings.append('unsupported_sheet_type:' + name); continue
            root = pkg.xml(target)
            if root.tag != S + 'worksheet': raise IngestionError('unsupported_spreadsheet_namespace')
            rows, seen, masters = [], set(), {}
            for row in root.findall(S + 'sheetData/' + S + 'row'):
                cells = {}
                for element in row.findall(S + 'c'):
                    cell = _cell(element, strings, styles, formats, name)
                    if row.get('r') is not None and coordinate(cell['coordinate'])[0] != int(row.get('r')):
                        raise IngestionError('row_coordinate_conflict')
                    if cell['coordinate'] in seen: raise IngestionError('duplicate_cell_coordinate')
                    seen.add(cell['coordinate']); cells[cell['coordinate']] = cell; count += 1
                    if count > 200000: raise IngestionError('cell_count_limit')
                    f = cell['formula']
                    if f and f['attributes_raw'].get('t') == 'shared' and f['text_raw'] is not None:
                        sid = f['attributes_raw'].get('si')
                        if sid in masters: raise IngestionError('duplicate_shared_formula_master')
                        masters[sid] = {'coordinate': cell['coordinate'], **f}
                rows.append({'attributes_raw': dict(row.attrib), 'cells': cells, 'role_candidate': row_role(cells)})
            for row in rows:
                for cell in row['cells'].values():
                    f = cell['formula']
                    if f and f['attributes_raw'].get('t') == 'shared':
                        f['shared_master'] = masters.get(f['attributes_raw'].get('si'))
                        if f['shared_master'] is None: warnings.append('unresolved_shared_formula:' + name + '!' + cell['coordinate'])
                    if cell['cache_state'] in ['missing', 'empty_unresolved', 'error']:
                        warnings.append('formula_cache_' + cell['cache_state'] + ':' + name + '!' + cell['coordinate'])
            header_candidates = []
            for ri, row in enumerate(rows):
                row['preceding_header_candidate_rows'] = list(header_candidates)
                if row['role_candidate']['kind'] == 'header_candidate': header_candidates.append(ri)
            merges = [m.get('ref') for m in root.findall(S + 'mergeCells/' + S + 'mergeCell')]
            for merged in merges:
                start, end = (merged.split(':') + [merged])[:2]
                a, b = coordinate(start), coordinate(end)
                if a[0] > b[0] or a[1] > b[1]: raise IngestionError('invalid_merge_range')
            sheets.append({'name': name, 'state': definition.get('state', 'visible'), 'part': target,
                'attributes_raw': dict(definition.attrib), 'dimension_raw': dict(root.find(S + 'dimension').attrib) if root.find(S + 'dimension') is not None else None,
                'sheet_format_raw': dict(root.find(S + 'sheetFormatPr').attrib) if root.find(S + 'sheetFormatPr') is not None else None,
                'columns_raw': [dict(c.attrib) for c in root.findall(S + 'cols/' + S + 'col')],
                'merged_ranges': merges, 'rows': rows, 'role_candidate': role(name),
                'relationships_raw': list(pkg.relationships(target).values())})
        if len({s['name'] for s in sheets}) != len(sheets): raise IngestionError('duplicate_sheet_name')
        pr = book.find(S + 'workbookPr'); calc = book.find(S + 'calcPr')
        macros = any('vbaProject' in name for name in pkg.names)
        if macros: warnings.append('macros_preserved_not_executed')
        return {'format': 'spreadsheetml', 'state': 'partial' if any(w.startswith('unsupported_sheet_type') for w in warnings) else 'parsed',
            'warnings': warnings, 'sheets': sheets, 'physical_cell_count': count,
            'date_system': '1904' if pr is not None and pr.get('date1904') in ['1', 'true'] else '1900',
            'calculation_properties_raw': dict(calc.attrib) if calc is not None else {},
            'defined_names_raw': [fragment(n) for n in book.findall(S + 'definedNames/' + S + 'definedName')],
            'relationships_raw': list(rels.values()), 'shared_strings': strings,
            'macros_executed': False, 'formulas_recalculated': False, 'parts_read': pkg.parts,
            'package_parts_preserved_in_original': sorted(pkg.names)}
    finally:
        pkg.close()
