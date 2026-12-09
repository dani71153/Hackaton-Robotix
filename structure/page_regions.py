"""Partición geométrica de página con referencias exactas al texto fuente."""

from math import isfinite
from statistics import median


def valid_box(box):
    return (isinstance(box, (list, tuple)) and len(box) == 4
            and all(isinstance(value, (int, float)) and isfinite(value) for value in box)
            and box[0] < box[2] and box[1] < box[3])


def overlap(a, b):
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


def _gaps(items, axis):
    intervals = sorted((item['bbox'][axis], item['bbox'][axis + 2]) for item in items)
    end = intervals[0][1]
    for start, stop in intervals[1:]:
        if start > end:
            yield end, start
        end = max(end, stop)


def partition_page(page_data, bounds, separators, obstacles=()):
    """Divide solo por espacios que no atraviesan líneas ni objetos protegidos."""
    items, unpositioned = [], []
    for block_index, block in enumerate(page_data.get('bloques') or []):
        lines = block.get('lineas') or [{'texto': block['texto'], 'bbox': block.get('bbox'),
                                        'inicio_caracter': 0, 'fin_caracter': len(block['texto'])}]
        for line_index, line in enumerate(lines):
            if not line.get('texto', '').strip():
                continue
            fragment = {key: line.get(key) for key in ('texto', 'bbox', 'inicio_caracter', 'fin_caracter')}
            fragment.update({'bloque': block_index, 'linea': line_index})
            if valid_box(fragment['bbox']):
                box = fragment['bbox']
                clipped = [max(box[0], bounds[0]), max(box[1], bounds[1]), min(box[2], bounds[2]), min(box[3], bounds[3])]
                if valid_box(clipped):
                    items.append({'tipo': 'texto', 'bbox': clipped, 'fragmento': fragment})
                else:
                    unpositioned.append(fragment)
            else:
                unpositioned.append(fragment)
    for index, table in enumerate(page_data.get('tablas') or []):
        if valid_box(table.get('bbox')) and table.get('numero_filas', 3) >= 3:
            items.append({'tipo': 'tabla', 'bbox': list(table['bbox']), 'tabla': index})
    for obstacle in obstacles:
        if valid_box(obstacle.get('bbox')):
            items.append(dict(obstacle))
    if not items:
        return [], unpositioned
    heights = [item['bbox'][3] - item['bbox'][1] for item in items if item['tipo'] == 'texto']
    gap_floor = max(8, median(heights) * 0.8) if heights else 10
    leaves = []
    def split(content, rectangle, depth):
        choices = []
        if depth < 16 and len(leaves) < 63:
            for axis in (0, 1):
                size = rectangle[axis + 2] - rectangle[axis]
                for left, right in _gaps(content, axis):
                    cut = (left + right) / 2
                    evidence = [separator['separador_id'] for separator in separators
                                if separator['orientacion'] == ('vertical' if axis == 0 else 'horizontal')
                                and left - 1 <= separator['posicion'] <= right + 1
                                and min(separator['fin'], rectangle[3 - axis]) - max(separator['inicio'], rectangle[1 - axis])
                                >= (rectangle[3 - axis] - rectangle[1 - axis]) * 0.6]
                    if right - left >= gap_floor or evidence:
                        choices.append(((right - left) / max(1, size) + (0.05 if evidence else 0), axis, cut))
        if not choices:
            leaves.append((rectangle, content))
            return
        _, axis, cut = max(choices)
        before = [item for item in content if item['bbox'][axis + 2] <= cut]
        after = [item for item in content if item['bbox'][axis] >= cut]
        if not before or not after or len(before) + len(after) != len(content):
            leaves.append((rectangle, content))
            return
        first, second = list(rectangle), list(rectangle)
        first[axis + 2] = cut
        second[axis] = cut
        split(before, first, depth + 1)
        split(after, second, depth + 1)
    split(items, list(bounds), 0)
    result = []
    for index, (rectangle, content) in enumerate(leaves, 1):
        fragments = sorted((item['fragmento'] for item in content if item['tipo'] == 'texto'),
                           key=lambda fragment: (fragment['bbox'][1], fragment['bbox'][0]))
        kinds = {item['tipo'] for item in content}
        kind = 'texto' if kinds == {'texto'} else 'tabla' if kinds <= {'texto', 'tabla'} else 'mixta' if 'texto' in kinds else 'grafica_sin_clasificar'
        result.append({'region_id': f'R{index:03d}', 'orden': index, 'tipo': kind,
                       'bbox': rectangle, 'fragmentos': fragments,
                       'texto': '\n'.join(fragment['texto'] for fragment in fragments),
                       'tablas': [number for number, table in enumerate(page_data.get('tablas') or [])
                                  if valid_box(table.get('bbox')) and overlap(rectangle, table['bbox']) > 0],
                       'objetos': [{key: item[key] for key in ('tipo', 'bbox', 'objeto_id') if key in item}
                                   for item in content if item['tipo'] not in ('texto', 'tabla')],
                       'estado': 'propuesto'})
    return result, unpositioned
