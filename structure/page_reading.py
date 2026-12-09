"""Orden de lectura por regiones, sin perder offsets de los bloques del PDF."""

from collections import Counter
from statistics import median
import re

from .document_layout import order_blocks
from .heading_rules import ALIASES, section_key


PAGE_READING_VERSION = '1.1'


def _union(boxes):
    return [min(box[0] for box in boxes), min(box[1] for box in boxes),
            max(box[2] for box in boxes), max(box[3] for box in boxes)]


def _roles(page, regions):
    sources = page.get('bloques') or []
    layout = page['maquetacion']
    bounds = layout['bbox']
    height, width = bounds[3] - bounds[1], bounds[2] - bounds[0]
    sizes = Counter()
    for source in sources:
        for line in source.get('lineas') or []:
            if line.get('tamano', 0) > 0:
                sizes[round(line['tamano'], 1)] += len(line['texto'])
    body_size = sizes.most_common(1)[0][0] if sizes else 10
    details = {}
    for region in regions:
        fragments = region['fragmentos']
        if not fragments:
            details[region['region_id']] = {'rol': 'grafica_sin_clasificar'}
            continue
        lines = [sources[f['bloque']]['lineas'][f['linea']] for f in fragments]
        box = _union([f['bbox'] for f in fragments if f.get('bbox')])
        fonts = [line.get('tamano', body_size) for line in lines]
        details[region['region_id']] = {'rol': 'texto', 'bbox': box, 'fuente_mediana': median(fonts),
                                        'fuente_maxima': max(fonts), 'texto': ' '.join(f['texto'] for f in fragments)}
    title_bottom = max((line['bbox'][3] for source in sources for line in source.get('lineas', [])
                        if line.get('bbox') and line['bbox'][1] < height * 0.45
                        and len(re.sub(r'\W|\d', '', line['texto'])) >= 3
                        and line.get('tamano', 0) >= max(12, body_size * 1.4)), default=None)
    for region in regions:
        item = details[region['region_id']]
        if 'bbox' not in item:
            continue
        box = item['bbox']
        text = item['texto']
        if box[3] <= height * 0.06:
            item['rol'] = 'cabecera'
        elif box[1] >= height * 0.94:
            item['rol'] = 'pie_pagina'
        elif (box[0] >= width * 0.9 or box[2] <= width * 0.1) and box[2] - box[0] < 25:
            item['rol'] = 'margen_lateral'
        elif page.get('pagina', 1) == 1 and title_bottom and box[3] < title_bottom and item['fuente_maxima'] < body_size * 1.2:
            item['rol'] = 'etiqueta_editorial'
        elif (box[1] > height * 0.7 and item['fuente_mediana'] < body_size * 0.9
              and any(s['orientacion'] == 'horizontal' and 0 <= box[1] - s['posicion'] <= 25
                      and s['fin'] - s['inicio'] >= (box[2] - box[0]) * 0.6 for s in layout['separadores'])):
            item['rol'] = 'nota_pagina'
        elif page.get('pagina', 1) == 1 and title_bottom and title_bottom <= box[1] < height * 0.45:
            words = re.findall(r'[^\W\d_]+', text, re.UNICODE)
            names = sum(word[0].isupper() for word in words)
            if len(words) >= 4 and text.count(',') >= 2 and names / len(words) >= 0.65:
                item['rol'] = 'autores'
        if region.get('tipo') in ('mixta', 'grafica_sin_clasificar'):
            item['rol'] = 'grafica_con_texto' if region['fragmentos'] else 'grafica_sin_clasificar'
    return {key: value['rol'] for key, value in details.items()}, {'titulo_fin': title_bottom, 'tamano_base': body_size, 'alto': height}


