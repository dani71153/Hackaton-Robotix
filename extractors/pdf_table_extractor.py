"""Validación de tablas guardadas y recortes de referencia del PDF."""

from math import isfinite
import re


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


def assess_table(rows):
    validate_rows(rows)
    columns = max(map(len, rows))
    warnings = []
    if len({len(row) for row in rows}) > 1:
        warnings.append("Las filas tienen distintas cantidades de columnas; se conservan completas.")
    first_only = [index for index, row in enumerate(rows, 1) if columns > 1 and row and row[0] not in (None, "") and all(cell in (None, "") for cell in row[1:])]
    empty = [index for index, row in enumerate(rows, 1) if all(cell in (None, "") for cell in row)]
    split_numbers = [
        f"F{row_number}C{column_number}"
        for row_number, row in enumerate(rows, 1)
        for column_number, cell in enumerate(row, 1)
        if isinstance(cell, str) and re.search(r"\d\s+[.,]\s*\d|\d[.,]\s+\d", cell)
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
