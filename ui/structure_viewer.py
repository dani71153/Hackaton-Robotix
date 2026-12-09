"""Explorador de secciones, bloques, perfiles y versiones de un paper."""

from collections import Counter, defaultdict
import json

from .console_formatting import clear_screen, format_table, panel, pause_screen, pdf_reading_text, print_wrapped, terminal_width, wrap_text
from .database_viewer import _print_paginated
from structure.paper_structure import DETECTOR_VERSION, extraction_fingerprint
from structure.document_index import build_document_index, indexed_blocks
from storage.repository import get_document_by_id, open_database, parse_content
from storage.structure_repository import PROFILES, get_structure, list_blocks, list_sections, list_structures, set_profile
from services.structure_service import generate_for_paper
from services.table_service import load_table
from .structure_reading import reading_selection


def _load_view(database_path, paper_id, structure_id=None):
    connection = open_database(database_path, readonly=True)
    try:
        document = get_document_by_id(connection, "Papers", paper_id)
        structure = get_structure(connection, paper_id, structure_id)
        if document is None or structure is None:
            raise ValueError("El paper o su estructura ya no están disponibles.")
        return document, structure, list_sections(connection, structure["estructura_id"]), list_blocks(connection, structure["estructura_id"])
    finally:
        connection.close()


BLOCK_LABELS = {
    "parrafo": "Párrafo", "encabezado": "Encabezado", "titulo": "Título",
    "tabla": "Tabla", "texto_tabla": "Texto de tabla", "referencia": "Referencia",
    "pie_figura_tabla": "Pie de figura o tabla", "cabecera": "Cabecera",
    "pie_pagina": "Pie de página", "metadatos": "Metadatos",
}
CATEGORY_LABELS = {
    "resumen": "Resumen", "introduccion": "Introducción", "metodos": "Métodos",
    "resultados": "Resultados", "discusion": "Discusión", "resultados_discusion": "Resultados y discusión",
    "conclusiones": "Conclusiones", "referencias": "Referencias", "agradecimientos": "Agradecimientos",
    "financiacion": "Financiación", "disponibilidad_datos": "Disponibilidad de datos",
    "conflictos_interes": "Conflictos de interés", "suplementos": "Suplementos",
}
PROFILE_LABELS = {"general": "General", "experimental": "Experimental", "observacional": "Observacional",
                  "revision": "Revisión", "metodologico": "Metodológico", "teorico": "Teórico",
                  "datos": "Descripción de datos", "mixto": "Mixto"}


def _page_range(first, last):
    return str(first) if first == last else f"{first}–{last}"


def _section_counts(sections, blocks):
    sections_by_id = {section["seccion_id"]: section for section in sections}
    totals = Counter()
    for block in blocks:
        section_id = block["seccion_id"]
        visited = set()
        while section_id in sections_by_id and section_id not in visited:
            visited.add(section_id)
            totals[section_id] += 1
            section_id = sections_by_id[section_id]["padre_id"]
    return totals


