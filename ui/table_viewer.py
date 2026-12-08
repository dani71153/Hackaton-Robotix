"""Visualización y archivado individual de tablas del texto ya extraído."""

import json
from pathlib import Path
import sqlite3
import webbrowser

from services.structure_service import generate_for_paper
from services.table_service import archive_table, load_table, verify_archive
from storage.repository import open_database
from storage.table_repository import list_archives, list_table_blocks, set_review
from storage.structure_repository import list_structures
from .console_formatting import format_table, panel, print_wrapped
from .database_viewer import _open_original_pdf, _print_paginated


ROWS_PER_PAGE = 8
COLUMNS_PER_PAGE = 3


def _preview(context, candidate, row_start=0, column_start=0, record=None):
    rows = candidate['filas']
    row_end = min(len(rows), row_start + ROWS_PER_PAGE)
    columns = candidate['numero_columnas']
    column_end = min(columns, column_start + COLUMNS_PER_PAGE)
    overview = [
        f"{context['proyecto']} · {context['archivo_pdf']}",
        f"Página {context['pagina']} · Bloque B{context['bloque_id']:04d} · Estructura v{context['version_estructura']}",
        'Origen: tabla de la extracción guardada del paper',
        f"{len(rows)} filas × {columns} columnas · {len(candidate['incidencias'])} avisos de revisión",
        f"Filas {row_start + 1}–{row_end} · Columnas {column_start + 1}–{column_end}",
        f"Archivo: revisión {record['revision']} · {record['estado_revision']}" if record else 'Vista de trabajo · pendiente de archivar',
    ]
    table_rows = [[row_number + 1, *[rows[row_number][column] if column < len(rows[row_number]) else None for column in range(column_start, column_end)]] for row_number in range(row_start, row_end)]
    text = panel('TABLA DEL TEXTO EXTRAÍDO', '\n'.join(overview))
    text += '\n\n' + format_table(['Fila', *[f'C{column + 1}' for column in range(column_start, column_end)]], table_rows)
    text += '\n\n' + panel('REVISIÓN',
        'No se supone que la primera fila sea un encabezado. NULL indica una celda sin valor. '
        'Consulta m para ver los avisos y o para comparar con el PDF. '
        'Se conservan las filas y columnas de esta tabla tal como fueron extraídas.')
    return text


def _choose_history(database_path, block_id):
    connection = open_database(database_path, readonly=True)
    try:
        records = list_archives(connection, block_id, saved_only=True)
    finally:
        connection.close()
    if not records:
        print('Esta tabla de la extracción guardada todavía no tiene archivados.')
        return None
    for number, record in enumerate(records, 1):
        print_wrapped(f"{number}. Revisión {record['revision']} · Tabla extraída · {record['estado_revision']}")
    choice = input('Revisión (0 para cancelar): ').strip()
    return records[int(choice) - 1] if choice.isdecimal() and 1 <= int(choice) <= len(records) else None


