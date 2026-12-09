"""Separadores visibles, inventario de imágenes y regiones de una página PDF."""

from structure.page_regions import overlap, partition_page


PAGE_LAYOUT_VERSION = '1.0'


def _line(box, thickness=0.5):
    left, top, right, bottom = box
    width, height = right - left, bottom - top
    if max(width, height) < 30 or min(width, height) > 2:
        return None
    if width >= height:
        return {'orientacion': 'horizontal', 'posicion': (top + bottom) / 2,
                'inicio': left, 'fin': right, 'grosor': max(height, thickness)}
    return {'orientacion': 'vertical', 'posicion': (left + right) / 2,
            'inicio': top, 'fin': bottom, 'grosor': max(width, thickness)}


def _mask_trace(page, info, cache):
    import pymupdf
    width, height, xref = info['width'], info['height'], info.get('xref', 0)
    if not xref or min(width, height) < 1 or max(width, height) / min(width, height) < 10:
        return None
    if xref not in cache:
        cache[xref] = None
        if width * height <= 2_000_000:
            pix = pymupdf.Pixmap(page.parent, xref)
            # Las máscaras expresan cobertura; en imágenes normales se busca
            # un trazo oscuro compacto sobre fondo claro.
            if pix.colorspace is None and pix.n == 1 or pix.colorspace is not None and pix.colorspace.n in (1, 3):
                samples = pix.samples
                left, top, right, bottom, count = width, height, -1, -1, 0
                for y in range(height):
                    row = samples[y * pix.stride:(y + 1) * pix.stride]
                    if pix.colorspace is None:
                        active = [x for x, value in enumerate(row[:width]) if value > 127]
                    else:
                        channels = pix.colorspace.n
                        active = [x for x in range(width) if max(row[x * pix.n:x * pix.n + channels]) < 224
                                  and (not pix.alpha or row[x * pix.n + channels] > 127)]
                    if active:
                        left, right = min(left, active[0]), max(right, active[-1])
                        top, bottom, count = min(top, y), y, count + len(active)
                if count and count / ((right - left + 1) * (bottom - top + 1)) >= 0.9:
                    cache[xref] = [left / width, top / height, (right + 1) / width, (bottom + 1) / height]
    normalized = cache[xref]
    if normalized is None:
        return None
    transformed = list(pymupdf.Rect(normalized) * pymupdf.Matrix(info['transform']))
    trace = _line(transformed)
    return {**trace, 'bbox_trazo': transformed} if trace else None


def _visible_runs(page, trace):
    """Comprueba el trazo renderizado: respeta recortes y objetos que lo tapan."""
    import pymupdf
    vertical = trace['orientacion'] == 'vertical'
    center, start, end = trace['posicion'], trace['inicio'], trace['fin']
    if trace.get('grosor', 0) > 2:
        return []
    box = [center - 0.4, start, center + 0.4, end] if vertical else [start, center - 0.4, end, center + 0.4]
    rect = pymupdf.Rect(box) & page.rect
    if rect.is_empty:
        return []
    pix = page.get_pixmap(clip=rect, dpi=144, colorspace=pymupdf.csGRAY, annots=False)
    samples, flags = pix.samples, []
    length = pix.height if vertical else pix.width
    for index in range(length):
        values = (samples[index * pix.stride:index * pix.stride + pix.width] if vertical
                  else bytes(samples[row * pix.stride + index] for row in range(pix.height)))
        flags.append(min(values, default=255) < 240)
    runs, first, last = [], None, None
    for index, active in enumerate([*flags, False, False, False, False, False]):
        if active:
            if first is None:
                first = index
            last = index
        elif first is not None and index - last > 3:
            offset = pix.y if vertical else pix.x
            begin, finish = (offset + first) / 2, (offset + last + 1) / 2
            if finish - begin >= 30:
                runs.append({**trace, 'inicio': begin, 'fin': finish})
            first = last = None
    return runs


