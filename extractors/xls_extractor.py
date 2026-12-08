"""Lector del formato histórico XLS."""

from .common import ExtractedData, issue


def extract_xls(path, progress=None):
    import xlrd

    sheets = []
    issues = [issue("libro", "XLS: se recuperan valores calculados, pero no las fórmulas originales, imágenes ni gráficos.")]
    book = xlrd.open_workbook(str(path), on_demand=True)
    try:
        for sheet in book.sheets():
            if progress:
                progress(f"XLS: leyendo hoja '{sheet.name}'.")
            rows = []
            for row_number in range(sheet.nrows):
                row = []
                for column_number in range(sheet.ncols):
                    cell = sheet.cell(row_number, column_number)
                    value = cell.value
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        value = xlrd.xldate_as_datetime(value, book.datemode)
                    elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                        value = bool(value)
                    elif cell.ctype == xlrd.XL_CELL_ERROR:
                        value = xlrd.error_text_from_code.get(value, str(value))
                        issues.append(issue(f"{sheet.name}!fila {row_number + 1}, columna {column_number + 1}", f"Error de Excel conservado: {value}."))
                    row.append(value)
                rows.append(row)
            sheets.append({"nombre": sheet.name, "numero_filas": sheet.nrows, "numero_columnas": sheet.ncols, "filas": rows})
    finally:
        book.release_resources()
    return ExtractedData({"numero_hojas": len(sheets), "hojas": sheets}, f"xlrd {xlrd.__version__}", issues)
