"""Vista de lectura de una selección; conserva los bloques fuente sin cambios."""

import json
import re

from .console_formatting import panel, wrap_text
from structure.page_reading import is_drop_cap


_WORD = re.compile(r"[^\W\d_]+(?:[-’'][^\W\d_]+)*", re.UNICODE)
_LINE_HYPHEN = re.compile(r'([^\W\d_]+)-[ \t]*\n[ \t]*([^\W\d_]+(?:-[^\W\d_]+)*)', re.UNICODE)
_NOTE = re.compile(r'^\s*(?:[*†‡§¶‖¹²³]|(?:notes?|notas?|source|fuente)\s*[:.])', re.I)


def _box(block):
    box = block.get('bbox')
    return json.loads(box) if isinstance(box, str) else box


def _text(text, vocabulary=()):
    # El guion discrecional indica una división editorial de la palabra.
    text = re.sub(r'(?<=\w)\u00ad\s*\n\s*(?=\w)', '', text)
    text = re.sub(r'\u00ad(?=\s*$)', '-', text)
    text = text.replace('\u00ad', '')
    # Solo se quita un guion visible si la forma unida aparece en el documento
    # y la forma con guion carece de esa evidencia. Nunca se corrigen números.
    def join(match):
        joined = match[1] + match[2]
        literal = match[1] + '-' + match[2]
        return joined if joined.casefold() in vocabulary and literal.casefold() not in vocabulary else literal
    text = _LINE_HYPHEN.sub(join, text)
    return '\n\n'.join(' '.join(part.split()) for part in re.split(r'\n\s*\n', text) if part.strip())


def _continues(previous, following):
    first, second = previous['bloques'][-1], following
    if (first['tipo'] != 'parrafo' or second['tipo'] != 'parrafo'
            or first.get('seccion_id') != second.get('seccion_id')):
        return False
    ending, beginning = first['texto'].rstrip(), second['texto'].lstrip()
    if (not ending or not beginning or not beginning[0].islower()
            or second['pagina'] - first['pagina'] not in (0, 1)):
        return False
    if _drop_cap(first, second):
        return True
    if ending.endswith('\u00ad'):
        return True
    if ending[-1] in '.!?;:':
        return False
    a, b = _box(first), _box(second)
    if not a or not b:
        return False
    if second['pagina'] == first['pagina'] + 1:
        return True
    if second['pagina'] != first['pagina']:
        return False
    # Las cajas de líneas de una capa OCR pueden solaparse ligeramente.
    # Solo se amplía esa tolerancia cuando hay un guion de continuación.
    minimum_gap = -1
    if ending.endswith('-'):
        fonts = [json.loads(block.get('metadatos') or '{}').get('tamano_fuente', 0)
                 for block in (first, second)]
        if all(fonts):
            minimum_gap = -max(1, min(fonts) * 0.85)
    # Continuación en la columna siguiente, o en el bloque contiguo inferior.
    return ((b[0] >= a[2] - 2 and b[1] < a[3])
            or abs(a[0] - b[0]) <= 3 and minimum_gap <= b[1] - a[3] <= 16)


def _drop_cap(first, following):
    if first['pagina'] != following['pagina']:
        return False
    a = json.loads(first.get('metadatos') or '{}')
    b = json.loads(following.get('metadatos') or '{}')
    if a.get('region_id') != b.get('region_id'):
        return False
    return is_drop_cap({'texto': first['texto'], 'bbox': _box(first), 'tamano_fuente': a.get('tamano_fuente')},
                       {'texto': following['texto'], 'bbox': _box(following), 'tamano_fuente': b.get('tamano_fuente')})


def _belongs(fragment, table):
    box, region = _box(fragment), _box(table)
    if not box or not region or fragment['pagina'] != table['pagina']:
        return False
    overlap = max(0, min(box[2], region[2]) - max(box[0], region[0]))
    overlap *= max(0, min(box[3], region[3]) - max(box[1], region[1]))
    area = (box[2] - box[0]) * (box[3] - box[1])
    return area > 0 and overlap / area >= 0.8