def _vector_geometry(page):
    """Protege las gráficas y deja las líneas aisladas como candidatas."""
    paths = page.get_drawings()
    visible = [path for path in paths if any(color is not None and min(color) < 0.94
                                           for color in (path.get('color'), path.get('fill')))]
    obstacles = []
    if len(visible) > 5000:
        return [], [{'tipo': 'grafico_vectorial', 'objeto_id': 'V_COMPLEJO', 'bbox': list(page.rect)}], [
            'Demasiados trazos vectoriales para separar con seguridad; se conserva su región completa.']
    clusters = page.cluster_drawings(drawings=visible)
    rich, ticks = [], []
    for path in visible:
        filled = path.get('fill') is not None and min(path['fill']) < 0.94
        for item in path['items']:
            if item[0] == 'c':
                rich.append(list(path['rect']))
            elif item[0] == 're' and filled and item[1].width > 3 and item[1].height > 3:
                rich.append(list(item[1]))
            elif item[0] == 'l':
                a, b = item[1:3]
                box = [min(a.x, b.x) - 1, min(a.y, b.y) - 1, max(a.x, b.x) + 1, max(a.y, b.y) + 1]
                if abs(a.x - b.x) > 2 and abs(a.y - b.y) > 2:
                    rich.append(box)
                elif max(abs(a.x - b.x), abs(a.y - b.y)) < 20:
                    ticks.append(box)
    for index, box in enumerate(clusters):
        if (box.width >= 20 and box.height >= 20
                and (any(overlap(list(box), item) for item in rich)
                     or sum(bool(overlap(list(box), item)) for item in ticks) >= 3)):
            obstacles.append({'tipo': 'grafico_vectorial', 'objeto_id': f'V{index + 1:03d}', 'bbox': list(box)})
    traces = []
    for index, path in enumerate(visible):
        if path.get('width', 0) is not None and path.get('width', 0) > 2:
            continue
        for item in path['items']:
            if item[0] == 'l':
                a, b = item[1:3]
                box = [min(a.x, b.x), min(a.y, b.y), max(a.x, b.x), max(a.y, b.y)]
            elif item[0] == 're':
                box = list(item[1])
            else:
                continue
            trace = _line(box, path.get('width') or 0.5)
            if trace:
                traces.append({**trace, 'origen': 'vector', 'objeto_id': f'D{index + 1:04d}'})
    return traces, obstacles, []


def analyze_page_layout(page, page_data, images, cache=None):
    """Añade propuestas de maquetación sin modificar los bloques ni las tablas."""
    cache = cache if cache is not None else {}
    rotation = page.rotation
    try:
        if rotation:
            page.set_rotation(0)
        traces, obstacles, incidents = _vector_geometry(page)
        image_objects, separators = [], []
        protected = [table['bbox'] for table in page_data.get('tablas', []) if table.get('numero_filas', 3) >= 3] + [item['bbox'] for item in obstacles]
        for number, info in enumerate(images, 1):
            identifier = f'I{number:03d}'
            record = {'objeto_id': identifier, 'bbox': list(info['bbox']), 'ancho_px': info['width'],
                      'alto_px': info['height'], 'xref': info.get('xref', 0),
                      'digest': info['digest'].hex() if info.get('digest') else None,
                      'clasificacion': 'sin_clasificar'}
            trace = _mask_trace(page, info, cache)
            if trace:
                traces.append({**trace, 'origen': 'imagen', 'objeto_id': identifier})
            image_objects.append(record)
        for trace in traces:
            position, begin, end = trace['posicion'], trace['inicio'], trace['fin']
            axis = 0 if trace['orientacion'] == 'vertical' else 1
            # Una línea que pertenece a una tabla o gráfica no divide la página.
            if any(box[axis] - 1 <= position <= box[axis + 2] + 1
                   and min(end, box[3 - axis]) - max(begin, box[1 - axis]) >= (end - begin) * 0.7
                   for box in protected):
                continue
            visible_runs = _visible_runs(page, trace)
            if trace['origen'] == 'imagen' and not visible_runs:
                next(record for record in image_objects if record['objeto_id'] == trace['objeto_id'])['clasificacion'] = 'separador_no_visible'
            for visible in visible_runs:
                if not any(old['orientacion'] == visible['orientacion'] and abs(old['posicion'] - visible['posicion']) < 1
                           and abs(old['inicio'] - visible['inicio']) < 2 and abs(old['fin'] - visible['fin']) < 2 for old in separators):
                    separators.append({**visible, 'separador_id': f'S{len(separators) + 1:03d}', 'estado': 'propuesto'})
                if trace['origen'] == 'imagen':
                    next(record for record in image_objects if record['objeto_id'] == trace['objeto_id'])['clasificacion'] = 'separador'
        for record in image_objects:
            if record['clasificacion'] == 'sin_clasificar':
                obstacles.append({'tipo': 'imagen_sin_clasificar', 'objeto_id': record['objeto_id'], 'bbox': record['bbox']})
        regions, unpositioned = partition_page(page_data, list(page.rect), separators, obstacles)
        return {'version': PAGE_LAYOUT_VERSION, 'estado': 'propuesto', 'bbox': list(page.rect),
                'coordenadas': 'puntos PDF sin rotación; origen superior izquierdo',
                'imagenes': {'apariciones': len(images), 'recursos_unicos': len({record['digest'] or record['objeto_id'] for record in image_objects}),
                             'separadores': sum(record['clasificacion'].startswith('separador') for record in image_objects),
                             'separadores_no_visibles': sum(record['clasificacion'] == 'separador_no_visible' for record in image_objects),
                             'sin_clasificar': sum(record['clasificacion'] == 'sin_clasificar' for record in image_objects)},
                'objetos_imagen': image_objects, 'separadores': separators, 'regiones': regions,
                'fragmentos_sin_posicion': unpositioned, 'incidencias': incidents,
                'criterio': 'Regiones geométricas propuestas mediante espacios y separadores visibles; las gráficas y tablas se conservan como unidades.'}
    finally:
        if rotation:
            page.set_rotation(rotation)
