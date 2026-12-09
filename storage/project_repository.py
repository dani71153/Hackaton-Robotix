"""Resumen y eliminación transaccional de un proyecto con sus dependencias."""

from .repository import FILE_TABLES
from .structure_repository import _atomic


_STRUCTURES = 'SELECT e.estructura_id FROM EstructurasPaper e JOIN Papers p ON p.id=e.paper_id WHERE p.project_id=?'
_BLOCKS = f'SELECT bloque_id FROM Bloques WHERE estructura_id IN ({_STRUCTURES})'


def project_summary(connection, project_id):
    record = connection.execute('SELECT * FROM Proyectos WHERE project_id=?', (project_id,)).fetchone()
    if record is None:
        raise ValueError('El proyecto seleccionado ya no está registrado.')
    counts = {'Proyectos': 1}
    for table in FILE_TABLES:
        counts[table] = connection.execute(f'SELECT COUNT(*) FROM {table} WHERE project_id=?', (project_id,)).fetchone()[0]
    for table in ('EstructurasPaper', 'Secciones', 'Bloques'):
        identifier = 'estructura_id'
        counts[table] = connection.execute(f'SELECT COUNT(*) FROM {table} WHERE {identifier} IN ({_STRUCTURES})', (project_id,)).fetchone()[0]
    for table in ('ExtraccionesTabla', 'TablasArchivadas'):
        counts[table] = connection.execute(f'SELECT COUNT(*) FROM {table} WHERE bloque_id IN ({_BLOCKS})', (project_id,)).fetchone()[0]
    return {'proyecto': dict(record), 'registros': counts}


def remove_project_records(connection, project_id):
    """Respeta las claves RESTRICT: borra desde los registros hijos hacia la raíz."""
    with _atomic(connection, 'remove_project_records'):
        project_summary(connection, project_id)
        for table in ('TablasArchivadas', 'ExtraccionesTabla'):
            connection.execute(f'DELETE FROM {table} WHERE bloque_id IN ({_BLOCKS})', (project_id,))
        connection.execute(f'DELETE FROM Bloques WHERE estructura_id IN ({_STRUCTURES})', (project_id,))
        # La relación padre-hija también usa RESTRICT y permite padres nulos.
        connection.execute(f'UPDATE Secciones SET padre_id=NULL WHERE estructura_id IN ({_STRUCTURES})', (project_id,))
        connection.execute(f'DELETE FROM Secciones WHERE estructura_id IN ({_STRUCTURES})', (project_id,))
        connection.execute(f'DELETE FROM EstructurasPaper WHERE estructura_id IN ({_STRUCTURES})', (project_id,))
        for table in FILE_TABLES:
            connection.execute(f'DELETE FROM {table} WHERE project_id=?', (project_id,))
        connection.execute('DELETE FROM Proyectos WHERE project_id=?', (project_id,))