def _tree_text(document, structure, sections, blocks, detailed=False, entries=None):
    width = terminal_width()
    payload = parse_content(document)
    current = bool(payload and structure["sha256"] == payload.get("sha256") and structure["huella_extraccion"] == extraction_fingerprint(payload) and structure["version_detector"] == DETECTOR_VERSION)
    snapshot = json.loads(structure["fuente_json"])
    page_count = (snapshot.get("datos") or {}).get("numero_paginas") or len((snapshot.get("datos") or {}).get("paginas", []))
    unassigned = sum(block["seccion_id"] is None for block in blocks)
    tables = sum(block["tipo"] == "tabla" for block in blocks)
    profile = PROFILE_LABELS.get(structure["perfil"], structure["perfil"])
    header = [
        structure["titulo_documento"] or document["archivo"],
        "",
        f"{page_count} páginas · {len(sections)} apartados · {len(blocks)} bloques · {tables} tablas",
        f"Perfil: {profile} · Versión {structure['version']} · {'Actual' if current else 'Histórica / por actualizar'}",
        f"Revisión: {structure['estado_revision']} · {unassigned} bloques sin sección, incluidos en el índice",
    ]
    entries = entries if entries is not None else build_document_index(sections, blocks)
    lines = [panel("ESTRUCTURA INTERNA DEL PAPER", "\n".join(header), width), "", "ÍNDICE DEL DOCUMENTO", "",
             wrap_text(f'{len(entries)} entradas de lectura · se incluyen las páginas sin encabezado reconocido.', width), '']
    totals = _section_counts(sections, blocks)
    by_id = {section["seccion_id"]: section for section in sections}
    siblings = defaultdict(list)
    for section in sections:
        siblings[section["padre_id"]].append(section["seccion_id"])
    for number, entry in enumerate(entries, start=1):
        section = entry.get('seccion')
        if section is None:
            prefix = f'{number:02d}  '
            tail = f"p. {_page_range(entry['pagina_inicio'], entry['pagina_fin'])} · {len(entry['bloque_ids'])} bloques"
            left_width = width - len(tail) - 3
            if left_width > len(prefix) + 18:
                wrapped = wrap_text(entry['titulo'], left_width - len(prefix)).splitlines()
                lines.append((prefix + wrapped[0]).ljust(left_width) + '   ' + tail)
                lines.extend(' ' * len(prefix) + line for line in wrapped[1:])
            else:
                lines.extend([wrap_text(prefix + entry['titulo'], width), wrap_text(tail, width, '    ')])
            if detailed:
                lines.append(wrap_text('Agrupación de bloques guardados para lectura; no corresponde a un encabezado explícito del PDF.', width, '    '))
            continue
        ancestors, visited = [], {section["seccion_id"]}
        parent = section["padre_id"]
        while parent in by_id and parent not in visited:
            visited.add(parent)
            ancestors.append(parent)
            parent = by_id[parent]["padre_id"]
        depth = min(len(ancestors), 5)
        branch = ("│  " * max(0, depth - 1)) + ("└─ " if siblings[section["padre_id"]][-1] == section["seccion_id"] else "├─ ") if depth else ""
        prefix = f"{number:02d}  {branch}"
        title = CATEGORY_LABELS.get(section["categoria"], section["titulo_original"]) if not detailed else section["titulo_original"]
        label = " ".join(title.split())
        tail = f"p. {_page_range(section['pagina_inicio'], section['pagina_fin'])} · {totals[section['seccion_id']]} bloques"
        left_width = width - len(tail) - 3
        if left_width > len(prefix) + 18:
            wrapped = wrap_text(label, left_width - len(prefix)).splitlines()
            lines.append((prefix + wrapped[0]).ljust(left_width) + "   " + tail)
            lines.extend(" " * len(prefix) + line for line in wrapped[1:])
        else:
            lines.append(wrap_text(prefix + label, width))
            lines.append(wrap_text(tail, width, "    "))
        if detailed:
            lines.append(wrap_text(
                f"Secciones.seccion_id={section['seccion_id']} · categoría {section['categoria']} · "
                f"confianza {section['confianza']} · {section['fuente']} · {section['estado_revision']}", width, "    ",
            ))
    if not sections:
        lines.append(wrap_text('No se reconocieron encabezados de sección; el contenido sigue disponible en las entradas por página.', width))
    lines.extend(["", wrap_text("Selecciona un número para leer esa entrada. Los apartados incluyen sus subsecciones; las páginas sin encabezado conservan su contenido.", width)])
    lines.append(wrap_text("Detección automática pendiente de revisión. Activa d para ver encabezados originales y datos técnicos.", width))
    if not current:
        lines.append(wrap_text("Usa g para generar la estructura de la extracción actual.", width))
    if detailed:
        lines.extend(["", panel("TRAZABILIDAD", "\n".join([
            f"Papers.id={document['id']} · EstructurasPaper.estructura_id={structure['estructura_id']}",
            f"SHA-256: {structure['sha256']}", f"Detector: {structure['version_detector']}", f"Original: {document['ruta']}",
        ]), width)])
    metadata = json.loads(structure["metadatos"])
    if metadata.get('paginas_con_lectura_regional'):
        lines.append(wrap_text(f"Estructura física: {metadata.get('regiones', 0)} regiones · m abre una página y sus subpartes.", width))
    elif payload and payload.get('version_extractor', 0) < 6:
        lines.append(wrap_text('Esta extracción es anterior a la lectura guiada por regiones. Usa la opción 8 para releer el proyecto con el motor actual.', width))
    if not metadata.get("tipografia_disponible"):
        lines.append(wrap_text("La extracción de esta versión no incluye tipografía. La opción 4 puede actualizarla para mejorar la detección.", width))
    return "\n".join(lines)


