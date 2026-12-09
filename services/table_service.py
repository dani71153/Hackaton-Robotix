"""Consulta y archivado individual de las tablas de la extracción guardada."""

from copy import deepcopy
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import tempfile

from extractors.dispatcher import file_hash
from extractors.pdf_table_extractor import assess_table, is_indexed_table, render_region
from storage.repository import open_database
from storage.structure_repository import _atomic
from storage.table_repository import create_archive_record, find_archive, finish_archive, get_table_extraction, table_context, table_support
from structure.table_structure import build_table_profile, organize_table


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2) + "\n"


def _stamp(context, candidate):
    result = deepcopy(candidate)
    result.update({key: context[key] for key in ('bloque_id', 'estructura_id', 'paper_id', 'project_id', 'sha256_fuente')})
    result['pagina'] = context['pagina']
    result.update(assess_table(result['filas']))
    return result


def _saved_candidate(connection, context):
    data = json.loads(context['datos'])
    extraction = None
    if is_indexed_table(data):
        extraction = get_table_extraction(connection, context)
        if extraction is None or extraction['estado'] != 'extraida':
            raise ValueError('Esta tabla está pendiente de la segunda pasada. Selecciónala en la opción 7 o usa x para extraer las pendientes.')
        data = json.loads(extraction['datos_json'])
    elif not data.get('filas'):
        raise ValueError('Este bloque no tiene una matriz ni un índice compatible. Ejecuta la opción 4.')
    blocks, sections = table_support(connection, context)
    profile = build_table_profile(context, data, blocks, sections)
    candidate = _stamp(context, {
        'metodo': 'segunda_pasada' if extraction else 'guardado', 'filas': data['filas'], 'bbox': data.get('bbox') or json.loads(context['bbox']),
        'region_solicitada': data.get('bbox') or json.loads(context['bbox']),
        'extractor': data['extractor'] if extraction else 'extracción original guardada en Bloques',
        'ficha': profile,
    })
    if extraction:
        candidate.update({'extraccion_id': extraction['extraccion_id'], 'huella_indice': extraction['huella_indice'],
                          'version_extractor_tablas': extraction['version_extractor']})
        for key in ('filas_indice', 'reconstruccion'):
            if key in data:
                candidate[key] = data[key]
    candidate['tabla_organizada'] = organize_table(candidate['filas'], profile)
    candidate['incidencias'] = profile['verificacion']['incidencias']
    return candidate


def load_table(database_path, block_id):
    connection = open_database(database_path, readonly=True)
    try:
        context = table_context(connection, block_id)
        candidate = _saved_candidate(connection, context)
    finally:
        connection.close()
    return context, candidate


def source_path(context):
    path = Path(context['ruta_pdf'])
    if not path.is_file():
        raise ValueError("El PDF original no está disponible; se conserva la tabla guardada.")
    if file_hash(path) != context['sha256_fuente']:
        raise ValueError("El PDF cambió desde esta extracción. Actualiza el proyecto con la opción 4 o trabaja con la versión guardada.")
    return path


def _write_csv(path, rows):
    with path.open('w', encoding='utf-8-sig', newline='') as destination:
        csv.writer(destination, quoting=csv.QUOTE_ALL, lineterminator='\n').writerows(rows)


