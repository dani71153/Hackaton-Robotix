"""Respaldo para separar encabezados y contexto mezclados en una fila física."""

from collections import Counter
from copy import deepcopy
import json
from statistics import median

from .table_grid import line_bands
from .table_headers import resolve_headers


def _plain(text):
    return ' '.join(text.split())


def _characters(text):
    return Counter(character for character in text if not character.isspace())


def _first_column(fragment, bounds):
    box = fragment['bbox']
    left, right = bounds[0]
    overlap = max(0, min(box[2], right) - max(box[0], left))
    return overlap >= (box[2] - box[0]) * 0.8


def _typography(table):
    payload = json.loads(table.get('fuente_json') or '{}')
    result = []
    for page_index, page in enumerate((payload.get('datos') or {}).get('paginas', [])):
        if page.get('pagina') != table.get('pagina'):
            continue
        for block_index, block in enumerate(page.get('bloques') or []):
            for line in block.get('lineas') or []:
                if line.get('bbox') and line.get('texto', '').strip():
                    result.append({**line, 'origen': f'datos.paginas[{page_index}].bloques[{block_index}]'})
    return result


def _with_typography(fragments, table):
    lines = _typography(table)
    enriched = deepcopy(fragments)
    for fragment in enriched:
        matches = [line for line in lines if _plain(line['texto']) == _plain(fragment['texto'])
                   and max(abs(a - b) for a, b in zip(line['bbox'], fragment['bbox'])) <= 2]
        if matches and len({line.get('negrita') for line in matches}) == 1:
            line = matches[0]
            fragment['negrita'] = line.get('negrita')
            fragment['evidencia_tipografica'] = {key: line.get(key) for key in (
                'origen', 'inicio_caracter', 'fin_caracter', 'bbox', 'negrita', 'tamano'
            )}
    return enriched


