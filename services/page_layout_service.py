"""Consulta y exportación del mapa de página, sin modificar la extracción."""

import json
from copy import deepcopy
from pathlib import Path

from extractors.dispatcher import file_hash
from extractors.pdf_page_layout import PAGE_LAYOUT_VERSION, analyze_page_layout
from structure.paper_structure import extraction_fingerprint
from structure.page_reading import PAGE_READING_VERSION, apply_region_reading


def _source(document, payload):
    path = Path(document['ruta'])
    if not path.is_file() or file_hash(path) != payload.get('sha256'):
        raise ValueError('El PDF falta o cambió desde la extracción; actualízalo con la opción 4 antes de calcular o dibujar regiones.')
    return path


def get_page_layout(document, payload, page):
    saved = page.get('maquetacion')
    if saved and saved.get('version') == PAGE_LAYOUT_VERSION:
        if (page.get('lectura') or {}).get('version') == PAGE_READING_VERSION:
            return saved
        working = deepcopy(page)
        apply_region_reading(working)
        return working['maquetacion']
    import pymupdf
    path = _source(document, payload)
    with pymupdf.open(path) as pdf:
        original = pdf[page['pagina'] - 1]
        layout = analyze_page_layout(original, page, original.get_image_info(hashes=True, xrefs=True))
        working = deepcopy(page)
        working['maquetacion'] = layout
        apply_region_reading(working)
        layout = working['maquetacion']
    _source(document, payload)
    return layout


def export_page_layout(document, payload, page, layout, root=None, region_id=None):
    """Exporta el mapa o un recorte; deja el PDF y SQLite intactos."""
    import pymupdf
    path = _source(document, payload)
    root = Path(root) if root is not None else Path(__file__).resolve().parents[1] / 'reports' / 'page_layout'
    name = f"paper_{document.get('id', 0)}"
    version = f"{payload['sha256'][:16]}_{extraction_fingerprint(payload)[:16]}_v{layout['version'].replace('.', '_')}"
    directory = root / name / version / f"pagina_{page['pagina']:03d}"
    region = next((item for item in layout['regiones'] if item['region_id'] == region_id), None) if region_id else None
    if region_id and region is None:
        raise ValueError('La región seleccionada no existe en este mapa.')
    provenance = {'paper_id': document.get('id'), 'ruta_pdf': str(path.resolve()), 'sha256_pdf': payload['sha256'],
                  'huella_extraccion': extraction_fingerprint(payload), 'pagina': page['pagina'],
                  'version_maquetacion': layout['version'], 'region': region_id, 'estado': 'propuesto'}
    with pymupdf.open(path) as source, pymupdf.open() as copy:
        copy.insert_pdf(source, from_page=page['pagina'] - 1, to_page=page['pagina'] - 1)
        preview = copy[0]
        preview.set_rotation(0)
        if region is None:
            for item in layout['regiones']:
                box = pymupdf.Rect(item['bbox']) & preview.rect
                preview.draw_rect(box, color=(0.1, 0.3, 0.9), width=0.6, fill=(0.1, 0.3, 0.9), fill_opacity=0.035)
                preview.insert_text((box.x0 + 2, min(box.y0 + 10, preview.rect.y1 - 2)), item['region_id'], fontsize=8, color=(0.05, 0.15, 0.65))
            for separator in layout['separadores']:
                position, begin, end = separator['posicion'], separator['inicio'], separator['fin']
                a, b = ((position, begin), (position, end)) if separator['orientacion'] == 'vertical' else ((begin, position), (end, position))
                preview.draw_line(a, b, color=(0.85, 0.1, 0.1), width=0.9)
        clip = pymupdf.Rect(region['bbox']) & preview.rect if region else preview.rect
        pixmap = preview.get_pixmap(clip=clip, dpi=144, annots=False)
    _source(document, payload)
    directory.mkdir(parents=True, exist_ok=True)
    stem = region_id or 'mapa'
    image_path, json_path = directory / f'{stem}.png', directory / f'{stem}.json'
    pixmap.save(image_path)
    json_path.write_text(json.dumps({'procedencia': provenance, 'region' if region else 'maquetacion': region or layout},
                                    ensure_ascii=False, allow_nan=False, indent=2) + '\n', encoding='utf-8')
    return image_path, json_path