def _write_xlsx(path, rows, origin, profile=None):
    import openpyxl
    from openpyxl.styles import Alignment
    from openpyxl.utils import get_column_letter

    workbook = openpyxl.Workbook()
    try:
        sheet = workbook.active
        sheet.title = 'Tabla'
        for row_number, row in enumerate(rows, 1):
            for column, value in enumerate(row, 1):
                cell = sheet.cell(row_number, column, value)
                if isinstance(value, str):
                    if len(value) > 32767:
                        raise ValueError(f'F{row_number}C{column} supera el límite de 32767 caracteres de Excel; consulta JSON o CSV.')
                    cell.data_type = 's'
                    cell.number_format = '@'
                cell.alignment = Alignment(wrap_text=True, vertical='top')
                letter = get_column_letter(column)
                sheet.column_dimensions[letter].width = max(sheet.column_dimensions[letter].width, 12, min(40, len(str(value or '')) + 2))
        metadata = workbook.create_sheet('Origen')
        for row_number, (key, value) in enumerate(origin.items(), 1):
            metadata.cell(row_number, 1, key)
            cell = metadata.cell(row_number, 2, value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))
            cell.data_type = 's'
            cell.alignment = Alignment(wrap_text=True, vertical='top')
        metadata.column_dimensions['A'].width = 25
        metadata.column_dimensions['B'].width = 80
        if profile is not None:
            details = workbook.create_sheet('Ficha')
            entries = [
                ('Versión del organizador', profile['version']),
                ('Título propuesto', (profile['titulo'] or {}).get('texto', 'Pendiente')),
                ('Sección', ' > '.join(section['titulo_original'] for section in profile['secciones']) or 'Sin asignar'),
                ('Estado de encabezados', profile['encabezados']['estado']),
                ('Filas de encabezado propuestas', ', '.join(map(str, profile['encabezados']['filas']))),
                ('Filas de título', ', '.join(map(str, profile['filas_titulo']))),
                ('Filas sin clasificar', ', '.join(map(str, profile.get('filas_sin_clasificar', [])))),
                ('Filas vacías del índice', ', '.join(map(str, profile.get('filas_vacias', [])))),
                ('Filas de cuerpo provisionales', ', '.join(map(str, profile['filas_cuerpo']))),
                ('Criterio', profile['criterio']),
            ]
            entries.extend((f"C{column['columna']}", column['texto']) for column in profile['encabezados']['columnas'])
            entries.extend(('Grupo de encabezados', group['texto'] + ': ' + ', '.join(f'C{column}' for column in group['columnas'])) for group in profile['encabezados'].get('grupos', []))
            entries.extend(('Medida de encabezado', measure['texto'] + ': ' + ', '.join(f'C{column}' for column in measure['columnas'])) for measure in profile.get('medidas_encabezado', []))
            segmentation = profile.get('segmentacion')
            if segmentation:
                entries.append(('Separación de encabezado y cuerpo', 'Respaldo por posición, tipografía y sangría; asociaciones propuestas.'))
                entries.append(('Filas físicas mixtas', ', '.join(map(str, segmentation['filas_mixtas']))))
                contexts = {item['contexto_id']: item for item in segmentation['contextos']}
                entries.extend((f"Contexto {item['contexto_id']} · F{item['fila_fuente']}", item['tipo'] + ': ' + item['texto'])
                               for item in segmentation['contextos'])
                entries.extend((f"Medida · F{row['fila_fuente']}", ' / '.join([
                    contexts[row['grupo_id']]['texto'], contexts[row['variable_id']]['texto'], str(row['medida'])
                ])) for row in segmentation['registros'])
            entries.extend((f'Nota propuesta {index}', note['texto_original']) for index, note in enumerate(profile['notas'], 1))
            entries.extend(('Incidencia', text) for text in profile['verificacion']['incidencias'])
            for row_number, (key, value) in enumerate(entries, 1):
                for column, text in enumerate((key, value), 1):
                    if len(text) > 32767:
                        raise ValueError('Un campo de la ficha supera el límite de Excel; consulta ficha.json.')
                    cell = details.cell(row_number, column, text)
                    cell.data_type = 's'
                    cell.alignment = Alignment(wrap_text=True, vertical='top')
            details.column_dimensions['A'].width = 32
            details.column_dimensions['B'].width = 85
        workbook.save(path)
    finally:
        workbook.close()


def verify_archive(record):
    manifest = json.loads(record['manifiesto'])
    directory = Path(record['ruta_archivo'] or '')
    if not directory.is_dir() or not manifest.get('archivos'):
        raise ValueError("El archivo registrado no está completo en disco. Se conserva su registro; revisa la carpeta de exportación.")
    for name, metadata in manifest['archivos'].items():
        path = (directory / name).resolve()
        if not path.is_relative_to(directory.resolve()) or not path.is_file() or file_hash(path) != metadata['sha256']:
            raise ValueError(f"El archivo {name} falta o cambió. Se conserva el archivado anterior sin sobrescribirlo.")
    manifest_path = directory / 'manifiesto.json'
    if not manifest_path.is_file() or json.loads(manifest_path.read_text(encoding='utf-8')) != manifest:
        raise ValueError("El manifiesto del archivo falta o cambió; no se sobrescribe.")
    return manifest