def _blocks_text(blocks, title="CONTENIDO EXTRAÍDO", detailed=False, table_views=None, source_blocks=None):
    width = terminal_width()
    if not detailed:
        return reading_selection(blocks, title, width, table_views, source_blocks)
    if not blocks:
        return panel(title, "No hay bloques en esta selección.", width)
    page_numbers = sorted({block["pagina"] for block in blocks})
    kinds = Counter(block["tipo"] for block in blocks)
    overview = f"{len(blocks)} bloques · páginas {_page_range(page_numbers[0], page_numbers[-1])}"
    overview += "\n" + " · ".join(f"{BLOCK_LABELS.get(kind, kind)}: {count}" for kind, count in kinds.items())
    result = [panel(title, overview, width), ""]
    for block in blocks:
        result.extend([
            wrap_text(f"B{block['bloque_id']:04d}  {BLOCK_LABELS.get(block['tipo'], block['tipo']).upper()} · página {block['pagina']}", width),
            "─" * width,
            "",
        ])
        data = json.loads(block["datos"])
        if block["tipo"] == "tabla" and data.get("filas"):
            rows = data["filas"]
            columns = max(map(len, rows), default=0)
            result.append(format_table([f"C{index}" for index in range(1, columns + 1)], rows, width))
        elif block['tipo'] == 'tabla' and data.get('version_indice') == 1:
            result.append(wrap_text(f"Tabla localizada: {data['numero_filas']} filas × {data['numero_columnas']} columnas. Segunda pasada disponible en la opción 7.", width))
        else:
            result.append(pdf_reading_text({"texto": block["texto"]}, width))
        if detailed:
            result.extend([
                "", wrap_text(f"Bloques.bloque_id={block['bloque_id']} · sección {block['seccion_id'] or 'sin asignar'}", width),
                wrap_text(f"Origen: {block['origen']} · caracteres {block['inicio_caracter']}:{block['fin_caracter']}", width),
                wrap_text(f"Coordenadas PDF: {block['bbox'] or 'no disponibles'}", width),
            ])
            metadata = json.loads(block.get('metadatos') or '{}')
            if metadata.get('region_id'):
                result.append(wrap_text(f"Región: {metadata['region_id']} · función propuesta: {metadata['rol_region']}", width))
        result.append("")
    return "\n".join(result)


def _show_blocks(database_path, blocks, title, detailed, source_blocks=None):
    table_views = {}
    if not detailed:
        for block in blocks:
            if block['tipo'] == 'tabla':
                try:
                    _, table_views[block['bloque_id']] = load_table(database_path, block['bloque_id'])
                except ValueError:
                    # Una tabla pendiente se presenta usando únicamente su índice.
                    pass
    return _print_paginated(_blocks_text(blocks, title, detailed, table_views, source_blocks), heading=title)


def _filter_by_type(blocks):
    clear_screen()
    counts = Counter(block["tipo"] for block in blocks)
    kinds = sorted(counts, key=lambda kind: BLOCK_LABELS.get(kind, kind))
    print()
    print(format_table(["Opción", "Tipo de bloque", "Cantidad"], [
        [index, BLOCK_LABELS.get(kind, kind), counts[kind]] for index, kind in enumerate(kinds, start=1)
    ]))
    choice = input("Tipo (0 para cancelar): ").strip()
    if choice == "0":
        return None
    if not choice.isdecimal() or not 1 <= int(choice) <= len(kinds):
        print("Selecciona un tipo de la lista.")
        return None
    kind = kinds[int(choice) - 1]
    return [block for block in blocks if block["tipo"] == kind], BLOCK_LABELS.get(kind, kind)


def _choose_profile(database_path, structure_id):
    clear_screen()
    print("\nPerfil del documento (selección manual):")
    for number, profile in enumerate(PROFILES, start=1):
        print(f"{number}. {PROFILE_LABELS.get(profile, profile)}")
    choice = input("Perfil (0 para cancelar): ").strip()
    if choice == "0":
        return
    if not choice.isdecimal() or not 1 <= int(choice) <= len(PROFILES):
        print("Perfil inválido.")
        pause_screen()
        return
    connection = open_database(database_path)
    try:
        set_profile(connection, structure_id, PROFILES[int(choice) - 1])
    finally:
        connection.close()
    print("Perfil guardado. La detección documental conserva sus encabezados originales.")
    pause_screen()


