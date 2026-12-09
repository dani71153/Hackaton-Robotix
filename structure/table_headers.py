"""Árbol de encabezados espaciales, con columnas hoja y medidas separadas."""

from collections import Counter
from copy import deepcopy
import re
from statistics import median


_MEASURE = re.compile(r'^(?:%|(?:no\.?|number|número|numero)\s+(?:of\s+)?(?:patients|participants|subjects|pacientes|participantes|sujetos)\s*\(\s*%\s*\)|number\s*\(\s*percent\s*\))$', re.I)


def _plain(text):
    return ' '.join(text.split())


def _characters(text):
    return Counter(character for character in text if not character.isspace())


def _anchor(box, bounds):
    overlaps = [max(0, min(box[2], right) - max(box[0], left)) for left, right in bounds]
    best = max(range(len(bounds)), key=overlaps.__getitem__)
    return best + 1 if overlaps[best] >= (box[2] - box[0]) * 0.8 else None


def _nodes(fragments, bounds):
    """Junta únicamente líneas contiguas del mismo rótulo multilínea."""
    nodes = []
    for fragment in sorted(fragments, key=lambda item: (item['bbox'][1], item['bbox'][0])):
        box = fragment['bbox']
        height = box[3] - box[1]
        anchor = _anchor(box, bounds)
        matches = []
        for node in nodes:
            previous = node['fragmentos'][-1]['bbox']
            gap = box[1] - previous[3]
            aligned = (abs(box[0] - previous[0]) <= 2 or abs(box[2] - previous[2]) <= 2
                       or abs((box[0] + box[2]) - (previous[0] + previous[2])) / 2 <= max(3, height * 0.7))
            compatible = anchor is None or node['ancla'] is None or anchor == node['ancla']
            if -1 <= gap <= max(1, height * 0.35) and aligned and compatible:
                matches.append((abs(gap), node['id'], node))
        matches.sort(key=lambda item: (item[0], item[1]))
        if matches and (len(matches) == 1 or matches[1][0] - matches[0][0] > 1):
            node = matches[0][2]
            node['fragmentos'].append(fragment)
            node['texto'] = _plain(' '.join(item['texto'] for item in node['fragmentos']))
            node['bbox'] = [min(node['bbox'][0], box[0]), min(node['bbox'][1], box[1]),
                            max(node['bbox'][2], box[2]), max(node['bbox'][3], box[3])]
            node['ancla'] = _anchor(node['bbox'], bounds)
        else:
            nodes.append({'id': len(nodes), 'texto': _plain(fragment['texto']), 'bbox': list(box),
                          'ancla': anchor, 'fragmentos': [fragment], 'columnas': [], 'hijos': []})
    return nodes


def _levels(nodes):
    levels = []
    for node in sorted(nodes, key=lambda item: (-item['bbox'][3], item['bbox'][0])):
        if levels and abs(node['bbox'][3] - median(item['bbox'][3] for item in levels[-1])) <= 2:
            levels[-1].append(node)
        else:
            levels.append([node])
    return levels


def _center(node, bounds):
    if node['columnas']:
        return (bounds[node['columnas'][0] - 1][0] + bounds[node['columnas'][-1] - 1][1]) / 2
    return (node['bbox'][0] + node['bbox'][2]) / 2


