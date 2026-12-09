"""Estructura documental sugerida, con evidencia y referencias al JSON fuente."""

from collections import Counter
import hashlib
import json
import re

from .document_layout import order_blocks
from .page_reading import reading_chunks
from .heading_rules import ALIASES, section_key as _key


DETECTOR_VERSION = "2.1"


def extraction_fingerprint(payload):
    data = payload.get("datos") or {}
    source = {
        "version_extractor": payload.get("version_extractor", 1),
        "marcadores": data.get("marcadores", []),
        "paginas": [
            {**{key: page.get(key) for key in ("pagina", "ancho", "alto", "texto", "bloques", "tablas")},
             **({key: page[key] for key in ('maquetacion', 'lectura') if key in page})}
            for page in data.get("paginas", [])
        ],
    }
    encoded = json.dumps(source, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _lines(block):
    text = block["texto"]
    styled = block.get("lineas") or []
    if styled and all(
        isinstance(line.get("inicio_caracter"), int) and isinstance(line.get("fin_caracter"), int)
        and 0 <= line["inicio_caracter"] <= line["fin_caracter"] <= len(text)
        for line in styled
    ):
        return styled
    result = []
    offset = 0
    for line in text.splitlines(keepends=True):
        result.append({"texto": line.rstrip("\r\n"), "inicio_caracter": offset, "fin_caracter": offset + len(line),
                       "bbox": block.get("bbox"), "tamano": 0, "negrita": False, "fuentes": []})
        offset += len(line)
    return result


def _prepare_pages(pages):
    prepared = []
    for page_index, page in enumerate(pages):
        source_blocks = page.get("bloques") or []
        if not source_blocks and page.get("texto", "").strip():
            source_blocks = [{"texto": page["texto"], "bbox": None}]
        blocks = []
        for block_index, source in enumerate(source_blocks):
            if not source.get("texto", "").strip():
                continue
            block = {**source, "_lineas": _lines(source)}
            block["_origen"] = f"datos.paginas[{page_index}].bloques[{block_index}]" if page.get("bloques") else f"datos.paginas[{page_index}].texto"
            block["_indice"] = block_index
            blocks.append(block)
        chunks = reading_chunks(page)
        by_index = {block['_indice']: block for block in blocks}
        regional = []
        if chunks is not None:
            section_regions = {chunk['region_id'] for chunk in chunks if any(
                _key(by_index[chunk['bloque']]['_lineas'][index]['texto']) in ALIASES
                for index in chunk['lineas'])}
            for chunk in chunks:
                source = by_index[chunk['bloque']]
                regional.append({**source, '_inicio': chunk['inicio_caracter'], '_fin': chunk['fin_caracter'],
                                 '_lineas': [source['_lineas'][index] for index in chunk['lineas']],
                                 '_region_id': chunk['region_id'], '_rol_region': ('texto' if chunk['rol_region'] == 'nota_pagina' and chunk['region_id'] in section_regions else chunk['rol_region']),
                                 '_orden_region': chunk['orden_region']})
        positioned = [block for block in blocks if block.get("bbox") and len(block["bbox"]) == 4]
        unpositioned = [block for block in blocks if not (block.get("bbox") and len(block["bbox"]) == 4)]
        height = page.get("alto") or max((block["bbox"][3] for block in positioned), default=1)
        prepared.append({"pagina": page.get("pagina", page_index + 1), "indice": page_index, "alto": height,
                         "bloques": regional if chunks is not None else order_blocks(positioned) + unpositioned,
                         "tablas": page.get("tablas") or [], 'lectura_por_regiones': chunks is not None,
                         'regiones': (page.get('maquetacion') or {}).get('regiones', [])})
    return prepared


def _body_size(pages):
    sizes = Counter()
    for page in pages:
        for block in page["bloques"]:
            if block.get('_rol_region') in ('cabecera', 'pie_pagina', 'margen_lateral', 'autores', 'etiqueta_editorial', 'nota_pagina'):
                continue
            for line in block["_lineas"]:
                if line.get("tamano", 0) > 0:
                    sizes[round(line["tamano"], 1)] += len(line["texto"])
    return sizes.most_common(1)[0][0] if sizes else 0


def _margin_kind(line, page, repeated):
    box = line.get("bbox")
    if not box:
        return None
    top, bottom = box[3] < page["alto"] * 0.08, box[1] > page["alto"] * 0.90
    if (top or bottom) and (_key(line["texto"]) in repeated or line["texto"].strip().isdigit()):
        return "cabecera" if top else "pie_pagina"
    return None


def _repeated_margins(pages):
    occurrences = {}
    for page in pages:
        for block in page["bloques"]:
            for line in block["_lineas"]:
                box = line.get("bbox")
                key = _key(line["texto"])
                if box and len(key) > 4 and (box[3] < page["alto"] * 0.08 or box[1] > page["alto"] * 0.90):
                    occurrences.setdefault(key, set()).add(page["pagina"])
    return {key for key, page_numbers in occurrences.items() if len(page_numbers) >= 2}


def _title(pages, body_size, metadata):
    if not pages:
        return None, set()
    first = pages[0]
    candidates = []
    for block in first["bloques"]:
        for line in block["_lineas"]:
            box = line.get("bbox")
            if box and len(_key(line['texto'])) >= 3 and first["alto"] * 0.07 < box[1] < first["alto"] * 0.45 and line.get("tamano", 0) >= max(12, body_size * 1.2):
                candidates.append((block, line))
    if candidates:
        largest = max(line["tamano"] for _, line in candidates)
        selected = [(block, line) for block, line in candidates if abs(line["tamano"] - largest) < 0.2]
        # El OCR puede asignar tamaños distintos a dos renglones del mismo título.
        # Ampliar solo por continuidad del origen y posición, sin absorber autores.
        pending = [pair for pair in candidates if pair not in selected]
        while pending:
            added = []
            for block, line in pending:
                if line['tamano'] < largest * 0.85 or _key(line['texto']) in ALIASES:
                    continue
                a = line['bbox']
                if any(block['_origen'] == prior['_origen']
                       and (line['inicio_caracter'] == previous['fin_caracter']
                            or previous['inicio_caracter'] == line['fin_caracter'])
                       and abs(a[0] - previous['bbox'][0]) <= largest
                       and abs(a[1] - previous['bbox'][1]) <= largest * 1.8
                       for prior, previous in selected):
                    added.append((block, line))
            if not added:
                break
            selected.extend(added)
            pending = [pair for pair in pending if pair not in added]
        selected.sort(key=lambda pair: (pair[1]["bbox"][1], pair[1]["bbox"][0]))
        keys = {(block["_origen"], line["inicio_caracter"]) for block, line in selected}
        return " ".join(line["texto"].strip() for _, line in selected), keys
    return (metadata or {}).get("title") or None, set()


def _inside_table(box, tables):
    if not box:
        return False
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return any(table.get("bbox") and table["bbox"][0] <= x <= table["bbox"][2] and table["bbox"][1] <= y <= table["bbox"][3] for table in tables)


def _size_heading_boundary(line, source):
    """Un cambio de tamaño OCR dentro de un párrafo no basta como encabezado."""
    if source is None:
        return True
    text = line['texto'].strip()
    if text.endswith(('-', '\u00ad', '(')) or re.search(r'\.\s+\S', text):
        return False
    lines = _lines(source)
    before = [other for other in lines if other['fin_caracter'] <= line['inicio_caracter'] and other['texto'].strip()]
    after = [other for other in lines if other['inicio_caracter'] >= line['fin_caracter'] and other['texto'].strip()]
    box = line.get('bbox')
    for neighbor in (before[-1:] + after[:1]):
        other = neighbor.get('bbox')
        if not box or not other:
            return False
        gap = box[1] - other[3] if neighbor['fin_caracter'] <= line['inicio_caracter'] else other[1] - box[3]
        if gap < max(1, line.get('tamano', 0) * 0.2):
            return False
    return True


def _heading(line, page, body_size, bookmarks, in_references, source=None):
    text = line["texto"].strip()
    if not text or len(text) > 150 or _inside_table(line.get("bbox"), page["tablas"]):
        return None
    if re.match(r"^(?:table|tabla|figure|figura|fig\.)\s*\d", text, re.I):
        return None
    numbered = re.match(r"^(\d+(?:\.\d+)*|[IVX]+)[.)]?\s+(.+)$", text)
    name = numbered.group(2) if numbered else text
    category = ALIASES.get(_key(name))
    bookmark = bookmarks.get((page["pagina"], _key(name)))
    size = line.get("tamano", 0)
    styled = bool(body_size and size >= body_size * 0.88 and (
        line.get("negrita") or size >= body_size * 1.16
    ))
    if bookmark:
        return {"categoria": category or "otra", "nivel": max(1, bookmark["nivel"]), "fuente": "marcador_pdf", "confianza": "alta"}
    if category:
        return {"categoria": category, "nivel": None, "fuente": "encabezado_reconocido", "confianza": "alta" if styled else "media"}
    if not in_references and styled and len(_key(text)) >= 3 and len(text.split()) <= 12 and len(text) <= 100 and not text.endswith((".", ",", ";")):
        if not line.get('negrita') and not _size_heading_boundary(line, source):
            return None
        level = len(numbered.group(1).split(".")) if numbered and numbered.group(1)[0].isdigit() else None
        return {"categoria": "otra", "nivel": level, "fuente": "tipografia", "confianza": "media"}
    return None


def _heading_lines(source, body_size):
    """Agrupa encabezados tipográficos partidos en varias líneas del mismo bloque."""
    result = []
    for line in source["_lineas"]:
        if result and body_size:
            previous = result[-1]
            size = line.get("tamano", 0)
            previous_size = previous.get("tamano", 0)
            first_box, next_box = previous.get("bbox"), line.get("bbox")
            distinctive = (line.get("negrita") and previous.get("negrita") and size >= body_size * 0.88) or min(size, previous_size) >= body_size * 1.16
            combined = previous["texto"].strip() + " " + line["texto"].strip()
            both_known = _key(previous["texto"]) in ALIASES and _key(line["texto"]) in ALIASES
            if (
                distinctive and not both_known and first_box and next_box
                and abs(size - previous_size) < 0.3 and len(combined) <= 150
                and 0 <= next_box[1] - first_box[3] <= max(size, 1)
                and abs(first_box[0] - next_box[0]) < 20
            ):
                result[-1] = {**previous, "texto": combined, "fin_caracter": line["fin_caracter"],
                              "bbox": [min(first_box[0], next_box[0]), min(first_box[1], next_box[1]), max(first_box[2], next_box[2]), max(first_box[3], next_box[3])]}
                continue
        result.append(line)
    return result


def _fragment_bbox(block, start, end):
    boxes = [line.get("bbox") for line in block["_lineas"] if line["inicio_caracter"] < end and line["fin_caracter"] > start and line.get("bbox")]
    if not boxes:
        return block.get("bbox")
    return [min(box[0] for box in boxes), min(box[1] for box in boxes), max(box[2] for box in boxes), max(box[3] for box in boxes)]


def build_structure(payload):
    data = payload.get("datos") or {}
    if payload.get("formato") != ".pdf" or not data.get("paginas") or not payload.get("sha256"):
        raise ValueError("Se necesita una extracción PDF con páginas y huella SHA-256.")
    pages = _prepare_pages(data["paginas"])
    body_size = _body_size(pages)
    repeated = _repeated_margins(pages)
    title, title_keys = _title(pages, body_size, data.get("metadatos_pdf"))
    bookmarks = {(item["pagina"], _key(item["titulo"])): item for item in data.get("marcadores", [])}
    sections, blocks, stack = [], [], []

    def add_block(page, source, start, end, kind, section):
        text = source["texto"][start:end]
        if not text.strip():
            return
        blocks.append({
            "clave": f"p{page['pagina']:04d}_b{source['_indice']:04d}_{start:06d}_{end:06d}",
            "tipo": kind, "texto": text, "pagina": page["pagina"], "bbox": _fragment_bbox(source, start, end),
            "orden": len(blocks), "origen": source["_origen"], "inicio_caracter": start, "fin_caracter": end,
            "seccion": section["clave"] if section else None,
            "metadatos": {"tipo_estimado": True, "unidad_offsets": "caracteres Unicode; inicio inclusivo y fin exclusivo",
                          'tamano_fuente': max((line.get('tamano', 0) for line in source['_lineas'] if line['inicio_caracter'] < end and line['fin_caracter'] > start), default=0),
                          **({key: source[value] for key, value in (
                              ('region_id', '_region_id'), ('rol_region', '_rol_region'), ('orden_region', '_orden_region')
                          )} if '_region_id' in source else {})},
        })
        if section:
            for ancestor in stack:
                ancestor["pagina_fin"] = max(ancestor["pagina_fin"], page["pagina"])

    for page in pages:
        if stack and stack[0]["categoria"] == "resumen" and page["pagina"] > stack[0]["pagina_inicio"] and stack[-1]["categoria"] == "conclusiones":
            stack = []
        for source in page["bloques"]:
            special = {}
            lower, upper = source.get('_inicio', 0), source.get('_fin', len(source['texto']))
            cuts = {lower, upper}
            for line in _heading_lines(source, body_size):
                start, end = line["inicio_caracter"], line["fin_caracter"]
                margin = _margin_kind(line, page, repeated)
                role = source.get('_rol_region')
                if role in ('cabecera', 'pie_pagina'):
                    margin = role
                elif role in ('autores', 'etiqueta_editorial', 'margen_lateral', 'nota_pagina'):
                    margin = 'metadatos'
                if page["indice"] == 0 and _key(line["texto"]) in ("originalarticle", "researcharticle", "reviewarticle"):
                    margin = "metadatos"
                if margin:
                    special[start] = (end, margin, line, None)
                elif (source["_origen"], start) in title_keys:
                    special[start] = (end, "titulo", line, None)
                else:
                    heading = _heading(line, page, body_size, bookmarks, bool(stack and stack[0]["categoria"] == "referencias"), source)
                    if heading:
                        special[start] = (end, "encabezado", line, heading)
                if start in special:
                    cuts.update((start, end))
            for match in re.finditer(r"\n[ \t]*\n", source["texto"]):
                for boundary in (match.start(), match.end()):
                    if lower < boundary < upper and not any(start < boundary < record[0] for start, record in special.items()):
                        cuts.add(boundary)
            ordered_cuts = sorted(cuts)
            for start, end in zip(ordered_cuts, ordered_cuts[1:]):
                if not source["texto"][start:end].strip():
                    continue
                record = special.get(start)
                kind = "parrafo"
                if record and record[0] == end:
                    _, kind, line, heading = record
                    if heading:
                        category = heading["categoria"]
                        if heading["nivel"] is not None:
                            level = heading["nivel"]
                        elif category != "otra":
                            abstract_child = (stack and stack[0]["categoria"] == "resumen"
                                              and page["pagina"] == stack[0]["pagina_inicio"]
                                              and category in ("introduccion", "metodos", "resultados", "conclusiones")
                                              and _key(line['texto']) not in ('materialsandmethods', 'materialesymetodos', 'experimentalprocedures'))
                            level = 2 if abstract_child else 1
                        else:
                            level = stack[0]["nivel"] + 1 if stack else 1
                        while stack and stack[-1]["nivel"] >= level:
                            stack.pop()
                        section = {
                            "clave": f"s{len(sections) + 1:04d}", "padre": stack[-1]["clave"] if stack else None,
                            "titulo_original": source["texto"][start:end].strip(), "categoria": category,
                            "nivel": level, "orden": len(sections), "pagina_inicio": page["pagina"], "pagina_fin": page["pagina"],
                            "fuente": heading["fuente"], "confianza": heading["confianza"],
                            "evidencia": {"origen": source["_origen"], "inicio_caracter": start, "fin_caracter": end,
                                          "bbox": line.get("bbox"), "tamano": line.get("tamano", 0), "negrita": line.get("negrita", False)},
                        }
                        sections.append(section)
                        stack.append(section)
                elif _inside_table(_fragment_bbox(source, start, end), page["tablas"]):
                    kind = "texto_tabla"
                elif re.match(r"^\s*(?:table|tabla|figure|figura|fig\.)\s*\d", source["texto"][start:end], re.I):
                    kind = "pie_figura_tabla"
                elif stack and stack[0]["categoria"] == "referencias":
                    kind = "referencia"
                section = None if kind in ("titulo", "cabecera", "pie_pagina", "metadatos") else (stack[-1] if stack else None)
                add_block(page, source, start, end, kind, section)

        page_blocks = [block for block in blocks if block["pagina"] == page["pagina"]]
        for table_index, table in enumerate(page["tablas"]):
            owners = [block for block in page_blocks if block["tipo"] == "texto_tabla" and _inside_table(block["bbox"], [table])]
            owner = owners[0]["seccion"] if owners else None
            table_block = {
                "clave": f"p{page['pagina']:04d}_tabla{table_index:04d}", "tipo": "tabla",
                "texto": "\n".join(" | ".join("NULL" if cell is None else str(cell) for cell in row) for row in table.get("filas", [])),
                "pagina": page["pagina"], "bbox": table.get("bbox"), "orden": len(blocks),
                "origen": f"datos.paginas[{page['indice']}].tablas[{table_index}]", "inicio_caracter": None, "fin_caracter": None,
                "seccion": owner, "datos": table,
                "metadatos": {"representacion": "tabla_detectada", "asignacion": "seccion_del_texto_superpuesto" if owners else "sin_asignar"},
            }
            table_block['metadatos']['regiones'] = [region['region_id'] for region in page['regiones'] if table_index in region.get('tablas', [])]
            if table.get('version_indice') == 1:
                table_block['metadatos']['representacion'] = 'indice_tabla'
                table_block['metadatos']['estado_extraccion'] = 'pendiente'
            if owners:
                blocks.insert(blocks.index(owners[-1]) + 1, table_block)
            else:
                blocks.append(table_block)

    for order, item in enumerate(blocks):
        item["orden"] = order
    return {
        "version_detector": DETECTOR_VERSION, "huella_extraccion": extraction_fingerprint(payload),
        "titulo_documento": title, "secciones": sections, "bloques": blocks,
        "metadatos": {
            "metodo": "marcadores, encabezados reconocidos, tipografía y posición; requiere revisión humana",
            "tamano_texto_base": body_size, "bloques_sin_seccion": sum(block["seccion"] is None for block in blocks),
            "tipografia_disponible": bool(body_size),
            'paginas_con_lectura_regional': [page['pagina'] for page in pages if page['lectura_por_regiones']],
            'regiones': sum(len(page['regiones']) for page in pages),
            "advertencias": [] if sections else ["No se identificaron secciones con evidencia suficiente; los bloques se conservan sin asignar."],
            "limites": "Las categorías son sugerencias. No se infieren objetivos, población, métodos científicos ni hallazgos a partir del encabezado.",
        },
    }
