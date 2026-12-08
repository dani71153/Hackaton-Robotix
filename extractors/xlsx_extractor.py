"""Lee todas las hojas de XLSX y conserva fórmulas y valores almacenados."""

from itertools import zip_longest
from zipfile import ZipFile

from .common import ExtractedData, issue


def extract_xlsx(path, progress=None):
    import openpyxl

    issues = []
    sheets = []
    formulas_book = openpyxl.load_workbook(path, read_only=True, data_only=False)
    try:
        values_book = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            for sheet in formulas_book.worksheets:
                if progress:
                    progress(f"XLSX: leyendo hoja '{sheet.title}'.")
                rows, formulas, formats = [], [], {}
                cached_rows = values_book[sheet.title].iter_rows()
                for row_number, (row, cached_row) in enumerate(
                    zip_longest(sheet.iter_rows(), cached_rows, fillvalue=()), start=1
                ):
                    rows.append([cell.value for cell in row])
                    for column, cell in enumerate(row):
                        if cell.value is None:
                            continue
                        coordinate = cell.coordinate
                        if cell.number_format != "General":
                            formats[coordinate] = cell.number_format
                        if cell.data_type == "f":
                            expression = cell.value
                            if not isinstance(expression, str):
                                expression = {
                                    "tipo": type(expression).__name__,
                                    "texto": getattr(expression, "text", None),
                                    "rango": getattr(expression, "ref", None),
                                }
                                rows[-1][column] = expression
                            cached_value = cached_row[column].value if column < len(cached_row) else None
                            formulas.append({"celda": coordinate, "formula": expression, "valor_guardado": cached_value})
                            if cached_value is None:
                                issues.append(issue(f"{sheet.title}!{coordinate}", "Fórmula sin resultado almacenado; openpyxl no la calcula."))
                        elif cell.data_type == "e":
                            issues.append(issue(f"{sheet.title}!{coordinate}", f"Error de Excel conservado: {cell.value}."))
                    if progress and row_number % 1000 == 0:
                        progress(f"XLSX: hoja '{sheet.title}', {row_number} filas leídas.")
                sheets.append({
                    "nombre": sheet.title,
                    "visibilidad": sheet.sheet_state,
                    "numero_filas": len(rows),
                    "numero_columnas": max((len(row) for row in rows), default=0),
                    "filas": rows,
                    "formulas": formulas,
                    "formatos_celdas": formats,
                })
        finally:
            values_book.close()
    finally:
        formulas_book.close()

    with ZipFile(path) as archive:
        unparsed = [
            name for name in archive.namelist()
            if name.startswith(("xl/media/", "xl/charts/", "xl/comments/"))
            or (name.startswith("xl/comments") and name.endswith(".xml"))
        ]
    for name in unparsed:
        issues.append(issue(name, "Objeto de Excel no interpretado; se conserva en el archivo original."))
    return ExtractedData(
        {"numero_hojas": len(sheets), "hojas": sheets, "objetos_sin_interpretar": unparsed},
        f"openpyxl {openpyxl.__version__}",
        issues,
    )
