"""Consulta de registros y lectura del contenido extraído por página."""

import json
from pathlib import Path
import shutil
import webbrowser

from .console_formatting import clear_screen, format_table, pause_screen, pdf_reading_text, print_wrapped, terminal_width, wrap_text
from extractors.dispatcher import file_hash
from storage.repository import get_document_by_id, list_documents, list_projects, open_database, parse_content


def _print_paginated(text, page_lines=None, heading=None):
    if page_lines is None:
        page_lines = max(5, shutil.get_terminal_size(fallback=(100, 30)).lines - 6)
    if heading:
        heading = '\n'.join(wrap_text(line) for line in heading.splitlines())
        page_lines = max(1, page_lines - len(heading.splitlines()) - 2)
    lines = text.splitlines()
    for offset in range(0, len(lines), page_lines):
        clear_screen()
        if heading:
            print(heading + '\n')
        print("\n".join(lines[offset:offset + page_lines]))
        if offset + page_lines < len(lines):
            if input("Enter para continuar, q para volver: ").strip().lower() == "q":
                return False
    return True


def _show_pdf_word_counts(payload):
    data = payload.get("datos") or {}
    totals = data.get("conteo_palabras")
    if not totals:
        print_wrapped("Este PDF se guardó sin conteos de palabras. Actualízalo con la opción 4.")
        return

    rows = []
    for label, counts in [
        *[(str(page["pagina"]), page.get("conteo_palabras", {})) for page in data.get("paginas", [])],
        ("TOTAL", totals),
    ]:
        original = counts.get("original_capa_texto")
        extracted = counts.get("extraidas_texto")
        difference = counts.get("diferencia")
        original_label = str(original) if original is not None else "N/D"
        extracted_label = str(extracted) if extracted is not None else "N/D"
        difference_label = f"{difference:+d}" if difference is not None else "N/D"
        rows.append([label, original_label, extracted_label, difference_label])
    text = "Comparación de palabras por página:\n"
    text += format_table(["Página", "Original (capa PDF)", "Extraídas", "Diferencia"], rows)
    text += "\n\n" + wrap_text(totals["metodo"])
    text += "\n" + wrap_text("N/D: no se pudo obtener un conteo original verificable de esa página.")
    _print_paginated(text)


def _format_pdf_page(document, payload, page, index, page_count):
    width = terminal_width()
    page_number = page.get("pagina", index + 1)
    counts = page.get("conteo_palabras") or {}
    original = counts.get("original_capa_texto")
    extracted = counts.get("extraidas_texto", len(page.get("texto", "").split()))
    difference = counts.get("diferencia")
    lines = [
        "=" * width,
        wrap_text(f"{document['archivo']} | PÁGINA {page_number}/{page_count}", width),
        "=" * width,
        wrap_text(f"Original: {document['ruta']}", width),
        wrap_text(f"Palabras originales (capa PDF): {original if original is not None else 'N/D'}", width),
        wrap_text(f"Extraídas (texto guardado): {extracted} | Diferencia: {f'{difference:+d}' if difference is not None else 'N/D'}", width),
        "",
        wrap_text("TEXTO EXTRAÍDO · VISTA DE LECTURA", width),
        "-" * width,
        pdf_reading_text(page, width) or wrap_text("[No hay texto extraído para esta página. Revisa las incidencias.]", width),
        "",
        wrap_text("TABLAS DETECTADAS EN ESTA PÁGINA", width),
        "-" * width,
    ]
    tables = page.get("tablas") or []
    if not tables:
        lines.append(wrap_text("No se detectaron tablas. Comprueba el PDF original si esperabas alguna.", width))
    for table_index, table in enumerate(tables, start=1):
        lines.append(wrap_text(f"Tabla {table.get('tabla', table_index)} | Caja en el PDF: {table.get('bbox', 'N/D')}", width))
        rows = table.get("filas", [])
        if table.get('version_indice') == 1:
            lines.append(wrap_text(f"Primera pasada: {table['numero_filas']} filas × {table['numero_columnas']} columnas localizadas. Consulta o extrae su matriz desde la opción 7.", width))
        columns = max((len(row) for row in rows), default=0)
        if columns:
            lines.append(format_table(
                ["Fila", *[f"C{number}" for number in range(1, columns + 1)]],
                [[number, *row] for number, row in enumerate(rows, start=1)],
                width,
            ))

    layout = page.get('maquetacion')
    if layout:
        images = layout['imagenes']
        lines.extend(['', wrap_text('MAQUETACIÓN DE LA PÁGINA', width), '-' * width,
                      wrap_text(f"{len(layout['regiones'])} regiones propuestas · {len(layout['separadores'])} separadores visibles · {images['sin_clasificar']} imágenes sin clasificar.", width),
                      wrap_text('Usa m para leer las subpartes o abrir el mapa visual.', width)])

    lines.extend(["", wrap_text("INCIDENCIAS DE ESTA PÁGINA", width), "-" * width])
    incidents = []
    for item in payload.get("incidencias", []):
        location = item.get("ubicacion", "")
        if location == f"página {page_number}" or location.startswith(f"datos.paginas[{index}]"):
            incidents.append(item)
        elif not location.startswith(("página ", "datos.paginas[")):
            incidents.append(item)
    if not incidents:
        lines.append(wrap_text("Sin incidencias detectadas para esta página.", width))
    for item in incidents:
        lines.append(wrap_text(f"[{item.get('nivel', 'advertencia')}] {item['mensaje']}", width))
        if "representacion_original" in item:
            lines.append(wrap_text(f"Representación original: {item['representacion_original']}", width))
    return "\n".join(lines)


