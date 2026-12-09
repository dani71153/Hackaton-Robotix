"""Ficha verificable de una tabla guardada, sin reinterpretar sus valores."""

import json
from math import isfinite
import re

from extractors.pdf_table_extractor import assess_table
from .table_grid import hierarchical_headers
from .table_headers import resolve_headers
from .table_segments import split_header_body


TABLE_STRUCTURE_VERSION = '4.0'
_CAPTION = re.compile(r'^\s*(?:(?:supplementary|supplemental)\s+)?(?:table|tabla)\s+(S?\d+[A-Za-z]?|[IVXLCDM]+)\b', re.I)
_NOTE = re.compile(r'^\s*(?:[*†‡§¶‖¹²³]|(?:notes?|notas?|source|fuente)\s*[:.])', re.I)
_NUMBER = re.compile(r'^\s*[<>=≤≥~≈]?\s*[+−-]?\d[\d\s.,eE+−±×*/()%:–—-]*\s*$')
_UNIT = re.compile(r'(?<!\w)(?:mm\s*Hg|mmol\s*/\s*[lL]|mg\s*/\s*d[lL]|kg\s*/\s*m[²2]|µg|μg|ng|mg|kg|cm|mm|m[lL]|yr|years?|años?)(?!\w)|%', re.I)
_MARGINS = {'cabecera', 'pie_pagina', 'metadatos', 'referencia'}


def display_text(value):
    """Normaliza espacios únicamente para las etiquetas de presentación."""
    return ' '.join(str(value).split()) if value is not None else ''


def _empty_row(row):
    return all(cell is None or isinstance(cell, str) and not cell.strip() for cell in row)


