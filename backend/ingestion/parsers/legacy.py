"""Explicitly partial .xls cached-value reader. No formula-text reconstruction."""
import io
import math
import xlrd
from backend.ingestion.storage import IngestionError


def column(index):
    result = ''
    index += 1
    while index:
        index, rem = divmod(index - 1, 26); result = chr(65 + rem) + result
    return result


def parse_xls(stream):
    data = stream.read()
    book = xlrd.open_workbook(file_contents=data, formatting_info=True, on_demand=True, logfile=io.StringIO())
    try:
        sheets = []
        count = 0
        for sheet in book.sheets():
            if sheet.nrows * sheet.ncols > 200000: raise IngestionError('cell_count_limit')
            rows = []
            for r in range(sheet.nrows):
                cells = {}
                for c in range(sheet.ncols):
                    cell = sheet.cell(r, c)
                    if cell.ctype == xlrd.XL_CELL_EMPTY: continue
                    coord = column(c) + str(r + 1)
                    value = cell.value
                    if isinstance(value, float):
                        if not math.isfinite(value): raise IngestionError('invalid_numeric_value')
                        value = repr(value)
                    kind = {0:'blank',1:'string',2:'number',3:'date_serial',4:'boolean',5:'error',6:'blank'}[cell.ctype]
                    fmt = book.xf_list[cell.xf_index].format_key
                    cells[coord] = {'coordinate': coord, 'locator': {'kind': 'excel', 'worksheet': sheet.name, 'cell_range': coord},
                        'kind': kind, 'value': None if kind == 'blank' else value, 'type_raw': cell.ctype,
                        'formula': None, 'formula_availability': 'not_recovered_do_not_assume_constant',
                        'cache_state': 'legacy_saved_value_formula_identity_unknown',
                        'number_format': book.format_map[fmt].format_str, 'style_id': cell.xf_index,
                        'binary_float_hex': cell.value.hex() if isinstance(cell.value, float) else None}
                    count += 1
                    if count > 200000: raise IngestionError('cell_count_limit')
                rows.append({'attributes_raw': {'r': str(r + 1), **({'hidden': '1'} if sheet.rowinfo_map.get(r) and sheet.rowinfo_map[r].hidden else {})}, 'cells': cells})
            sheets.append({'name': sheet.name, 'state': ['visible','hidden','veryHidden'][sheet.visibility], 'rows': rows,
                'merged_ranges': [{'row_start': a+1, 'row_end_inclusive': b, 'column_start': c+1, 'column_end_inclusive': d} for a,b,c,d in sheet.merged_cells],
                'columns_raw': {str(c+1): {'hidden': info.hidden, 'width': info.width} for c,info in sheet.colinfo_map.items()}})
        return {'format': 'legacy_biff', 'state': 'partial', 'warnings': ['legacy_formula_text_not_recovered',
            'legacy_binary_float_saved_values_not_original_decimal_tokens', 'legacy_embedded_objects_not_extracted'],
            'date_system': '1904' if book.datemode else '1900', 'biff_version': book.biff_version,
            'sheets': sheets, 'physical_cell_count': count, 'formulas_recalculated': False, 'macros_executed': False}
    finally:
        book.release_resources()
