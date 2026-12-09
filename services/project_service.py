"""Relectura y eliminación respaldada de proyectos, conservando el dataset."""

from datetime import datetime, timezone
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from storage.project_repository import project_summary, remove_project_records
from storage.repository import open_database
from .ingestion import ingest_project


def get_project_summary(database_path, project_id):
    connection = open_database(database_path, readonly=True)
    try:
        return project_summary(connection, project_id)
    finally:
        connection.close()


def reread_project(database_path, project_id, progress=print):
    summary = get_project_summary(database_path, project_id)
    return ingest_project(summary['proyecto']['ruta'], database_path, progress, force=True)


def _contained(path, root):
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError(f'La ruta de respaldo o exportación queda fuera del directorio permitido: {path}')


def delete_project(database_path, project_id, *, expected=None):
    """Respalda SQLite y traslada las salidas antes de confirmar la eliminación."""
    database = Path(database_path).resolve()
    root = database.parent
    connection = open_database(database)
    moved = []
    try:
        summary = project_summary(connection, project_id)
        project_id = summary['proyecto']['project_id']
        if expected is not None and summary != expected:
            raise ValueError('Los registros del proyecto cambiaron. Revisa el resumen antes de eliminarlo.')
        version = connection.execute('PRAGMA data_version').fetchone()[0]
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        backup = root / 'backups' / f'deleted_project_{project_id}_{stamp}'
        _contained(backup, root)
        exports = root / 'exports' / f'proyecto_{project_id}'
        report = root / 'reports' / f'project_{project_id}_last.json'
        transfers = [(source, backup / target) for source, target in ((exports, 'exports'), (report, 'informe.json')) if source.exists()]
        for source, target in transfers:
            _contained(source, root / ('exports' if source == exports else 'reports'))
            _contained(source, root)
            _contained(target, backup)
        backup.mkdir(parents=True, exist_ok=False)
        with closing(sqlite3.connect(backup / 'database.db')) as destination:
            connection.backup(destination)
        manifest = {'tipo': 'respaldo_previo_a_eliminar_proyecto', 'creado_en': stamp,
                    'base_original': str(database), **summary,
                    'archivos': [{'origen': str(source), 'respaldo': str(target)} for source, target in transfers],
                    'restauracion': 'La base es una copia completa anterior a la operación. Para restaurarla también deben devolverse las salidas a sus rutas originales. La carpeta del dataset no se modifica.'}
        (backup / 'respaldo.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        connection.execute('BEGIN IMMEDIATE')
        if connection.execute('PRAGMA data_version').fetchone()[0] != version or project_summary(connection, project_id) != summary:
            raise ValueError('La base de datos cambió durante el respaldo; no se eliminó el proyecto. Reintenta desde el resumen actualizado.')
        remove_project_records(connection, project_id)
        if connection.execute('PRAGMA foreign_key_check').fetchone() is not None:
            raise ValueError('La operación dejaría referencias inconsistentes; se cancela la eliminación.')
        for source, target in transfers:
            _contained(source, root)
            _contained(target, backup)
            source.rename(target)
            moved.append((source, target))
        connection.commit()
        return {'proyecto': summary['proyecto'], 'eliminados': summary['registros'], 'respaldo': str(backup)}
    except BaseException:
        connection.rollback()
        failures = []
        for source, target in reversed(moved):
            try:
                _contained(source, root)
                _contained(target, root)
                target.rename(source)
            except (OSError, ValueError) as error:
                failures.append(str(error))
        if failures:
            raise OSError('Se conservó el proyecto en SQLite, pero algunas salidas permanecen en el respaldo: ' + '; '.join(failures))
        raise
    finally:
        connection.close()
