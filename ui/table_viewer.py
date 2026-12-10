"""Visualización y archivado individual de tablas del texto ya extraído."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import webbrowser

from services.structure_service import generate_for_paper
from services.table_extraction_service import run_second_pass
from services.table_service import archive_table, load_table, source_path, verify_archive
from storage.repository import open_database
from storage.table_repository import list_archives, list_table_blocks, set_review, table_context, table_status
from storage.structure_repository import list_structures
from structure.table_structure import organize_table
from .console_formatting import clear_screen, format_table, panel, pause_screen, print_wrapped, terminal_width, wrap_text
from .database_viewer import _open_original_pdf, _print_paginated


def _display_rows(candidate, original=False):
    if original:
        return candidate.get('filas_indice', candidate['filas'])
    organized = candidate.get('tabla_organizada')
    if not organized and candidate.get('ficha'):
        organized = organize_table(candidate['filas'], candidate['ficha'])
    return organized['filas'] if organized else candidate['filas']


def _preview(context, candidate, record=None, original=False):
    rows = _display_rows(candidate, original)
    columns = candidate['numero_columnas']
    profile = candidate.get('ficha')
    width = terminal_width(max_width=None)
    title = (profile.get('titulo') or {}).get('texto') if profile else None
    overview = [title or context['archivo_pdf'],
                f"{context['archivo_pdf']} · Página {context['pagina']} · {len(rows)} filas {'del índice' if original else 'de datos'} × {columns} columnas · {len(candidate['incidencias'])} avisos"]
    if original:
        overview.insert(0, 'MATRIZ ORIGINAL DEL ÍNDICE')
    if record:
        overview.append(f"Revisión {record['revision']} · {record['estado_revision']}")
    if not profile:
        overview.append('Archivado anterior sin ficha; usa a para prepararla.')
    table_rows = [[row_number, *[row[column] if column < len(row) else None for column in range(columns)]]
                  for row_number, row in enumerate(rows, 1)]
    organized = candidate.get('tabla_organizada') or {}
    if not original and organized.get('vista'):
        contexts = {item['contexto_id']: item for item in organized['contextos']}
        table_rows = []
        for event in organized['vista']:
            if event['tipo'] == 'dato':
                index = event['registro']
                row = organized['registros'][index]
                table_rows.append([index + 1, row['medida'], *row['valores']])
            else:
                item = contexts[event['contexto_id']]
                label = item['texto'] if item['tipo'] == 'grupo' else '↳ ' + item['texto']
                table_rows.append(['', label, *[''] * (columns - 1)])
        overview.append('Modelos y variables como rótulos; medidas numeradas · f: procedencia y asociaciones')
    text = '\n'.join(wrap_text(line, width) for line in overview)
    labels = [f'C{column + 1}' for column in range(columns)]
    if not original and profile and profile['encabezados']['estado'] == 'propuesto':
        labels = [column['texto'] for column in profile['encabezados']['columnas']]
    text += '\n\n' + format_table(['Fila', *labels], table_rows, width=width)
    return text


def _profile_text(candidate, context=None):
    profile = candidate.get('ficha')
    if not profile:
        return panel('FICHA DE TABLA', 'Este archivado es anterior al organizador. Usa a para preparar una ficha nueva desde Bloques; el archivado anterior se conserva.')
    title = profile['titulo']
    intro = ['Título propuesto: ' + (title or {}).get('texto', 'pendiente'),
             'Sección: ' + (' > '.join(section['titulo_original'] for section in profile['secciones']) or 'sin asignar'),
             f"Organizador v{profile['version']} · asociaciones pendientes de revisión"]
    if context:
        intro.extend([f"{context['proyecto']} · {context['archivo_pdf']} · Página {context['pagina']}",
                      f"Bloque B{context['bloque_id']:04d} · Estructura v{context['version_estructura']}"])
    if title:
        evidence = title['evidencia']
        intro.append(f"Fuente del título: bloque {evidence['bloque_id']}" +
                     (f" · F{evidence['fila']}C{evidence['columna']}" if 'fila' in evidence else ''))
    output = [panel('FICHA DE TABLA', '\n'.join(intro))]
    headers = profile['encabezados']
    output.append(panel('ENCABEZADOS', f"Estado: {headers['estado']}\nFilas propuestas: {', '.join(map(str, headers['filas'])) or 'pendientes'}"))
    output.append(format_table(['Columna', 'Etiqueta propuesta', 'Celdas fuente'], [
        [f"C{column['columna']}", column['texto'], ', '.join(f"F{cell['fila']}C{cell['columna']}" for cell in column['celdas']) or 'sin identificar']
        for column in headers['columnas']
    ]))
    if headers.get('grupos'):
        output.append(panel('GRUPOS DE ENCABEZADOS', '\n'.join(
            group['texto'] + ': ' + ', '.join(f'C{column}' for column in group['columnas']) for group in headers['grupos']
        )))
    output.append(panel('CUERPO PROVISIONAL', f"Filas fuente: {', '.join(map(str, profile['filas_cuerpo'])) or 'ninguna'}\nLa matriz completa permanece intacta, incluidos títulos y encabezados."))
    segmentation = profile.get('segmentacion')
    if segmentation:
        contexts = {item['contexto_id']: item for item in segmentation['contextos']}
        output.append(panel('SEPARACIÓN DE ENCABEZADOS Y CUERPO',
            'Respaldo por posición, tipografía y sangría.\n'
            f"Filas físicas compartidas por encabezado y contexto: {', '.join(map(str, segmentation['filas_mixtas'])) or 'ninguna'}\n"
            'Asociaciones propuestas; se conservan los fragmentos y coordenadas fuente en la ficha.'))
        output.append(format_table(['Contexto', 'Tipo', 'Texto', 'Fila fuente', 'Grupo padre'], [
            [item['contexto_id'], item['tipo'], item['texto'], item['fila_fuente'], item['padre_id'] or '']
            for item in segmentation['contextos']
        ]))
        output.append(format_table(['Fila fuente', 'Modelo', 'Variable', 'Medida'], [
            [row['fila_fuente'], contexts[row['grupo_id']]['texto'], contexts[row['variable_id']]['texto'], row['medida']]
            for row in segmentation['registros']
        ]))
    if profile.get('filas_vacias'):
        output.append(panel('FILAS VACÍAS DEL ÍNDICE', ', '.join(map(str, profile['filas_vacias'])) + '\nSe conservan en la matriz original y quedan fuera del cuerpo de datos.'))
    if profile.get('medidas_encabezado'):
        output.append(panel('MEDIDAS Y UNIDADES DEL ENCABEZADO', '\n'.join(
            measure['texto'] + ': ' + ', '.join(f'C{column}' for column in measure['columnas'])
            for measure in profile['medidas_encabezado']
        )))
    if profile.get('filas_sin_clasificar'):
        output.append(panel('FILAS SIN CLASIFICAR', '\n'.join(
            f"F{number}: " + ' | '.join('NULL' if cell is None else str(cell) for cell in candidate['filas'][number - 1])
            for number in profile['filas_sin_clasificar']
        )))
    if profile['notas']:
        output.extend(panel(f"NOTA PROPUESTA {index} · BLOQUE {note['evidencia']['bloque_id']}", note['texto_original'])
                      for index, note in enumerate(profile['notas'], 1))
    else:
        output.append(panel('NOTAS', 'No se asociaron notas con evidencia suficiente en esta página.'))
    if profile['unidades']:
        output.append(format_table(['Unidad literal', 'Celda'], [
            [unit['texto'], f"F{unit['fila']}C{unit['columna']}"] for unit in profile['unidades']
        ]))
    else:
        output.append(panel('UNIDADES', 'No se identificaron menciones explícitas de unidades en las celdas.'))
    check = profile['verificacion']
    body_check = check.get('cuerpo', check)
    dimensions_status = 'no declaradas' if check['dimensiones_coinciden'] is None else ('coinciden' if check['dimensiones_coinciden'] else 'no coinciden')
    output.append(panel('VERIFICACIÓN',
        f"Cuerpo: {body_check['numero_filas']} filas × {body_check['numero_columnas']} columnas\n"
        f"NULL en datos: {body_check['celdas_nulas']} · cadenas vacías: {body_check['cadenas_vacias']} · posiciones ausentes: {body_check['celdas_ausentes']}\n"
        f"Matriz completa: {check['numero_filas']} filas × {check['numero_columnas']} columnas, incluidos metadatos\n"
        f"Dimensiones declaradas: {dimensions_status}\n" +
        ('\n'.join(check['incidencias']) or 'Sin incidencias automáticas; pendiente de revisión visual.')))
    output.append(panel('CRITERIO', profile['criterio']))
    return '\n\n'.join(output)


def _review_matrix(database_path, block_id, candidate, source, note):
    from ia_integration.table_evidence import evidence_candidate
    from storage.structure_repository import _atomic

    if source['tabla_registro']!='TablasArchivadas':
        record, _ = archive_table(database_path,block_id,candidate)
        archive_id = record['tabla_id']
    else:
        archive_id = source['registro_id']
    with closing(open_database(database_path)) as connection, _atomic(connection,'approve_guided_table'):
        context, current, provenance = evidence_candidate(connection,block_id)
        if (current!=candidate or provenance['tabla_registro']!='TablasArchivadas'
                or provenance['registro_id']!=archive_id):
            raise ValueError('La matriz cambió durante la revisión. Vuelve a abrirla antes de aprobarla.')
        source_path(context)
        set_review(connection,archive_id,'revisado',note)


def review_paper_tables(database_path, paper_id, structure_id):
    """Pide una decisión humana por cada matriz que usaría la verificación."""
    from ia_integration.table_evidence import evidence_candidate

    approved=0
    unavailable=[]
    with closing(open_database(database_path,readonly=True)) as connection:
        tables=list_table_blocks(connection,paper_id,structure_id)
    for number,table in enumerate(tables,1):
        block_id=table['bloque_id']
        try:
            with closing(open_database(database_path,readonly=True)) as connection:
                context,candidate,source=evidence_candidate(connection,block_id)
        except (ValueError,TypeError,KeyError) as error:
            unavailable.append(f"Página {table['pagina']} · bloque {block_id} · {error}")
            continue
        if source['estado_revision']=='revisado':
            approved+=1
            continue
        heading=f'Paso 2 de 6 · Validar tabla {number}/{len(tables)} · {context["proyecto"]}'
        _print_paginated(_preview(context,candidate),heading=heading)
        while True:
            print_wrapped(f'Bloque {block_id} · página {context["pagina"]}. Compara los encabezados y valores con el PDF original.')
            print('1. Abrir PDF original · 2. Volver a ver la matriz · 3. Ver encabezados y avisos\n'
                  '4. Confirmar que la tabla coincide · 0. Dejar pendiente y pausar la revisión')
            choice=input('Validar tabla: ').strip()
            if choice=='0':
                return {'continuar':False,'revisadas':approved,'sin_matriz':len(unavailable)}
            if choice=='1':
                _open_original_pdf(source_path(context),context['pagina'])
            elif choice=='2':
                _print_paginated(_preview(context,candidate),heading=heading)
            elif choice=='3':
                _print_paginated(_profile_text(candidate,context),heading=heading)
            elif choice=='4':
                note=input('Nota de revisión (Enter para guardar sin nota): ').strip()
                try:
                    _review_matrix(database_path,block_id,candidate,source,note)
                except (OSError,ValueError,sqlite3.Error) as error:
                    print_wrapped(f'La tabla sigue pendiente. {error}')
                    continue
                approved+=1
                break
            else:
                print('Selecciona una opción del 0 al 4.')
    if unavailable:
        print(panel('TABLAS SIN MATRIZ DISPONIBLE','\n'.join(unavailable)))
        print_wrapped('Puedes continuar con las matrices validadas y el texto del paper. Estas tablas no aportarán celdas como evidencia.')
        choice=input('¿Continuar con lo disponible? [s/N]: ').strip().lower()
        if choice not in ('s','si','sí'):
            return {'continuar':False,'revisadas':approved,'sin_matriz':len(unavailable)}
    return {'continuar':True,'revisadas':approved,'sin_matriz':len(unavailable)}


def _choose_history(database_path, block_id):
    clear_screen()
    connection = open_database(database_path, readonly=True)
    try:
        records = list_archives(connection, block_id, saved_only=True)
    finally:
        connection.close()
    if not records:
        print('Esta tabla de la extracción guardada todavía no tiene archivados.')
        pause_screen()
        return None
    for number, record in enumerate(records, 1):
        print_wrapped(f"{number}. Revisión {record['revision']} · Tabla extraída · {record['estado_revision']}")
    choice = input('Revisión (0 para cancelar): ').strip()
    return records[int(choice) - 1] if choice.isdecimal() and 1 <= int(choice) <= len(records) else None


def _work_table(database_path, block_id):
    clear_screen()
    connection = open_database(database_path)
    try:
        context = table_context(connection, block_id)
        state = table_status(connection, context)
    finally:
        connection.close()
    if state in ('pendiente', 'error'):
        report = run_second_pass(database_path, context['paper_id'], context['estructura_id'], [block_id], print_wrapped)
        if report['errores']:
            print_wrapped('La tabla sigue pendiente de extracción. Puedes reintentarla; el detalle del error queda guardado.')
            pause_screen()
            return
    context, candidate = load_table(database_path, block_id)
    record = None
    original = False
    while True:
        clear_screen()
        print(_preview(context, candidate, record, original))
        while True:
            print_wrapped('\nVER t: tabla completa | f: ficha | d: cuerpo/original | m: avisos | o: PDF')
            print_wrapped('e: archivar | h: historial | i: recorte | s: revisión | a: actualizar ficha | 0: volver')
            choice = input('Acción de tabla: ').strip().lower()
            if choice in ('0', 'q'):
                return
            try:
                if choice == 't':
                    break
                if choice == 'd':
                    original = not original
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
                    if not _print_paginated(panel('AVISOS Y PROCEDENCIA', text)):
                        break
                    continue
                if choice == 'f':
                    if not _print_paginated(_profile_text(candidate, context)):
                        break
                    continue
                if choice == 'a':
                    context, candidate = load_table(database_path, block_id)
                    record = None
                    original = False
                    break
                if choice == 'o':
                    _open_original_pdf(context['ruta_pdf'], context['pagina'])
                    continue
                if choice == 'e':
                    clear_screen()
                    record, created = archive_table(database_path, block_id, candidate)
                    manifest = json.loads(record['manifiesto'])
                    print_wrapped(f"Archivo {'creado' if created else 'reutilizado'}: TablasArchivadas.tabla_id={record['tabla_id']} · revisión {record['revision']}")
                    print_wrapped(f"Carpeta: {record['ruta_archivo']}")
                    print_wrapped('Archivos: ' + ', '.join(manifest['archivos']) + ', manifiesto.json')
                    for incident in manifest['incidencias_archivo']:
                        print_wrapped(incident)
                    pause_screen()
                    break
                if choice == 'h':
                    selected = _choose_history(database_path, block_id)
                    if selected:
                        record, candidate = selected, json.loads(selected['datos_json'])
                        original = False
                    break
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
                    clear_screen()
                    state = input('Estado (1: revisado, 2: pendiente, 0: cancelar): ').strip()
                    if state not in ('1', '2'):
                        break
                    note = input('Nota de revisión: ').strip()
                    connection = open_database(database_path)
                    try:
                        set_review(connection, record['tabla_id'], 'revisado' if state == '1' else 'pendiente', note)
                    finally:
                        connection.close()
                    record['estado_revision'] = 'revisado' if state == '1' else 'pendiente'
                    record['nota_revision'] = note
                    print('Revisión registrada manualmente.')
                    pause_screen()
                    break
                print('Selecciona uno de los comandos indicados.')
            except (OSError, ValueError, ImportError, sqlite3.Error) as error:
                print_wrapped(f'No se pudo completar la operación: {error}')


def show_table_menu(database_path):
    clear_screen()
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
        pause_screen()
        return
    for number, paper in enumerate(papers, 1):
        print_wrapped(f"{number}. {paper['proyecto']} / {paper['archivo']}")
    choice = input('Paper para trabajar sus tablas (0 para volver): ').strip()
    if choice == '0':
        return
    if not choice.isdecimal() or not 1 <= int(choice) <= len(papers):
        print('Selecciona un paper de la lista.')
        pause_screen()
        return
    paper = papers[int(choice) - 1]
    structure, _ = generate_for_paper(database_path, paper['id'])
    structure_id = structure['estructura_id']
    while True:
        clear_screen()
        connection = open_database(database_path, readonly=True)
        try:
            tables = list_table_blocks(connection, paper['id'], structure_id)
            states = {table['bloque_id']: table_status(connection, table) for table in tables}
        finally:
            connection.close()
        if not tables:
            print('La extracción guardada de este paper no contiene tablas. Revisa su contenido con la opción 5.')
            pause_screen()
            return
        rows = []
        for number, table in enumerate(tables, 1):
            data = json.loads(table['datos'])
            matrix = data.get('filas') or []
            rows.append([number, table['pagina'], data.get('numero_filas', len(matrix)),
                         data.get('numero_columnas', max(map(len, matrix), default=0)), states[table['bloque_id']], table['revisiones']])
        print(panel('TABLAS DEL PAPER · DOS PASADAS', f"{paper['proyecto']}\nEstructura ID {structure_id}\n{len(tables)} tablas localizadas. Selecciona una para extraerla o consultar su matriz guardada.\nx extrae las pendientes y reintenta las fallidas; las completas se reutilizan."))
        if 'guardada' in states.values():
            print_wrapped('Las tablas con estado guardada proceden del flujo anterior. La opción 4 prepara un nuevo índice y conserva esta versión en el historial.')
        print(format_table(['Tabla', 'Página', 'Filas', 'Columnas', 'Estado', 'Archivos'], rows))
        choice = input('Tabla (x: segunda pasada, v: versión de estructura, 0: volver): ').strip().lower()
        if choice == '0':
            return
        if choice == 'x':
            clear_screen()
            report = run_second_pass(database_path, paper['id'], structure_id, progress=print_wrapped)
            print_wrapped(f"Segunda pasada terminada: {report['extraidas']} extraídas · {report['reutilizadas']} reutilizadas · {report['errores']} errores.")
            pause_screen()
            continue
        if choice == 'v':
            clear_screen()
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
            pause_screen()