def _work_table(database_path, block_id):
    context, candidate = load_table(database_path, block_id)
    record = None
    row_start = column_start = 0
    while True:
        if not _print_paginated(_preview(context, candidate, row_start, column_start, record)):
            return
        while True:
            print_wrapped('\nLEER n/p: filas siguientes/anteriores | >/<: columnas')
            print_wrapped('REVISAR m: avisos | o: PDF original')
            print_wrapped('ARCHIVO e: archivar | h: historial | i: recorte PNG | s: revisión | 0: volver')
            choice = input('Acción de tabla: ').strip().lower()
            if choice in ('0', 'q'):
                return
            try:
                if choice in ('n', 'p', '>', '<'):
                    if choice == 'n':
                        row_start = min(row_start + ROWS_PER_PAGE, ((len(candidate['filas']) - 1) // ROWS_PER_PAGE) * ROWS_PER_PAGE)
                    elif choice == 'p':
                        row_start = max(0, row_start - ROWS_PER_PAGE)
                    elif choice == '>':
                        column_start = min(column_start + COLUMNS_PER_PAGE, ((candidate['numero_columnas'] - 1) // COLUMNS_PER_PAGE) * COLUMNS_PER_PAGE)
                    else:
                        column_start = max(0, column_start - COLUMNS_PER_PAGE)
                    break
                if choice == 'm':
                    text = '\n'.join(candidate['incidencias']) or 'Sin incidencias estructurales detectadas; requiere revisión visual.'
                    text += f"\n\nRegión PDF: {candidate['bbox']}\nMétodo: {candidate['metodo']}\nSHA-256 fuente: {context['sha256_fuente']}"
                    if record:
                        manifest = json.loads(record['manifiesto'])
                        text += f"\n\nArchivado: {manifest['estado_archivo']}\nEstado de revisión: {record['estado_revision']}"
                        text += '\n' + '\n'.join(manifest['incidencias_archivo'])
                        if record['nota_revision']:
                            text += f"\nNota de revisión: {record['nota_revision']}"
                    _print_paginated(panel('AVISOS Y PROCEDENCIA', text))
                    continue
                if choice == 'o':
                    _open_original_pdf(context['ruta_pdf'], context['pagina'])
                    continue
                if choice == 'e':
                    record, created = archive_table(database_path, block_id, candidate)
                    manifest = json.loads(record['manifiesto'])
                    print_wrapped(f"Archivo {'creado' if created else 'reutilizado'}: TablasArchivadas.tabla_id={record['tabla_id']} · revisión {record['revision']}")
                    print_wrapped(f"Carpeta: {record['ruta_archivo']}")
                    print_wrapped('Archivos: ' + ', '.join(manifest['archivos']) + ', manifiesto.json')
                    for incident in manifest['incidencias_archivo']:
                        print_wrapped(incident)
                    break
                if choice == 'h':
                    selected = _choose_history(database_path, block_id)
                    if selected:
                        record, candidate = selected, json.loads(selected['datos_json'])
                        row_start = column_start = 0
                        break
                    continue
                if choice == 'i':
                    if record is None:
                        print('Archiva primero esta tabla con e para disponer del recorte de referencia.')
                    else:
                        manifest = verify_archive(record)
                        if 'original.png' in manifest['archivos']:
                            webbrowser.open((Path(record['ruta_archivo']) / 'original.png').resolve().as_uri(), new=2)
                        else:
                            print('Esta revisión se archivó sin recorte; consulta sus incidencias con m y el manifiesto.')
                    continue
                if choice == 's':
                    if record is None:
                        print('Archiva primero la tabla con e para registrar su revisión.')
                        continue
                    state = input('Estado (1: revisado, 2: pendiente, 0: cancelar): ').strip()
                    if state not in ('1', '2'):
                        continue
                    note = input('Nota de revisión: ').strip()
                    connection = open_database(database_path)
                    try:
                        set_review(connection, record['tabla_id'], 'revisado' if state == '1' else 'pendiente', note)
                    finally:
                        connection.close()
                    record['estado_revision'] = 'revisado' if state == '1' else 'pendiente'
                    record['nota_revision'] = note
                    print('Revisión registrada manualmente.')
                    break
                print('Selecciona uno de los comandos indicados.')
            except (OSError, ValueError, ImportError, sqlite3.Error) as error:
                print_wrapped(f'No se pudo completar la operación: {error}')


def show_table_menu(database_path):
    connection = open_database(database_path)
    try:
        papers = [dict(row) for row in connection.execute('''
            SELECT p.id, p.archivo, pr.nombre AS proyecto FROM Papers p
            JOIN Proyectos pr ON pr.project_id = p.project_id ORDER BY pr.nombre, p.id
        ''')]
    finally:
        connection.close()
    if not papers:
        print('Primero extrae un proyecto con la opción 4.')
        return
    for number, paper in enumerate(papers, 1):
        print_wrapped(f"{number}. {paper['proyecto']} / {paper['archivo']}")
    choice = input('Paper para trabajar sus tablas (0 para volver): ').strip()
    if choice == '0':
        return
    if not choice.isdecimal() or not 1 <= int(choice) <= len(papers):
        print('Selecciona un paper de la lista.')
        return
    paper = papers[int(choice) - 1]
    structure, _ = generate_for_paper(database_path, paper['id'])
    structure_id = structure['estructura_id']
    while True:
        connection = open_database(database_path, readonly=True)
        try:
            tables = list_table_blocks(connection, paper['id'], structure_id)
        finally:
            connection.close()
        if not tables:
            print('La extracción guardada de este paper no contiene tablas. Revisa su contenido con la opción 5.')
            return
        rows = []
        for number, table in enumerate(tables, 1):
            data = json.loads(table['datos'])
            rows.append([number, table['pagina'], len(data['filas']), max(map(len, data['filas']), default=0), table['revisiones']])
        print(panel('TABLAS DEL TEXTO EXTRAÍDO', f"{paper['proyecto']}\nEstructura ID {structure_id}\n{len(tables)} tablas guardadas. Selecciona una para visualizarla y archivarla individualmente."))
        print(format_table(['Tabla', 'Página', 'Filas', 'Columnas', 'Archivos'], rows))
        choice = input('Tabla a trabajar (v: versión de estructura, 0: volver): ').strip().lower()
        if choice == '0':
            return
        if choice == 'v':
            connection = open_database(database_path, readonly=True)
            try:
                versions = list_structures(connection, paper['id'])
            finally:
                connection.close()
            for number, version in enumerate(versions, 1):
                print_wrapped(f"{number}. Estructura v{version['version']} · ID {version['estructura_id']} · {'activa' if version['activa'] else 'histórica'}")
            selected = input('Versión (0 para cancelar): ').strip()
            if selected.isdecimal() and 1 <= int(selected) <= len(versions):
                structure_id = versions[int(selected) - 1]['estructura_id']
            continue
        if choice.isdecimal() and 1 <= int(choice) <= len(tables):
            _work_table(database_path, tables[int(choice) - 1]['bloque_id'])
        else:
            print('Selecciona una tabla de la lista.')
