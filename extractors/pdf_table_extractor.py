"""Segunda pasada por celdas indexadas, validación y recortes de referencia."""

import hashlib
import json
from math import isfinite
import re

from structure.table_grid import reconstruct_grid

TABLE_EXTRACTION_VERSION = '3.0'


def index_fingerprint(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()


def is_indexed_table(data):
    return data.get('version_indice') == 1 and 'celdas' in data


def validate_rows(rows):
    if not isinstance(rows, list) or not rows or not any(isinstance(row, list) and row for row in rows):
        raise ValueError("La tabla debe contener filas y columnas.")
    for row in rows:
        if not isinstance(row, list):
            raise ValueError("Cada fila debe ser una lista.")
        for cell in row:
            if not (cell is None or isinstance(cell, (str, bool, int, float))):
                raise ValueError("La tabla contiene un tipo de celda no compatible con JSON.")
            if isinstance(cell, float) and not isfinite(cell):
                raise ValueError("La tabla contiene un valor numérico no finito.")


def assess_table(rows, ignored_rows=()):
    validate_rows(rows)
    columns = max(map(len, rows))
    warnings = []
    if len({len(row) for row in rows}) > 1:
        warnings.append("Las filas tienen distintas cantidades de columnas; se conservan completas.")
    first_only = [index for index, row in enumerate(rows, 1) if index not in ignored_rows and columns > 1 and row and row[0] not in (None, "") and all(cell in (None, "") for cell in row[1:])]
    empty = [index for index, row in enumerate(rows, 1) if index not in ignored_rows and all(cell in (None, "") for cell in row)]
    split_numbers = [
        f"F{row_number}C{column_number}"
        for row_number, row in enumerate(rows, 1)
        for column_number, cell in enumerate(row, 1)
        if row_number not in ignored_rows and isinstance(cell, str) and re.search(r"\d\s+[.,]\s*\d|\d[.,]\s+\d", cell)
    ]
    if first_only:
        warnings.append(f"Contenido solo en la primera columna en filas {', '.join(map(str, first_only))}. Puede haber celdas combinadas o columnas sin separar.")
    if empty:
        warnings.append(f"Filas vacías conservadas: {', '.join(map(str, empty))}.")
    if split_numbers:
        warnings.append(f"Posibles números separados por espacios en {', '.join(split_numbers)}. No se corrigieron automáticamente.")
    return {"numero_filas": len(rows), "numero_columnas": columns, "incidencias": warnings}


def checked_rect(page, bbox):
    import pymupdf

    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4 or not all(isinstance(value, (int, float)) and isfinite(value) for value in bbox):
        raise ValueError("La región debe contener cuatro coordenadas finitas: x0, y0, x1, y1.")
    rectangle = pymupdf.Rect(bbox)
    if rectangle.is_empty or rectangle.is_infinite or not page.rect.contains(rectangle):
        raise ValueError("La región debe tener área positiva y estar dentro de la página del PDF.")
    return rectangle


def extract_indexed_table(page, index):
    """Lee únicamente las celdas localizadas en la primera pasada."""
    import pymupdf

    if not is_indexed_table(index):
        raise ValueError('El bloque no tiene un índice de celdas compatible. Ejecuta la primera pasada con la opción 4.')
    region = checked_rect(page, index['bbox'])
    cells = index['celdas']
    count = index.get('numero_columnas')
    if (not isinstance(cells, list) or not cells or type(count) is not int or count < 1
            or index.get('numero_filas') != len(cells)
            or any(not isinstance(row, list) or len(row) != count for row in cells)):
        raise ValueError('El índice tiene dimensiones de celdas inconsistentes.')
    rectangles = []
    for row in cells:
        normalized = []
        for cell in row:
            rectangle = checked_rect(page, cell) if cell is not None else None
            if rectangle is not None and not region.contains(rectangle):
                raise ValueError('Una celda queda fuera de la región indexada de la tabla.')
            normalized.append(rectangle)
        rectangles.append(normalized)
    textpage = page.get_textpage(clip=region, flags=pymupdf.TEXTFLAGS_TEXT)
    rows = [[textpage.extractTextbox(cell) if cell is not None else None for cell in row] for row in rectangles]
    lines = [{'bbox': list(line['bbox']), 'texto': ''.join(span['text'] for span in line['spans'])}
             for block in textpage.extractDICT()['blocks'] for line in block.get('lines', [])]
    rebuilt, details = reconstruct_grid(index, rows, lines)
    return {'filas': rebuilt, 'filas_indice': rows, 'reconstruccion': details, 'bbox': list(region), **assess_table(rebuilt),
            'extractor': f'PyMuPDF {pymupdf.__version__} · TextPage.extractTextbox',
            'version_extractor_tablas': TABLE_EXTRACTION_VERSION}


def render_region(path, page_number, bbox, destination):
    import pymupdf

    with pymupdf.open(path) as document:
        if document.needs_pass:
            raise ValueError("El PDF requiere contraseña.")
        if not 1 <= page_number <= len(document):
            raise ValueError("La página no existe en el PDF.")
        page = document[page_number - 1]
        rectangle = checked_rect(page, bbox)
        page.get_pixmap(clip=rectangle, dpi=160, alpha=False).save(destination)