def resolve_headers(rows, header_rows, bounds, fragments):
    """Devuelve una propuesta solo si cada columna tiene una ruta inequívoca."""
    if not header_rows or not bounds or len(bounds) < 2:
        return None
    selected = [deepcopy(item) for item in fragments if item['fila'] in header_rows]
    if not selected or len({item['id'] for item in selected}) != len(selected):
        return None
    original = '\n'.join(str(cell) for index in header_rows for cell in rows[index - 1] if cell is not None)
    if _characters(original) != _characters('\n'.join(item['texto'] for item in selected)):
        return None
    nodes = _nodes(selected, bounds)
    if not nodes:
        return None
    bottom = max(item['bbox'][3] for item in nodes)
    measures = [node for node in nodes if _MEASURE.fullmatch(node['texto']) and bottom - node['bbox'][3] <= 2]
    nodes = [node for node in nodes if node not in measures]
    if not nodes:
        return None
    roots = []
    for level in _levels(nodes):
        candidates = {}
        for parent in level:
            height = median(item['bbox'][3] - item['bbox'][1] for item in parent['fragmentos'])
            children = [child for child in roots if -1 <= child['bbox'][1] - parent['bbox'][3] <= max(24, height * 3)]
            # Una etiqueta de una columna independiente no absorbe grupos vecinos.
            if parent['ancla'] is not None and not any(parent['ancla'] in child['columnas'] for child in children):
                children = []
            candidates[parent['id']] = children
        assignments = {parent['id']: [] for parent in level}
        for child in roots:
            matches = sorted((abs(_center(child, bounds) - (parent['bbox'][0] + parent['bbox'][2]) / 2), parent['id'])
                             for parent in level if child in candidates[parent['id']])
            if matches and (len(matches) == 1 or matches[1][0] - matches[0][0] > 1):
                assignments[matches[0][1]].append(child)
        adopted = set()
        for parent in level:
            children = sorted(assignments[parent['id']], key=lambda child: child['columnas'][0])
            covered = [column for child in children for column in child['columnas']]
            continuous = covered and covered == list(range(covered[0], covered[-1] + 1))
            center = (parent['bbox'][0] + parent['bbox'][2]) / 2
            centered = False
            if continuous:
                projected_center = (bounds[covered[0] - 1][0] + bounds[covered[-1] - 1][1]) / 2
                tolerance = max(3, median(bounds[column - 1][1] - bounds[column - 1][0] for column in covered) * 0.2)
                centered = abs(center - projected_center) <= tolerance
            if (len(children) > 1 and continuous
                    and centered):
                parent['columnas'], parent['hijos'] = covered, children
                adopted.update(child['id'] for child in children)
            elif parent['ancla'] is not None:
                parent['columnas'] = [parent['ancla']]
            else:
                return None
        roots = [child for child in roots if child['id'] not in adopted] + level
    roots.sort(key=lambda node: node['columnas'][0])
    labels = []
    for column in range(1, len(bounds) + 1):
        matches = [root for root in roots if column in root['columnas']]
        path = []
        while len(matches) == 1:
            node = matches[0]
            path.append(node)
            if not node['hijos']:
                break
            matches = [child for child in node['hijos'] if column in child['columnas']]
        if len(matches) != 1 or not path or path[-1]['columnas'] != [column]:
            return None
        parts = [node['texto'] for node in path]
        labels.append({'columna': column, 'texto': ' / '.join(parts), 'ruta': parts,
                       'celdas': [{'fila': index, 'columna': column, 'capa': 'encabezado_posicional'} for index in header_rows],
                       'fragmentos': [fragment for node in path for fragment in node['fragmentos']], 'medidas': []})
    groups = []
    def visit(node, level=1):
        if node['hijos']:
            groups.append({'texto': node['texto'], 'columnas': list(node['columnas']), 'nivel': level,
                           'fragmento': node['fragmentos'][0], 'fragmentos': node['fragmentos']})
            for child in node['hijos']:
                visit(child, level + 1)
    for root in roots:
        visit(root)
    measure_details = []
    for measure in measures:
        center = (measure['bbox'][0] + measure['bbox'][2]) / 2
        matches = sorted((abs(center - _center(root, bounds)), root['id'], root) for root in roots)
        if not matches or len(matches) > 1 and matches[1][0] - matches[0][0] <= 1:
            return None
        root = matches[0][2]
        left, right = bounds[root['columnas'][0] - 1][0], bounds[root['columnas'][-1] - 1][1]
        if not left <= center <= right:
            return None
        item = {'texto': measure['texto'], 'columnas': list(root['columnas']), 'bbox': measure['bbox'],
                'fragmentos': measure['fragmentos'], 'estado': 'propuesto'}
        measure_details.append(item)
        for column in root['columnas']:
            labels[column - 1]['medidas'].append(item)
    return {'estado': 'propuesto', 'filas': list(header_rows), 'columnas': labels,
            'grupos': groups, 'arbol': roots, 'medidas': measure_details}