def split_header_body(table, rows, prefix_rows, bounds, fragments, first_data):
    """Solo propone un corte si el sufijo tiene contexto y sangría verificables."""
    if not prefix_rows or not bounds or first_data is None:
        return None
    source = [fragment for fragment in fragments if fragment['fila'] in prefix_rows]
    if not source or len({item['id'] for item in fragments}) != len(fragments):
        return None
    original = '\n'.join(str(cell) for row in prefix_rows for cell in rows[row - 1] if cell is not None)
    if _characters(original) != _characters('\n'.join(fragment['texto'] for fragment in source)):
        return None
    enriched = _with_typography(fragments, table)
    prefix = [fragment for fragment in enriched if fragment['fila'] in prefix_rows]
    data_labels = [fragment for fragment in enriched if fragment['fila'] == first_data and _first_column(fragment, bounds)]
    if not data_labels:
        return None
    measure_left = min(fragment['bbox'][0] for fragment in data_labels)
    height = median(fragment['bbox'][3] - fragment['bbox'][1] for fragment in data_labels)
    choices = []
    selected = []
    for band in line_bands(prefix):
        selected.extend(band)
        selected_ids = {fragment['id'] for fragment in selected}
        suffix = [fragment for fragment in prefix if fragment['id'] not in selected_ids]
        if (not suffix or not all(_first_column(fragment, bounds) for fragment in suffix)
                or not any(fragment.get('negrita') is True for fragment in suffix)
                or not any(fragment.get('negrita') is False for fragment in suffix)
                or not all(measure_left - fragment['bbox'][0] >= max(2, height * 0.35) for fragment in suffix)):
            continue
        temporary = deepcopy(rows)
        header_rows = sorted({fragment['fila'] for fragment in selected})
        for row in header_rows:
            temporary[row - 1] = ['\n'.join(fragment['texto'] for fragment in selected if fragment['fila'] == row)] + [None] * (len(bounds) - 1)
        headers = resolve_headers(temporary, header_rows, bounds, selected)
        if headers:
            cut = max(fragment['bbox'][3] for fragment in selected)
            headers.update({'estrategia': 'corte_visual_respaldo', 'limite_y': cut,
                            'fragmentos_encabezado': sorted(selected_ids),
                            'filas_mixtas': sorted(set(header_rows) & {fragment['fila'] for fragment in suffix})})
            choices.append((headers, selected_ids, cut))
    if not choices:
        return None
    headers, header_ids, cut = choices[-1]
    body = [fragment for fragment in enriched if fragment['bbox'][1] >= cut - 1 and fragment['id'] not in header_ids]
    body_ids = {fragment['id'] for fragment in body}
    original_body = '\n'.join(str(cell) for row in range(min(prefix_rows), len(rows) + 1)
                              for cell in rows[row - 1] if cell is not None)
    if _characters(original_body) != _characters('\n'.join(fragment['texto'] for fragment in enriched
                                                         if fragment['id'] in header_ids or fragment['id'] in body_ids)):
        return None
    contexts, records, view = [], [], []
    group = variable = None
    seen_rows = set()
    for band in line_bands(body):
        left = [fragment for fragment in band if _first_column(fragment, bounds)]
        if not left:
            # Fragmentos sueltos sin rótulo de medida no se asignan por suposición.
            return None
        only_left = len(left) == len(band)
        left_edge = min(fragment['bbox'][0] for fragment in left)
        is_context = only_left and measure_left - left_edge >= max(2, height * 0.35)
        if is_context:
            styles = {fragment.get('negrita') for fragment in left}
            if styles not in ({True}, {False}):
                return None
            kind = 'grupo' if all(fragment['negrita'] for fragment in left) else 'variable'
            if kind == 'variable' and group is None:
                return None
            text = _plain(' '.join(fragment['texto'] for fragment in sorted(left, key=lambda item: item['bbox'][0])))
            source_row = left[0]['fila']
            if any(fragment['fila'] != source_row for fragment in left):
                return None
            previous = contexts[-1] if contexts else None
            if (previous and previous['tipo'] == kind and previous['fila_fuente'] == source_row
                    and -1 <= min(fragment['bbox'][1] for fragment in left) - previous['bbox'][3] <= height * 0.35):
                previous['texto'] += ' ' + text
                previous['fragmentos'].extend(left)
                previous['bbox'] = [
                    min(fragment['bbox'][0] for fragment in previous['fragmentos']),
                    min(fragment['bbox'][1] for fragment in previous['fragmentos']),
                    max(fragment['bbox'][2] for fragment in previous['fragmentos']),
                    max(fragment['bbox'][3] for fragment in previous['fragmentos']),
                ]
                continue
            item = {'contexto_id': len(contexts) + 1, 'tipo': kind, 'texto': text, 'fila_fuente': source_row,
                    'padre_id': group['contexto_id'] if kind == 'variable' and group else None,
                    'bbox': [min(fragment['bbox'][0] for fragment in left), min(fragment['bbox'][1] for fragment in left),
                             max(fragment['bbox'][2] for fragment in left), max(fragment['bbox'][3] for fragment in left)],
                    'fragmentos': left, 'estado': 'propuesto'}
            contexts.append(item)
            view.append({'tipo': kind, 'contexto_id': item['contexto_id']})
            if kind == 'grupo':
                group, variable = item, None
            else:
                variable = item
            continue
        row = left[0]['fila']
        if (group is None or variable is None or row in seen_rows
                or any(fragment['fila'] != row for fragment in band) or row < first_data):
            return None
        seen_rows.add(row)
        record = {'fila_fuente': row, 'grupo_id': group['contexto_id'] if group else None,
                  'variable_id': variable['contexto_id'] if variable else None,
                  'medida': rows[row - 1][0], 'valores': list(rows[row - 1][1:]), 'fragmentos': band,
                  'estado': 'propuesto'}
        records.append(record)
        view.append({'tipo': 'dato', 'registro': len(records) - 1})
    if not records:
        return None
    return {'encabezados': headers, 'estrategia': 'corte_visual_respaldo', 'limite_y': cut,
            'filas_mixtas': headers['filas_mixtas'], 'contextos': contexts, 'registros': records,
            'vista': view, 'cobertura_verificada': True}