def archive_table(database_path, block_id, candidate=None):
    connection = open_database(database_path)
    completed_directory = None
    archive_root = Path(database_path).resolve().parent / 'exports'
    try:
        context = table_context(connection, block_id)
        saved = _saved_candidate(connection, context)
        if candidate is not None and _json(candidate) != _json(saved):
            raise ValueError("Solo se archiva la tabla de la extracción guardada con su ficha actual. Usa a para prepararla desde Bloques.")
        candidate = saved
        digest = hashlib.sha256(_json(candidate).encode('utf-8')).hexdigest()
        with _atomic(connection, 'archive_individual_table'):
            existing = find_archive(connection, block_id, candidate['metodo'], digest)
            if existing is not None:
                verify_archive(existing)
                return existing, False
            archive_id, revision = create_archive_record(connection, block_id, candidate, digest)
            directory = (archive_root / f"proyecto_{context['project_id']}" / f"paper_{context['paper_id']}" /
                         f"estructura_{context['estructura_id']}" / f"bloque_{block_id}" / f"revision_{revision}").resolve()
            if not directory.is_relative_to(archive_root.resolve()) or directory.exists():
                raise ValueError("La carpeta de archivado ya existe o queda fuera del destino permitido.")
            directory.parent.mkdir(parents=True, exist_ok=True)
            origin = {
                'tabla_id': archive_id, 'revision': revision, 'bloque_id': block_id,
                'project_id': context['project_id'], 'paper_id': context['paper_id'],
                'estructura_id': context['estructura_id'], 'version_estructura': context['version_estructura'],
                'archivo_pdf': context['archivo_pdf'], 'ruta_pdf': context['ruta_pdf'],
                'pagina': context['pagina'], 'sha256_pdf': context['sha256_fuente'],
                'bbox_original': json.loads(context['bbox']) if context['bbox'] else None,
                'bbox_extraccion': candidate['bbox'], 'metodo': candidate['metodo'], 'estado_revision_al_archivar': 'pendiente',
                'version_organizador': candidate['ficha']['version'],
            }
            if candidate['metodo'] == 'segunda_pasada':
                origin.update({key: candidate[key] for key in ('extraccion_id', 'huella_indice', 'version_extractor_tablas')})
            incidents = []
            with tempfile.TemporaryDirectory(prefix='.export_', dir=directory.parent) as temporary:
                staging = Path(temporary)
                (staging / 'tabla.json').write_text(_json({'origen': origin, 'extraccion': candidate}), encoding='utf-8')
                (staging / 'ficha.json').write_text(_json(candidate['ficha']), encoding='utf-8')
                organized = candidate['tabla_organizada']
                export_rows = [organized['encabezados'], *organized['filas']]
                _write_csv(staging / 'tabla.csv', export_rows)
                try:
                    _write_xlsx(staging / 'tabla.xlsx', export_rows, origin, candidate['ficha'])
                except OSError:
                    raise
                except Exception as error:
                    (staging / 'tabla.xlsx').unlink(missing_ok=True)
                    incidents.append(f"No se pudo producir XLSX: {type(error).__name__}: {error}")
                try:
                    path = source_path(context)
                    render_region(path, context['pagina'], candidate['bbox'], staging / 'original.png')
                    if file_hash(path) != context['sha256_fuente']:
                        raise ValueError("El PDF cambió durante la creación del recorte.")
                except OSError:
                    raise
                except Exception as error:
                    (staging / 'original.png').unlink(missing_ok=True)
                    incidents.append(f"Recorte original no disponible: {type(error).__name__}: {error}")
                files = {path.name: {'sha256': file_hash(path), 'bytes': path.stat().st_size} for path in sorted(staging.iterdir())}
                manifest = {
                    **origin, 'creado_en': datetime.now(timezone.utc).isoformat(),
                    'estado_archivo': 'parcial' if incidents else 'completo',
                    'archivos': files, 'incidencias_archivo': incidents,
                    'incidencias_extraccion': candidate['incidencias'],
                    'convenciones': {
                        'json': 'Representación íntegra; conserva null, cadenas vacías y tipos de celda.',
                        'csv_xlsx': 'Encabezados seguidos de las filas del cuerpo; título y filas sin clasificar se conservan en JSON. '
                                    'Las celdas null y vacías pueden verse iguales. Los textos de XLSX son literales.',
                        'tablas': 'Una revisión corresponde a una región de una página. Las continuaciones no se unen automáticamente.',
                        'ficha': 'Título, encabezados y notas son propuestas con evidencia. El formato de presentación no modifica las celdas originales.',
                    },
                }
                (staging / 'manifiesto.json').write_text(_json(manifest), encoding='utf-8')
                staging.rename(directory)
                completed_directory = directory
            finish_archive(connection, archive_id, directory, manifest)
            record = dict(connection.execute('SELECT * FROM TablasArchivadas WHERE tabla_id = ?', (archive_id,)).fetchone())
        return record, True
    except BaseException:
        # Solo se elimina la carpeta creada y renombrada por esta misma ejecución.
        if completed_directory is not None and completed_directory.is_relative_to(archive_root.resolve()):
            shutil.rmtree(completed_directory)
        raise
    finally:
        connection.close()