def _open_original_pdf(path, page_number):
    path = Path(path)
    if not path.is_file():
        print_wrapped(f"El PDF original no está disponible: {path}")
        return
    uri = path.resolve().as_uri() + f"#page={page_number}"
    if webbrowser.open(uri, new=2):
        print_wrapped(f"Se solicitó abrir el PDF original en la página {page_number}.")
    else:
        print_wrapped(f"Abre el original manualmente en la página {page_number}: {path}")


def _show_pdf(document, payload, structure_context=None, record_heading=None):
    pages = (payload.get("datos") or {}).get("paginas") or []
    if not pages:
        print_wrapped("No hay páginas extraídas disponibles. Detalle del registro:")
        _print_paginated(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
        return

    introduction = ('Vista del resultado guardado, por página del PDF.\n'
                    'Lectura ajustada a la consola; usa r para ver el texto sin reformatear.\n'
                    'Los conteos corresponden a la extracción guardada; las imágenes requieren OCR.')
    try:
        original_matches = file_hash(document["ruta"]) == payload.get("sha256")
    except OSError as error:
        original_status = f"No se pudo comprobar el archivo original: {error}"
    else:
        if original_matches:
            original_status = "El PDF original coincide con la versión utilizada para esta extracción."
        else:
            original_status = "El original cambió desde la extracción. Usa la opción 4 para actualizar los datos antes de compararlos."

    index = 0
    first_view = True
    while True:
        page = pages[index]
        print()
        heading = '\n'.join(wrap_text(line) for line in ((introduction + '\n' if first_view else '') + original_status).splitlines())
        if record_heading and first_view:
            heading = record_heading + '\n\n' + heading
        if not _print_paginated(_format_pdf_page(document, payload, page, index, len(pages)), heading=heading):
            return
        first_view = False
        while True:
            print_wrapped("\nEnter/n: siguiente | p: anterior | número: ir a página")
            print_wrapped("c: conteos | r: texto sin formato | j: JSON | o: original")
            print_wrapped('m: mapa de separadores y regiones de esta página')
            if structure_context is not None:
                print("s: estructura interna del paper")
            choice = input("Acción (0 para volver): ").strip().lower()
            if choice in ("0", "q"):
                return
            if choice == "j":
                _print_paginated(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
                continue
            if choice == "r":
                _print_paginated(page.get('texto_original', page.get('texto')) or "[No hay texto extraído para esta página.]")
                continue
            if choice == 'm':
                from .page_layout_viewer import show_page_layout
                show_page_layout(document, payload, page)
                break
            if choice == "s" and structure_context is not None:
                from .structure_viewer import show_structure_menu
                show_structure_menu(structure_context[0], paper_id=structure_context[1])
                break
            if choice == "c":
                _show_pdf_word_counts(payload)
                continue
            if choice == "o":
                _open_original_pdf(document["ruta"], page.get("pagina", index + 1))
                continue
            if choice in ("", "n"):
                if index + 1 < len(pages):
                    index += 1
                    break
                print("Estás en la última página.")
            elif choice == "p":
                if index > 0:
                    index -= 1
                    break
                print("Estás en la primera página.")
            elif choice.isdecimal() and 1 <= int(choice) <= len(pages):
                index = int(choice) - 1
                break
            else:
                print_wrapped(f"Selecciona una página entre 1 y {len(pages)} o uno de los comandos indicados.")


def show_database(database_path):
    clear_screen()
    connection = open_database(database_path, readonly=True)
    try:
        projects = list_projects(connection)
        if not projects:
            print("La base de datos está vacía. Extrae un proyecto con la opción 4.")
            pause_screen()
            return
        print_wrapped(f"\nBase de datos: {Path(database_path).resolve()}")
        for number, project in enumerate(projects, start=1):
            print_wrapped(f"{number}. [Proyectos.project_id={project['project_id']}] {project['nombre']}")
            print_wrapped(f"   Papers: {project['papers']} | Data: {project['data']} | Supplements: {project['supplements']}")
            print_wrapped(f"   Carpeta: {project['ruta']}")
        while True:
            choice = input("Proyecto a consultar (0 para volver): ").strip()
            if choice == "0":
                return
            if choice.isdecimal() and 1 <= int(choice) <= len(projects):
                project = projects[int(choice) - 1]
                break
            print("Selecciona un número de la lista.")

        documents = list_documents(connection, project["project_id"])
    finally:
        connection.close()

    while True:
        clear_screen()
        print("Registro de Proyectos:")
        for key in project.keys():
            if key not in ("papers", "data", "supplements"):
                print_wrapped(f"  {key}: {project[key]}")
        print_wrapped(f"\nArchivos de {project['nombre']}:")
        for number, (table, document) in enumerate(documents, start=1):
            status = document["estado_extraccion"] or "sin contenido JSON"
            print_wrapped(f"{number}. [{table}.id={document['id']}] {document['archivo']} | {status} | {document['bytes_contenido'] or 0} bytes")
            print_wrapped(f"   Ruta: {document['ruta']}")
        print_wrapped("Selecciona un archivo para ver el resultado extraído.")
        choice = input("Archivo (i: informe, 0: volver): ").strip().lower()
        if choice == "0":
            return
        if choice == "i":
            report = Path(database_path).resolve().parent / "reports" / f"project_{project['project_id']}_last.json"
            if report.is_file():
                if _print_paginated(report.read_text(encoding="utf-8")):
                    pause_screen()
            else:
                print("No hay un informe guardado para este proyecto.")
                pause_screen()
            continue
        if not choice.isdecimal() or not 1 <= int(choice) <= len(documents):
            print("Selecciona un archivo de la lista.")
            pause_screen()
            continue
        table, document = documents[int(choice) - 1]
        connection = open_database(database_path, readonly=True)
        try:
            document = get_document_by_id(connection, table, document["id"])
        finally:
            connection.close()
        if document is None:
            print("El registro ya no está disponible.")
            pause_screen()
            continue
        record_heading = wrap_text(f'Registro de {table}:') + '\n' + '\n'.join(
            wrap_text(f'{key}: {value}') for key, value in document.items() if key != 'contenido'
        )
        payload = parse_content(document)
        if payload is not None and payload.get("formato") == ".pdf":
            _show_pdf(document, payload, (database_path, document["id"]) if table == "Papers" else None, record_heading)
            continue
        text = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) if payload is not None else (document["contenido"] or "NULL")
        if _print_paginated(text, heading=record_heading + '\n\nContenido almacenado:'):
            pause_screen()
