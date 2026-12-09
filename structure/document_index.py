"""Índice de lectura que cubre apartados y contenido sin encabezado reconocido."""

from collections import defaultdict


_PAGE_ELEMENTS = {'cabecera', 'pie_pagina', 'metadatos', 'titulo'}


def build_document_index(sections, blocks):
    """Las entradas adicionales son agrupaciones de lectura; no crean secciones."""
    by_section = {section['seccion_id']: section for section in sections}
    belonging = defaultdict(list)
    ordered = sorted(blocks, key=lambda block: block['orden'])
    for block in ordered:
        identifier = block['seccion_id']
        visited = set()
        while identifier in by_section and identifier not in visited:
            visited.add(identifier)
            belonging[identifier].append(block)
            identifier = by_section[identifier]['padre_id']
    entries = []
    for section in sections:
        selected = belonging[section['seccion_id']]
        entries.append({'tipo': 'seccion', 'seccion': section, 'titulo': section['titulo_original'],
                        'pagina_inicio': section['pagina_inicio'], 'pagina_fin': section['pagina_fin'],
                        'orden': min((block['orden'] for block in selected), default=float('inf')),
                        'bloque_ids': [block['bloque_id'] for block in selected]})
    first_section = min((block['orden'] for block in ordered if block['seccion_id'] in by_section), default=float('inf'))
    extras = []
    pending = []

    def flush():
        if not pending:
            return
        marginal = all(block['tipo'] in _PAGE_ELEMENTS for block in pending)
        if marginal and pending[0]['orden'] >= first_section:
            extras.extend(pending)
        else:
            page = pending[0]['pagina']
            label = 'título y datos iniciales' if marginal else 'contenido sin encabezado reconocido'
            entries.append({'tipo': 'sin_encabezado', 'titulo': f'Página {page} · {label}',
                            'pagina_inicio': page, 'pagina_fin': page, 'orden': pending[0]['orden'],
                            'bloque_ids': [block['bloque_id'] for block in pending]})
        pending.clear()

    for block in ordered:
        if block['seccion_id'] in by_section:
            flush()
            continue
        if pending and pending[-1]['pagina'] != block['pagina']:
            flush()
        pending.append(block)
    flush()
    entries.sort(key=lambda entry: entry['orden'])
    if extras:
        pages = [block['pagina'] for block in extras]
        entries.append({'tipo': 'elementos_pagina', 'titulo': 'Cabeceras, pies y otros elementos de página',
                        'pagina_inicio': min(pages), 'pagina_fin': max(pages), 'orden': extras[0]['orden'],
                        'bloque_ids': [block['bloque_id'] for block in extras]})
    return entries


def indexed_blocks(entry, blocks):
    identifiers = set(entry['bloque_ids'])
    return sorted((block for block in blocks if block['bloque_id'] in identifiers), key=lambda block: block['orden'])
