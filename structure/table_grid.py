"""Reconstrucción conservadora de celdas a partir de su geometría y texto."""

from collections import Counter
from copy import deepcopy
import re
from statistics import median


_CAPTION = re.compile(r'^\s*(?:(?:supplementary|supplemental)\s+)?(?:table|tabla)\s+(?:S?\d+|[IVXLCDM]+)\b', re.I)


def _characters(text):
    return Counter(character for character in text if not character.isspace())


def line_bands(fragments):
    """Agrupa líneas del PDF que comparten una altura visual."""
    bands = []
    for fragment in sorted(fragments, key=lambda item: ((item['bbox'][1] + item['bbox'][3]) / 2, item['bbox'][0])):
        center = (fragment['bbox'][1] + fragment['bbox'][3]) / 2
        tolerance = max(1.5, (fragment['bbox'][3] - fragment['bbox'][1]) * 0.3)
        if bands and abs(center - median((item['bbox'][1] + item['bbox'][3]) / 2 for item in bands[-1])) <= tolerance:
            bands[-1].append(fragment)
        else:
            bands.append([fragment])
    return bands


def _column_bounds(index):
    count = index['numero_columnas']
    complete = [row for row in index['celdas'] if all(cell is not None for cell in row)
                and all(abs(row[column][2] - row[column + 1][0]) <= 1 for column in range(count - 1))]
    if len(complete) < 2:
        return None
    boundaries = [[row[0][0], *[cell[2] for cell in row]] for row in complete]
    if any(max(values) - min(values) > 2 for values in zip(*boundaries)):
        return None
    positions = [median(values) for values in zip(*boundaries)]
    return [[positions[column], positions[column + 1]] for column in range(count)]


def reconstruct_grid(index, rows, lines):
    """Reparte texto espacialmente separado; exige cobertura literal completa."""
    original = deepcopy(rows)
    result = deepcopy(rows)
    bounds = _column_bounds(index)
    details = {'version': '2.0', 'columnas': bounds or [], 'filas_reconstruidas': [],
               'fragmentos': [], 'fragmentos_indice': [], 'incidencias': []}
    if not bounds:
        return result, details
    count = index['numero_columnas']
    for row_number, cells in enumerate(index['celdas'], 1):
        populated = [cell for cell in result[row_number - 1] if cell not in (None, '')]
        if len(populated) == 1 and isinstance(populated[0], str) and _CAPTION.match(populated[0]):
            continue
        nonempty_cells = [cell for cell in cells if cell is not None]
        if not nonempty_cells:
            continue
        top, bottom = min(cell[1] for cell in nonempty_cells), max(cell[3] for cell in nonempty_cells)
        fragments = []
        ambiguous = False
        for identifier, line in enumerate(lines):
            box = line['bbox']
            if not top <= (box[1] + box[3]) / 2 < bottom or not line['texto'].strip():
                continue
            overlaps = [max(0, min(box[2], right) - max(box[0], left)) for left, right in bounds]
            column = max(range(count), key=overlaps.__getitem__)
            # Una línea que atraviesa ampliamente varias columnas no permite
            # repartir sus caracteres con seguridad.
            if overlaps[column] < (box[2] - box[0]) * 0.8:
                ambiguous = True
            fragments.append({'id': identifier, 'fila': row_number, 'columna': column + 1,
                              'bbox': list(box), 'texto': line['texto']})
        if not fragments:
            continue
        details['fragmentos_indice'].extend(fragments)
        merged = any(cell is not None and sum(left >= cell[0] - 1 and right <= cell[2] + 1 for left, right in bounds) > 1 for cell in cells)
        aligned = any(len({item['columna'] for item in band}) > 1 for band in line_bands(fragments))
        if not merged:
            # También conserva evidencia para encabezados ya bien divididos.
            details['fragmentos'].extend(fragments)
            continue
        if ambiguous or not aligned:
            continue
        rebuilt = [None] * count
        for column in range(1, count + 1):
            pieces = sorted((item for item in fragments if item['columna'] == column), key=lambda item: (item['bbox'][1], item['bbox'][0]))
            if pieces:
                rebuilt[column - 1] = '\n'.join(piece['texto'] for piece in pieces)
            elif cells[column - 1] is not None:
                rebuilt[column - 1] = ''
        before = '\n'.join(str(cell) for cell in original[row_number - 1] if cell is not None)
        after = '\n'.join(str(cell) for cell in rebuilt if cell is not None)
        if _characters(before) != _characters(after):
            details['incidencias'].append(f'Fila {row_number}: no se reconstruyó porque el texto posicional no cubre todos los caracteres originales.')
            continue
        result[row_number - 1] = rebuilt
        details['filas_reconstruidas'].append(row_number)
        details['fragmentos'].extend(fragments)
    return result, details


def hierarchical_headers(rows, header_rows, columns, fragments):
    """Propone grupos de encabezados a partir de padres y líneas inferiores."""
    selected = [item for item in fragments if item['fila'] in header_rows]
    if not selected or len({item['id'] for item in selected}) != len(selected):
        return None
    bands = line_bands(selected)
    groups = []
    inherited = {column: [] for column in range(1, columns + 1)}
    group_ids = set()
    if len(bands) > 1:
        parents = bands[0]
        children = [item for band in bands[1:] for item in band]
        assignments = {item['id']: [] for item in parents}
        for child in children:
            center = (child['bbox'][0] + child['bbox'][2]) / 2
            matches = sorted((abs(center - (parent['bbox'][0] + parent['bbox'][2]) / 2), parent['id']) for parent in parents)
            if len(matches) == 1 or matches[1][0] - matches[0][0] > 1:
                assignments[matches[0][1]].append(child)
        for parent in parents:
            descendants = assignments[parent['id']]
            covered = sorted({item['columna'] for item in descendants})
            if len(covered) > 1 and covered == list(range(covered[0], covered[-1] + 1)):
                centers = [(item['bbox'][0] + item['bbox'][2]) / 2 for item in descendants]
                if parent['bbox'][0] <= median(centers) <= parent['bbox'][2]:
                    groups.append({'texto': parent['texto'], 'columnas': covered, 'fragmento': parent})
                    group_ids.add(parent['id'])
                    for column in covered:
                        inherited[column].append(parent['texto'])
    labels = []
    for column in range(1, columns + 1):
        own = sorted((item for item in selected if item['columna'] == column and item['id'] not in group_ids),
                     key=lambda item: (item['bbox'][1], item['bbox'][0]))
        if not own:
            return None
        leaf = [' '.join(item['texto'].split()) for item in own]
        parts = [' '.join(text.split()) for text in inherited[column]] + leaf
        labels.append({'columna': column, 'texto': ' / '.join(dict.fromkeys(parts)), 'texto_corto': leaf[0].split(',')[0],
                       'celdas': [{'fila': row, 'columna': column} for row in header_rows], 'fragmentos': own})
    return {'estado': 'propuesto', 'filas': list(header_rows), 'columnas': labels, 'grupos': groups}