def _box(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    if not all(isinstance(number, (int, float)) and isfinite(number) for number in value):
        return None
    return list(value) if value[0] < value[2] and value[1] < value[3] else None


def _evidence(block):
    return {key: block.get(key) for key in (
        'bloque_id', 'estructura_id', 'pagina', 'origen', 'inicio_caracter', 'fin_caracter'
    )} | {'bbox': _box(block.get('bbox'))}


def _distance(table, block, role):
    rectangle, other = _box(table.get('bbox')), _box(block.get('bbox'))
    if not rectangle or not other:
        return None
    overlap = min(rectangle[2], other[2]) - max(rectangle[0], other[0])
    if overlap / min(rectangle[2] - rectangle[0], other[2] - other[0]) < 0.4:
        return None
    if role == 'titulo':
        if other[1] > rectangle[1] + min(60, (rectangle[3] - rectangle[1]) * 0.3):
            return None
        gap = max(0, rectangle[1] - other[3])
    else:
        if other[1] < rectangle[3] - 2:
            return None
        gap = max(0, other[1] - rectangle[3])
    if gap > 90:
        return None
    return gap + abs((rectangle[0] + rectangle[2]) - (other[0] + other[2])) * 0.01


def _belongs_to(table, block, tables, role):
    matches = sorted((score, item['bloque_id']) for item in tables
                     if (score := _distance(item, block, role)) is not None)
    return bool(matches and matches[0][1] == table['bloque_id'] and
                (len(matches) == 1 or matches[1][0] - matches[0][0] > 1))


def _headers(rows, title_rows, columns):
    available = [index for index, row in enumerate(rows) if index + 1 not in title_rows and not _empty_row(row)]
    header_rows = []
    for position, index in enumerate(available[:3]):
        row = rows[index]
        # Solo se propone un encabezado cuando cada columna tiene una etiqueta
        # textual y a continuación hay evidencia de valores en esas columnas.
        complete = len(row) == columns and columns > 1 and all(
            isinstance(cell, str) and display_text(cell) and re.search(r'[^\W\d_]', cell)
            and not _NUMBER.fullmatch(cell) for cell in row
        )
        data_follows = any(any(isinstance(cell, (int, float)) and not isinstance(cell, bool)
                              or isinstance(cell, str) and _NUMBER.fullmatch(cell)
                              for cell in following[1:])
                           for following in (rows[item] for item in available[position + 1:position + 4]))
        if not complete or not data_follows:
            break
        header_rows.append(index + 1)
    labels = []
    for column in range(columns):
        parts = [display_text(rows[row - 1][column]) for row in header_rows]
        labels.append({
            'columna': column + 1,
            'texto': ' / '.join(dict.fromkeys(parts)) if parts else f'C{column + 1}',
            'celdas': [{'fila': row, 'columna': column + 1} for row in header_rows],
        })
    return {'estado': 'propuesto' if header_rows else 'pendiente', 'filas': header_rows, 'columnas': labels}


def _note_fragments(block):
    text = block['texto']
    starts = [match.start() for match in re.finditer(
        r'(?m)^[ \t]*(?:[*†‡§¶‖¹²³]|(?:notes?|notas?|source|fuente)\s*[:.])', text, re.I
    )]
    fragments = []
    for start, end in zip(starts, starts[1:] + [len(text)]):
        evidence = _evidence(block)
        evidence.update({'inicio_en_bloque': start, 'fin_en_bloque': end})
        base = block.get('inicio_caracter')
        evidence['inicio_caracter'] = base + start if isinstance(base, int) else None
        evidence['fin_caracter'] = base + end if isinstance(base, int) else None
        original = text[start:end]
        fragments.append({'texto_original': original, 'texto': display_text(original),
                          'evidencia': evidence, 'estado': 'propuesto'})
    return fragments


def build_table_profile(table, data, blocks=(), sections=()):
    """Propone contexto y encabezados con evidencia; las filas fuente se conservan."""
    rows = data['filas']
    assessment = assess_table(rows)
    columns = assessment['numero_columnas']
    local = [block for block in blocks if block.get('estructura_id') == table['estructura_id']
             and block.get('pagina') == table['pagina']]
    tables = [block for block in local if block.get('tipo') == 'tabla']
    if not any(block['bloque_id'] == table['bloque_id'] for block in tables):
        tables.append(table)
    leading = [(index, row) for index, row in enumerate(rows, 1) if not _empty_row(row)][:2]
    title_rows = [index for index, row in leading
                  if row and isinstance(row[0], str) and _CAPTION.match(row[0])
                  and all(cell in (None, '') for cell in row[1:])]
    title_label = _CAPTION.match(rows[title_rows[0] - 1][0]).group(1).casefold() if title_rows else None
    captions = [block for block in local if block.get('tipo') not in _MARGINS | {'tabla'}
                and _CAPTION.match(block.get('texto') or '')
                and (title_label is None or _CAPTION.match(block['texto']).group(1).casefold() == title_label)
                and _belongs_to(table, block, tables, 'titulo')]
    title = None
    if captions:
        caption = min(captions, key=lambda block: _distance(table, block, 'titulo'))
        title = {'texto_original': caption['texto'], 'texto': display_text(caption['texto']),
                 'fuente': 'bloque', 'evidencia': _evidence(caption), 'estado': 'propuesto'}
    elif title_rows:
        index = title_rows[0]
        title = {'texto_original': rows[index - 1][0], 'texto': display_text(rows[index - 1][0]),
                 'fuente': 'celda', 'evidencia': {'bloque_id': table['bloque_id'], 'fila': index, 'columna': 1},
                 'estado': 'propuesto'}
    notes = []
    for block in local:
        if (block.get('tipo') not in _MARGINS | {'tabla'} and _NOTE.match(block.get('texto') or '')
                and _belongs_to(table, block, tables, 'nota')):
            notes.extend(_note_fragments(block))
    notes.sort(key=lambda note: (note['evidencia']['bbox'][1], note['evidencia']['bloque_id'], note['evidencia']['inicio_en_bloque']))
    headers = _headers(rows, title_rows, columns)
    reconstruction = data.get('reconstruccion') or {}
    empty_rows = [index for index, row in enumerate(rows, 1) if _empty_row(row)]
    available = [index for index in range(1, len(rows) + 1) if index not in title_rows + empty_rows]
    first_data = next((index for index in available if any(
        isinstance(cell, str) and _NUMBER.fullmatch(cell) or type(cell) in (int, float)
        for cell in rows[index - 1][1:])), None)
    header_area = [index for index in available if first_data is not None and index < first_data]
    positional = resolve_headers(rows, header_area, reconstruction.get('columnas', []), reconstruction.get('fragmentos_indice', []))
    if positional:
        headers = positional
    elif headers['filas']:
        positional = hierarchical_headers(rows, headers['filas'], columns, reconstruction.get('fragmentos', []))
        if positional:
            headers = positional
    segmentation = None
    if headers['estado'] == 'pendiente':
        segmentation = split_header_body(table, rows, header_area, reconstruction.get('columnas', []),
                                         reconstruction.get('fragmentos_indice', []), first_data)
        if segmentation:
            headers = segmentation['encabezados']
    context_rows = sorted({item['fila_fuente'] for item in segmentation['contextos']}) if segmentation else []
    uncertain = []
    if headers['estado'] == 'pendiente':
        available = [index for index in range(len(rows)) if index + 1 not in title_rows + empty_rows]
        first_data = next((position for position, index in enumerate(available)
                           if any(isinstance(cell, str) and _NUMBER.fullmatch(cell) or type(cell) in (int, float)
                                  for cell in rows[index][1:])), None)
        if first_data is not None:
            uncertain = [index + 1 for index in available[:first_data]]
    issues = list(assess_table(rows, title_rows + headers['filas'] + empty_rows + context_rows)['incidencias'])
    issues.extend(reconstruction.get('incidencias', []))
    if title is None:
        issues.append('No se encontró un título de tabla con evidencia suficiente en esta página.')
    if headers['estado'] == 'pendiente':
        issues.append('Encabezados pendientes: se usan C1, C2, etc.; no hay evidencia suficiente para asignar sus etiquetas.')
    if uncertain:
        issues.append('Filas previas al cuerpo sin clasificar: ' + ', '.join(map(str, uncertain)) + '; se conservan fuera de los registros de datos.')
    declared = {key: data.get(key) for key in ('numero_filas', 'numero_columnas')}
    dimensions_match = (all(value is None or type(value) is int and value == assessment[key]
                            for key, value in declared.items()) if any(value is not None for value in declared.values()) else None)
    if dimensions_match is False:
        issues.append('Las dimensiones declaradas no coinciden con la matriz guardada.')
    units, ambiguous = [], []
    nulls = empty = 0
    for row_number, row in enumerate(rows, 1):
        for column_number, cell in enumerate(row, 1):
            nulls += cell is None
            empty += isinstance(cell, str) and cell == ''
            if isinstance(cell, str):
                for match in _UNIT.finditer(cell):
                    units.append({'texto': match.group(), 'fila': row_number, 'columna': column_number,
                                  'inicio_caracter': match.start(), 'fin_caracter': match.end()})
                if re.search(r'\d\s*\n\s*[.,]\s*$', cell):
                    ambiguous.append(f'F{row_number}C{column_number}')
    if ambiguous:
        issues.append('Puntuación numérica separada en ' + ', '.join(ambiguous) + '; valores pendientes de revisión.')
    body_indices = [index for index in range(1, len(rows) + 1) if index not in title_rows + headers['filas'] + uncertain + empty_rows]
    if segmentation:
        body_indices = [record['fila_fuente'] for record in segmentation['registros']]
    body_rows = [rows[index - 1] for index in body_indices]
    return {
        'version': TABLE_STRUCTURE_VERSION, 'estado': 'pendiente', 'titulo': title,
        'secciones': list(sections), 'encabezados': headers,
        'filas_titulo': title_rows,
        'filas_vacias': empty_rows,
        'filas_sin_clasificar': uncertain,
        'filas_cuerpo': body_indices,
        'segmentacion': segmentation,
        'notas': notes, 'unidades': units,
        'medidas_encabezado': headers.get('medidas', []),
        'verificacion': {
            'numero_filas': len(rows), 'numero_columnas': columns,
            'dimensiones_declaradas': declared, 'dimensiones_coinciden': dimensions_match,
            'celdas_nulas': nulls, 'cadenas_vacias': empty,
            'celdas_ausentes': len(rows) * columns - sum(map(len, rows)),
            'filas_irregulares': [index for index, row in enumerate(rows, 1) if len(row) != columns],
            'cuerpo': {'numero_filas': len(body_rows), 'numero_columnas': columns,
                       'celdas_nulas': sum(cell is None for row in body_rows for cell in row),
                       'cadenas_vacias': sum(isinstance(cell, str) and cell == '' for row in body_rows for cell in row),
                       'celdas_ausentes': len(body_rows) * columns - sum(map(len, body_rows))},
            'incidencias': issues,
        },
        'procedencia': {key: table.get(key) for key in (
            'project_id', 'paper_id', 'estructura_id', 'bloque_id', 'pagina', 'origen', 'sha256_fuente'
        )},
        'criterio': 'Asociaciones y encabezados propuestos para revisión. Las unidades son menciones literales; '
                    'no se convierten valores ni se unen tablas. Las filas de cuerpo son una separación provisional.',
    }


def organize_table(rows, profile):
    """Separa los registros del cuerpo de su título y sus encabezados."""
    indices = profile['filas_cuerpo']
    result = {
        'titulo': (profile.get('titulo') or {}).get('texto'),
        'encabezados': [column['texto'] for column in profile['encabezados']['columnas']],
        'encabezados_estado': profile['encabezados']['estado'],
        'filas': [list(rows[index - 1]) for index in indices],
        'filas_fuente': list(indices),
        'filas_titulo': list(profile.get('filas_titulo', [])),
        'filas_encabezados': list(profile['encabezados']['filas']),
        'filas_sin_clasificar': list(profile.get('filas_sin_clasificar', [])),
        'filas_vacias': list(profile.get('filas_vacias', [])),
        'medidas_encabezado': list(profile.get('medidas_encabezado', [])),
    }
    segmentation = profile.get('segmentacion')
    if segmentation:
        contexts = {item['contexto_id']: item for item in segmentation['contextos']}
        result['filas'] = []
        for record in segmentation['registros']:
            parts = [contexts[identifier]['texto'] for identifier in (record['grupo_id'], record['variable_id']) if identifier is not None]
            parts.append(str(record['medida']))
            result['filas'].append([' / '.join(parts), *record['valores']])
        result['contextos'] = segmentation['contextos']
        result['registros'] = segmentation['registros']
        result['vista'] = segmentation['vista']
    return result