def _order_inline_headings(chunks, sources):
    """Un rótulo al inicio del renglón precede a su texto aunque varíe su bbox."""
    groups = []
    index = 0
    while index < len(chunks):
        first = chunks[index]
        members = [first]
        if index + 1 < len(chunks) and len(first['lineas']) == 1:
            following = chunks[index + 1]
            source = sources[first['bloque']]
            label = source['lineas'][first['lineas'][0]]
            if following['bloque'] == first['bloque'] and section_key(label['texto']) in ALIASES:
                line = source['lineas'][following['lineas'][0]]
                a, b = label.get('bbox'), line.get('bbox')
                if a and b:
                    height = min(a[3] - a[1], b[3] - b[1])
                    overlap = min(a[3], b[3]) - max(a[1], b[1])
                    gap = source['texto'][first['fin_caracter']:following['inicio_caracter']]
                    if (first['fin_caracter'] <= following['inicio_caracter'] and not gap.strip()
                            and height > 0 and overlap >= height * 0.7
                            and 0 <= b[0] - a[2] <= max(height, label.get('tamano', 0)) * 2):
                        members.append(following)
                        index += 1
        boxes = [chunk['bbox'] for chunk in members if chunk.get('bbox')]
        groups.append({'bbox': _union(boxes) if boxes else None, 'miembros': members})
        index += 1
    ordered = order_blocks([group for group in groups if group['bbox']])
    ordered.extend(group for group in groups if not group['bbox'])
    return [chunk for group in ordered for chunk in group['miembros']]


def reading_chunks(page):
    """Acepta el mapa solo si todas las líneas y caracteres tienen cobertura."""
    layout = page.get('maquetacion') or {}
    regions = layout.get('regiones') or []
    sources = page.get('bloques') or []
    if not regions or not sources or not all(source.get('lineas') for source in sources):
        return None
    if (len({region.get('region_id') for region in regions}) != len(regions)
            or any(not isinstance(region.get('orden'), int) for region in regions)):
        return None
    expected = {(bi, li) for bi, block in enumerate(sources) for li, line in enumerate(block['lineas']) if line['texto'].strip()}
    supplied = [(f.get('bloque'), f.get('linea')) for region in regions for f in region.get('fragmentos', [])]
    supplied += [(f.get('bloque'), f.get('linea')) for f in layout.get('fragmentos_sin_posicion', [])]
    if Counter(supplied) != Counter({key: 1 for key in expected}):
        return None
    roles, context = _roles(page, regions)
    chunks = []
    regions = sorted(regions, key=lambda region: region['orden'])
    for region in [*regions, {'region_id': None, 'orden': len(regions) + 1, 'fragmentos': layout.get('fragmentos_sin_posicion', [])}]:
        regional = []
        for fragment in sorted(region['fragmentos'], key=lambda fragment: (
                fragment['bloque'], sources[fragment['bloque']]['lineas'][fragment['linea']].get('inicio_caracter') or 0)):
            block_index, line_index = fragment['bloque'], fragment['linea']
            source = sources[block_index]
            line = source['lineas'][line_index]
            start, end = line.get('inicio_caracter'), line.get('fin_caracter')
            if (not isinstance(start, int) or not isinstance(end, int) or not 0 <= start < end <= len(source['texto'])
                    or fragment.get('inicio_caracter') != start or fragment.get('fin_caracter') != end
                    or fragment.get('texto') != line['texto']):
                return None
            previous = regional[-1] if regional else None
            previous_line = source['lineas'][previous['lineas'][-1]] if previous and previous['bloque'] == block_index else None
            sizes = (previous_line.get('tamano', 0), line.get('tamano', 0)) if previous_line else (0, 0)
            compatible_type = not all(sizes) or max(sizes) <= min(sizes) * 1.35
            a, b = previous_line.get('bbox') if previous_line else None, line.get('bbox')
            compatible_position = True
            if a and b:
                horizontal = min(a[2], b[2]) - max(a[0], b[0])
                compatible_position = (horizontal >= min(a[2] - a[0], b[2] - b[0]) * 0.15
                                       and b[1] >= a[1] - 2)
            if (previous and previous['bloque'] == block_index and previous['region_id'] == region['region_id']
                    and compatible_type and compatible_position and previous['fin_caracter'] <= start
                    and not source['texto'][previous['fin_caracter']:start].strip()):
                previous['fin_caracter'] = end
                previous['lineas'].append(line_index)
            else:
                regional.append({'bloque': block_index, 'inicio_caracter': start, 'fin_caracter': end,
                               'lineas': [line_index], 'region_id': region['region_id'], 'orden_region': region['orden'],
                               'rol_region': roles.get(region['region_id'], 'sin_posicion')})
        for chunk in regional:
            source = sources[chunk['bloque']]
            boxes = [source['lineas'][index].get('bbox') for index in chunk['lineas'] if source['lineas'][index].get('bbox')]
            chunk['bbox'] = _union(boxes) if boxes else None
            text = source['texto'][chunk['inicio_caracter']:chunk['fin_caracter']]
            words = re.findall(r'[^\W\d_]+', text, re.UNICODE)
            if (page.get('pagina', 1) == 1 and context['titulo_fin'] and chunk['bbox']
                    and context['titulo_fin'] <= chunk['bbox'][1] < context['alto'] * 0.45
                    and len(words) >= 4 and text.count(',') >= 2
                    and sum(word[0].isupper() for word in words) / len(words) >= 0.65):
                chunk['rol_region'] = 'autores'
        chunks.extend(_order_inline_headings(regional, sources))
    for block_index, source in enumerate(sources):
        intervals = sorted((c['inicio_caracter'], c['fin_caracter']) for c in chunks if c['bloque'] == block_index)
        cursor = 0
        for start, end in intervals:
            if start < cursor or source['texto'][cursor:start].strip():
                return None
            cursor = end
        if source['texto'][cursor:].strip():
            return None
    return chunks


