"""Segunda pasada reanudable sobre las regiones de un único paper."""

import json

from extractors.dispatcher import file_hash
from extractors.pdf_table_extractor import extract_indexed_table, is_indexed_table
from storage.repository import open_database
from storage.table_repository import (
    get_table_extraction, list_table_blocks, save_table_extraction, table_context,
)
from .table_service import source_path


def run_second_pass(database_path, paper_id, structure_id=None, block_ids=None, progress=print):
    """Reutiliza resultados completos y reintenta solo índices pendientes o fallidos."""
    connection = open_database(database_path)
    report = {'paper_id': paper_id, 'extraidas': 0, 'reutilizadas': 0, 'anteriores': 0, 'errores': 0, 'tablas': []}
    try:
        tables = list_table_blocks(connection, paper_id, structure_id)
        if block_ids is not None:
            selected = set(block_ids)
            if not selected.issubset({table['bloque_id'] for table in tables}):
                raise ValueError('La selección contiene tablas de otro paper o de otra versión de estructura.')
            tables = [table for table in tables if table['bloque_id'] in selected]
        pending = []
        for table in tables:
            context = table_context(connection, table['bloque_id'])
            index = json.loads(context['datos'])
            if not is_indexed_table(index):
                if index.get('filas'):
                    report['anteriores'] += 1
                    report['tablas'].append({'bloque_id': context['bloque_id'], 'estado': 'guardada'})
                else:
                    error = 'El bloque no tiene un índice compatible. Ejecuta la primera pasada con la opción 4.'
                    report['errores'] += 1
                    report['tablas'].append({'bloque_id': context['bloque_id'], 'estado': 'error', 'error': error})
                    progress(error)
                continue
            existing = get_table_extraction(connection, context)
            if existing and existing['estado'] == 'extraida':
                report['reutilizadas'] += 1
                report['tablas'].append({'bloque_id': context['bloque_id'], 'estado': 'reutilizada'})
            else:
                pending.append((context, index))
        progress(f"Segunda pasada · paper {paper_id}: {len(pending)} pendientes o fallidas; {report['reutilizadas']} reutilizadas; {report['anteriores']} de extracciones anteriores.")
        if not pending:
            return report

        def save_result(context, data=None, error=''):
            record = save_table_extraction(connection, context, data, error)
            if record['estado'] == 'extraida' and data is None:
                report['reutilizadas'] += 1
                report['tablas'].append({'bloque_id': context['bloque_id'], 'estado': 'reutilizada', 'extraccion_id': record['extraccion_id']})
                progress(f"Bloque {context['bloque_id']} · se reutiliza una extracción ya completada.")
                return
            report['errores' if error else 'extraidas'] += 1
            report['tablas'].append({'bloque_id': context['bloque_id'], 'pagina': context['pagina'],
                                     'estado': record['estado'], 'error': error, 'extraccion_id': record['extraccion_id']})
            progress(f"Bloque {context['bloque_id']} · página {context['pagina']} · " +
                     (f"error: {error}" if error else f"{data['numero_filas']} filas × {data['numero_columnas']} columnas · guardada en ExtraccionesTabla {record['extraccion_id']}"))

        try:
            import pymupdf
            path = source_path(pending[0][0])
            document = pymupdf.open(path)
        except Exception as error:
            for context, _ in pending:
                save_result(context, error=f'{type(error).__name__}: {error}')
            return report
        with document:
            if document.needs_pass:
                for context, _ in pending:
                    save_result(context, error='El PDF requiere contraseña.')
                return report
            pages = {}
            source_error = ''
            for number, (context, index) in enumerate(pending, 1):
                progress(f"Segunda pasada [{number}/{len(pending)}] · {context['proyecto']} / {context['archivo_pdf']} · página {context['pagina']} · región {index['bbox']}")
                if source_error:
                    save_result(context, error=source_error)
                    continue
                data = None
                error_text = ''
                try:
                    page_number = context['pagina']
                    if not 1 <= page_number <= len(document):
                        raise ValueError('La página indexada no existe en el PDF.')
                    if page_number not in pages:
                        pages[page_number] = document[page_number - 1]
                    data = extract_indexed_table(pages[page_number], index)
                except Exception as error:
                    error_text = f'{type(error).__name__}: {error}'
                try:
                    if file_hash(path) != context['sha256_fuente']:
                        raise ValueError('El PDF cambió durante la segunda pasada. Ejecuta la opción 4 para indexarlo de nuevo.')
                except Exception as error:
                    source_error = error_text = f'{type(error).__name__}: {error}'
                    data = None
                save_result(context, data=None if error_text else data, error=error_text)
        return report
    finally:
        connection.close()