def show_structure_menu(database_path, paper_id=None):
    clear_screen()
    # Entrar en esta opción también aplica la migración aditiva a bases antiguas.
    connection = open_database(database_path)
    try:
        papers = [dict(row) for row in connection.execute(
            """SELECT p.id, p.archivo, p.ruta, pr.nombre AS proyecto
               FROM Papers p JOIN Proyectos pr ON pr.project_id = p.project_id
               ORDER BY pr.nombre, p.archivo, p.id"""
        )]
    finally:
        connection.close()
    if not papers:
        print("Todavía no hay papers registrados. Extrae un proyecto con la opción 4.")
        pause_screen()
        return
    if paper_id is None:
        for number, paper in enumerate(papers, start=1):
            print_wrapped(f"{number}. [Papers.id={paper['id']}] {paper['proyecto']} / {paper['archivo']}")
        while True:
            choice = input("Paper (0 para volver): ").strip()
            if choice == "0":
                return
            if choice.isdecimal() and 1 <= int(choice) <= len(papers):
                paper_id = papers[int(choice) - 1]["id"]
                break
            print("Selecciona un paper de la lista.")

    structure, created = generate_for_paper(database_path, paper_id)
    print(f"Estructura {'generada' if created else 'reutilizada'}: ID {structure['estructura_id']}.")
    selected_id = structure["estructura_id"]
    detailed = False
    while True:
        document, structure, sections, blocks = _load_view(database_path, paper_id, selected_id)
        entries = build_document_index(sections, blocks)
        if not _print_paginated(_tree_text(document, structure, sections, blocks, detailed, entries)):
            return
        while True:
            print_wrapped("\nLEER   número: entrada del índice | b: sin sección | t: todos")
            print_wrapped("BUSCAR f: texto | k: tipo de bloque")
            print_wrapped(f"VISTA  d: alternar lectura/bloques técnicos · actual: {'bloques técnicos' if detailed else 'lectura'}")
            print_wrapped('PÁGINA m: mapa de separadores y regiones')
            print_wrapped("GESTIÓN v: versiones | p: perfil | g: actualizar | 0: volver")
            choice = input("Acción: ").strip().lower()
            if choice in ("0", "q"):
                return
            if choice == "d":
                detailed = not detailed
                break
            if choice == 'm':
                from .page_layout_viewer import show_page_layout
                snapshot = json.loads(structure['fuente_json'])
                pages = (snapshot.get('datos') or {}).get('paginas') or []
                clear_screen()
                selected = input(f'Página del mapa (1–{len(pages)}, 0 para cancelar): ').strip()
                if selected.isdecimal() and 1 <= int(selected) <= len(pages):
                    show_page_layout(document, snapshot, pages[int(selected) - 1])
                break
            if choice == "f":
                clear_screen()
                query = input("Texto a buscar (Enter para cancelar): ").strip()
                if query:
                    normalized_query = " ".join(query.casefold().split())
                    matches = [block for block in blocks if normalized_query in " ".join(block["texto"].casefold().split())]
                    _show_blocks(database_path, matches, f"BÚSQUEDA · {query}", detailed, blocks)
                else:
                    break
                continue
            if choice == "k":
                selection = _filter_by_type(blocks)
                if selection is not None:
                    selected_blocks, label = selection
                    _show_blocks(database_path, selected_blocks, f"TIPO · {label}", detailed, blocks)
                else:
                    break
                continue
            if choice in ("b", "t") or (choice.isdecimal() and 1 <= int(choice) <= len(entries)):
                if choice == 'b':
                    selected_blocks = [block for block in blocks if block['seccion_id'] is None]
                    title = 'BLOQUES SIN SECCIÓN'
                elif choice == 't':
                    selected_blocks, title = blocks, 'TODOS LOS BLOQUES'
                else:
                    entry = entries[int(choice) - 1]
                    selected_blocks, title = indexed_blocks(entry, blocks), entry['titulo']
                _show_blocks(database_path, selected_blocks, title, detailed, blocks)
                continue
            if choice == "g":
                clear_screen()
                structure, created = generate_for_paper(database_path, paper_id)
                selected_id = structure["estructura_id"]
                print("Nueva versión generada." if created else "La estructura ya corresponde a esta extracción; se conservan sus IDs.")
                pause_screen()
                break
            if choice == "p":
                _choose_profile(database_path, selected_id)
                break
            if choice == "v":
                clear_screen()
                connection = open_database(database_path, readonly=True)
                try:
                    versions = list_structures(connection, paper_id)
                finally:
                    connection.close()
                for number, version in enumerate(versions, start=1):
                    print_wrapped(f"{number}. Versión {version['version']} | ID {version['estructura_id']} | {'activa' if version['activa'] else 'histórica'} | {version['creado_en']}")
                version_choice = input("Versión (0 para cancelar): ").strip()
                if version_choice.isdecimal() and 1 <= int(version_choice) <= len(versions):
                    selected_id = versions[int(version_choice) - 1]["estructura_id"]
                break
            print('Selecciona una entrada del índice o uno de los comandos indicados.')