def reading_selection(blocks, title, width, table_views=None, source_blocks=None):
    """Texto continuo, tablas como referencias y notas separadas con evidencia."""
    if not blocks:
        return panel(title, 'No hay bloques en esta selección.', width)
    table_views = table_views or {}
    source_blocks = source_blocks if source_blocks is not None else blocks
    positions = {block['bloque_id']: index for index, block in enumerate(source_blocks)}
    vocabulary = {word.casefold() for block in source_blocks
                  for word in _WORD.findall(block['texto'])}
    tables = [block for block in blocks if block['tipo'] == 'tabla']
    selected = {block['bloque_id'] for block in blocks}
    notes, note_ids = [], set()
    for table in tables:
        candidate = table_views.get(table['bloque_id']) or {}
        profile = candidate.get('ficha') or {}
        for note in profile.get('notas', []):
            identifier = note['evidencia']['bloque_id']
            if identifier in selected:
                notes.append((table, note))
                note_ids.add(identifier)
    # Si falta la segunda pasada, aún puede presentarse una nota explícita
    # debajo de una única tabla. Esta asociación es solo de presentación.
    for block in blocks:
        if block['bloque_id'] in note_ids or block['tipo'] != 'parrafo' or not _NOTE.match(block['texto']):
            continue
        box = _box(block)
        if not box:
            continue
        candidates = []
        for table in tables:
            region = _box(table)
            if not region or table['pagina'] != block['pagina']:
                continue
            overlap = min(box[2], region[2]) - max(box[0], region[0])
            span = min(box[2] - box[0], region[2] - region[0])
            gap = box[1] - region[3]
            if span > 0 and overlap / span >= 0.4 and -2 <= gap <= 90:
                candidates.append((abs(gap), table['bloque_id'], table))
        candidates.sort(key=lambda candidate: candidate[:2])
        if candidates and (len(candidates) == 1 or candidates[1][0] - candidates[0][0] > 1):
            for text in re.split(r'\n(?=[ \t]*[*†‡§¶‖¹²³])', block['texto']):
                notes.append((candidates[0][2], {'texto_original': text}))
            note_ids.add(block['bloque_id'])
    groups, fragments, margins = [], [], []
    for block in blocks:
        kind = block['tipo']
        if kind == 'tabla' or block['bloque_id'] in note_ids:
            continue
        if kind == 'texto_tabla':
            if not any(_belongs(block, table) for table in tables):
                fragments.append(block)
            continue
        if kind in ('cabecera', 'pie_pagina', 'metadatos'):
            margins.append(block)
            continue
        if not block['texto'].strip():
            continue
        contiguous = False
        if groups:
            first = positions.get(groups[-1]['bloques'][-1]['bloque_id'])
            last = positions.get(block['bloque_id'])
            if first is not None and last is not None and first < last:
                contiguous = all(item['tipo'] in ('tabla', 'texto_tabla', 'cabecera', 'pie_pagina', 'metadatos')
                                 or item['bloque_id'] in note_ids for item in source_blocks[first + 1:last])
        if groups and contiguous and _continues(groups[-1], block):
            separator = '' if _drop_cap(groups[-1]['bloques'][-1], block) else '\n'
            groups[-1]['texto'] = groups[-1]['texto'].rstrip() + separator + block['texto'].lstrip()
            groups[-1]['bloques'].append(block)
        else:
            groups.append({'tipo': kind, 'texto': block['texto'], 'bloques': [block]})
    pages = sorted({block['pagina'] for block in blocks})
    page_range = str(pages[0]) if len(pages) == 1 else f'{pages[0]}–{pages[-1]}'
    page_label = 'página' if len(pages) == 1 else 'páginas'
    table_label = 'tabla' if len(tables) == 1 else 'tablas'
    overview = f"Vista de lectura · {page_label} {page_range} · {len(tables)} {table_label}"
    overview += '\nLos bloques originales se consultan activando d en el índice.'
    result = [panel(title, overview, width), '']
    for index, group in enumerate(groups):
        text = _text(group['texto'], vocabulary)
        if group['tipo'] in ('encabezado', 'titulo'):
            if index == 0 and text.casefold() == ' '.join(title.split()).casefold():
                continue
            result.extend([wrap_text(text, width), '─' * min(len(text), width), ''])
        else:
            result.extend([wrap_text(part, width) for part in text.split('\n\n')])
            result.append('')
    if tables:
        result.extend([wrap_text('TABLAS DE ESTA SELECCIÓN', width), '─' * width, ''])
        for table in tables:
            candidate = table_views.get(table['bloque_id']) or {}
            profile = candidate.get('ficha') or {}
            caption = (profile.get('titulo') or {}).get('texto')
            if not caption:
                caption_block = next((block for block in blocks if block['tipo'] == 'texto_tabla'
                                      and _belongs(block, table) and re.match(r'^\s*(Table|Tabla)\s+\w+', block['texto'], re.I)), None)
                caption = _text(caption_block['texto'], vocabulary) if caption_block else 'Tabla localizada'
            data = json.loads(table['datos'])
            columns = candidate.get('numero_columnas', data.get('numero_columnas'))
            if profile:
                state = f"{len(profile['filas_cuerpo'])} filas de datos × {columns} columnas · contenido guardado"
            elif data.get('version_indice') == 1:
                state = f"{data['numero_filas']} filas × {columns} columnas localizadas · segunda pasada pendiente"
            else:
                matrix = data.get('filas') or []
                state = f"{len(matrix)} filas × {max(map(len, matrix), default=0)} columnas · matriz original guardada"
            body = f"Página {table['pagina']} · {state}\nPara consultar la tabla completa: opción 7 del menú principal."
            result.extend([panel(caption, body, width), ''])
    if notes:
        result.extend([wrap_text('NOTAS DE LAS TABLAS', width), '─' * width, ''])
        previous_table = None
        for table, note in notes:
            if table['bloque_id'] != previous_table:
                result.append(wrap_text(f"Notas de tabla · página {table['pagina']}", width))
                previous_table = table['bloque_id']
            result.extend(wrap_text(part, width) for part in _text(note['texto_original'], vocabulary).split('\n\n'))
            result.append('')
    if fragments:
        result.extend([wrap_text('TEXTO TABULAR SIN MATRIZ EN ESTA SELECCIÓN', width),
                       wrap_text('Fragmentos conservados; la cuadrícula completa se consulta en la opción 7.', width), ''])
        for block in fragments:
            result.append(wrap_text(f"Página {block['pagina']}", width))
            result.extend(wrap_text(line, width) for line in block['texto'].splitlines() if line.strip())
            result.append('')
    if margins:
        result.extend([wrap_text('CABECERAS, PIES Y METADATOS', width), '─' * width])
        for block in margins:
            result.extend([wrap_text(f"Página {block['pagina']}: {_text(block['texto'], vocabulary)}", width), ''])
    return '\n'.join(result).rstrip()