def text_blocks(page, chunks):
    blocks = []
    for chunk in chunks:
        source = page['bloques'][chunk['bloque']]
        boxes = [source['lineas'][index]['bbox'] for index in chunk['lineas'] if source['lineas'][index].get('bbox')]
        blocks.append({'texto': source['texto'][chunk['inicio_caracter']:chunk['fin_caracter']],
                       'bbox': _union(boxes) if boxes else None,
                       'tamano_fuente': max((source['lineas'][index].get('tamano', 0) for index in chunk['lineas']), default=0), **chunk})
    return blocks


def is_drop_cap(first, following):
    a, b = first.get('bbox'), following.get('bbox')
    initial, text = first['texto'].strip(), following['texto'].lstrip()
    first_size, next_size = first.get('tamano_fuente'), following.get('tamano_fuente')
    distinctive = not (first_size and next_size) or first_size >= next_size * 1.5
    return (distinctive and len(initial) == 1 and initial.isalpha() and text[:1].islower() and a and b
            and a[0] - 2 <= b[0] <= a[2] + 10 and min(a[3], b[3]) > max(a[1], b[1]))


def ordered_page_text(page, chunks):
    ordered = text_blocks(page, chunks)
    parts = []
    index = 0
    while index < len(ordered):
        block = ordered[index]
        text = block['texto'].strip('\r\n')
        if index + 1 < len(ordered) and block['region_id'] == ordered[index + 1]['region_id'] and is_drop_cap(block, ordered[index + 1]):
            text = text.strip() + ordered[index + 1]['texto'].lstrip().rstrip('\r\n')
            index += 1
        parts.append(text)
        index += 1
    return '\n\n'.join(parts)


def apply_region_reading(page):
    chunks = reading_chunks(page)
    if chunks is None:
        return None
    page.setdefault('texto_original', page.get('texto', ''))
    page['lectura'] = {'version': PAGE_READING_VERSION,
                       'criterio': 'orden por regiones con cobertura verificada', 'fragmentos': chunks}
    page['texto'] = ordered_page_text(page, chunks)
    for region in page['maquetacion']['regiones']:
        selected = [chunk for chunk in chunks if chunk['region_id'] == region['region_id']]
        region.setdefault('texto_original', region['texto'])
        region['texto'] = ordered_page_text(page, selected)
        region['roles_lectura'] = sorted({chunk['rol_region'] for chunk in selected})
    return page['lectura']
