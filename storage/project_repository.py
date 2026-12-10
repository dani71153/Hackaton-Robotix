"""Consulta por proyecto y eliminación transaccional de sus dependencias."""

from .repository import FILE_TABLES
from .structure_repository import _atomic


_STRUCTURES = 'SELECT e.estructura_id FROM EstructurasPaper e JOIN Papers p ON p.id=e.paper_id WHERE p.project_id=?'
_BLOCKS = f'SELECT bloque_id FROM Bloques WHERE estructura_id IN ({_STRUCTURES})'
_ANALYSES = f'SELECT analisis_id FROM AnalisisSemanticos WHERE estructura_id IN ({_STRUCTURES})'
_CLAIMS = f'SELECT afirmacion_id FROM Afirmaciones WHERE analisis_id IN ({_ANALYSES})'
_VERIFICATIONS = f'SELECT verificacion_id FROM VerificacionesAfirmacion WHERE afirmacion_id IN ({_CLAIMS})'
_EXTRACTIONS = f'SELECT extraccion_ia_id FROM ExtraccionesBloqueIA WHERE analisis_id IN ({_ANALYSES})'
_INITIAL_CLAIMS = f'SELECT afirmacion_id FROM AfirmacionesIniciales WHERE analisis_id IN ({_ANALYSES})'

# Solo estas tablas tienen una relación de pertenencia definida con un proyecto.
_PROJECT_SCOPES = {
    'Proyectos': 'project_id=?',
    'Papers': 'project_id=?', 'Data': 'project_id=?', 'Supplements': 'project_id=?',
    'EstructurasPaper': f'estructura_id IN ({_STRUCTURES})',
    'Secciones': f'estructura_id IN ({_STRUCTURES})',
    'Bloques': f'estructura_id IN ({_STRUCTURES})',
    'ExtraccionesTabla': f'bloque_id IN ({_BLOCKS})',
    'TablasArchivadas': f'bloque_id IN ({_BLOCKS})',
    'AnalisisSemanticos': f'analisis_id IN ({_ANALYSES})',
    'Afirmaciones': f'afirmacion_id IN ({_CLAIMS})',
    # Compatibilidad de consulta con respaldos antiguos abiertos en modo de solo lectura.
    'FuentesAfirmacion': f'afirmacion_id IN ({_CLAIMS})',
    'AfirmacionesIniciales': f'afirmacion_id IN ({_INITIAL_CLAIMS})',
    'BloquesCandidatosAfirmacion': f'afirmacion_id IN ({_CLAIMS})',
    'VerificacionesAfirmacion': f'verificacion_id IN ({_VERIFICATIONS})',
    'RevisionBloques': f'verificacion_id IN ({_VERIFICATIONS})',
    'CitasVerificacion': f'verificacion_id IN ({_VERIFICATIONS})',
    'ExtraccionesBloqueIA': f'extraccion_ia_id IN ({_EXTRACTIONS})',
    'OrigenesAfirmacion': f'extraccion_ia_id IN ({_EXTRACTIONS})',
    'SolicitudesExtraccionIA': f'analisis_id IN ({_ANALYSES})',
    'RevisionesComplementarias': f'analisis_id IN ({_ANALYSES})',
    'HallazgosComplementarios': f'analisis_id IN ({_ANALYSES})',
    'RelacionesComplementarias': f'analisis_id IN ({_ANALYSES})',
    'SolicitudesRevisionComplementaria': f'analisis_id IN ({_ANALYSES})',
}
_RECORD_SUMMARY = {
    'Proyectos': ('nombre','estado'),
    'Papers': ('archivo','estado'), 'Data': ('archivo','estado'), 'Supplements': ('archivo','estado'),
    'EstructurasPaper': ('paper_id','version','activa'),
    'Secciones': ('estructura_id','titulo_original','pagina_inicio','pagina_fin'),
    'Bloques': ('estructura_id','seccion_id','tipo','pagina'),
    'ExtraccionesTabla': ('bloque_id','estado','intentos'),
    'TablasArchivadas': ('bloque_id','revision','estado_revision'),
    'AnalisisSemanticos': ('estructura_id','estado','modelo','version_prompt'),
    'Afirmaciones': ('analisis_id','id_respuesta','utilidad','afirmacion','titulo','tipo'),
    'FuentesAfirmacion': ('afirmacion_id','bloque_id','tipo'),
    'AfirmacionesIniciales': ('analisis_id','id_respuesta','utilidad','afirmacion'),
    'BloquesCandidatosAfirmacion': ('estructura_id','pertinencia'),
    'VerificacionesAfirmacion': ('afirmacion_id','pasada','estado','veredicto','modelo'),
    'RevisionBloques': ('estructura_id','estado','usado_evidencia'),
    'CitasVerificacion': ('verificacion_id','bloque_id','inicio_caracter','fin_caracter'),
    'ExtraccionesBloqueIA': ('analisis_id','bloque_id','pasada','estado','modelo'),
    'OrigenesAfirmacion': ('afirmacion_id','extraccion_ia_id','bloque_id','id_respuesta'),
    'SolicitudesExtraccionIA': ('analisis_id','lote','pasada','estado','modelo'),
    'RevisionesComplementarias': ('analisis_id','bloque_id','pasada','estado','modelo'),
    'HallazgosComplementarios': ('revision_id','tipo','contenido','afirmacion_id'),
    'RelacionesComplementarias': ('revision_id','afirmacion_id','bloque_id','metodo','puntuacion'),
    'SolicitudesRevisionComplementaria': ('analisis_id','estado','modelo','version_prompt'),
}


def _checked_project_table(connection, table):
    if table not in _PROJECT_SCOPES:
        raise ValueError('Selecciona una tabla relacionada con los proyectos.')
    if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is None:
        raise ValueError('La tabla seleccionada no existe en esta versión de la base de datos.')
    if table == 'BloquesCandidatosAfirmacion' and _has_initial_schema(connection):
        return f'afirmacion_id IN ({_INITIAL_CLAIMS})'
    return _PROJECT_SCOPES[table]


def _quote_column(name):
    return '"' + name.replace('"', '""') + '"'


def project_related_tables(connection, project_id):
    """Catálogo y cantidades de todas las versiones, incluidos registros vacíos."""
    if type(project_id) is not int or connection.execute('SELECT 1 FROM Proyectos WHERE project_id=?', (project_id,)).fetchone() is None:
        raise ValueError('El proyecto seleccionado no existe.')
    available = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    return [{'tabla': table, 'cantidad': connection.execute(
                f'SELECT COUNT(*) FROM "{table}" WHERE {_checked_project_table(connection, table)}', (project_id,)).fetchone()[0]}
            for table, scope in _PROJECT_SCOPES.items() if table in available]


def project_table_info(connection, table):
    _checked_project_table(connection, table)
    return {'columnas': [dict(row) for row in connection.execute(f'PRAGMA table_info("{table}")')],
            'relaciones': [dict(row) for row in connection.execute(f'PRAGMA foreign_key_list("{table}")')]}


def list_project_records(connection, project_id, table, *, offset=0, limit=5):
    """Lista ligera: IDs y metadatos; los campos completos se leen al abrirlos."""
    scope = _checked_project_table(connection, table)
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError('Página de registros inválida.')
    columns = project_table_info(connection, table)['columnas']
    primary = [row['name'] for row in sorted(columns, key=lambda row: row['pk']) if row['pk']]
    available = {row['name'] for row in columns}
    selected = [*primary, *[name for name in _RECORD_SUMMARY[table] if name in available and name not in primary]]
    expressions = [_quote_column(name) if name in primary else
                   f'CASE WHEN typeof({_quote_column(name)})=\'text\' AND length({_quote_column(name)})>120 '
                   f'THEN substr({_quote_column(name)},1,117)||\'...\' ELSE {_quote_column(name)} END AS {_quote_column(name)}'
                   for name in selected]
    return [dict(row) for row in connection.execute(
        f'SELECT rowid AS _rowid,{",".join(expressions)} FROM "{table}" WHERE {scope} ORDER BY rowid LIMIT ? OFFSET ?',
        (project_id, limit, offset))]


def get_project_record(connection, project_id, table, *, rowid=None, key=None):
    """Consulta completa por fila interna o PK simple/compuesta, siempre acotada."""
    scope = _checked_project_table(connection, table)
    if (rowid is None) == (key is None):
        raise ValueError('Selecciona un registro por fila o por su clave primaria.')
    if rowid is not None:
        if type(rowid) is not int:
            raise ValueError('Identificador de registro inválido.')
        condition, parameters = 'rowid=?', (rowid,)
    else:
        columns = project_table_info(connection, table)['columnas']
        primary = [row['name'] for row in sorted(columns, key=lambda row: row['pk']) if row['pk']]
        if (not isinstance(key, (list,tuple)) or len(key) != len(primary)
                or any(type(value) not in (int,str) or not str(value).strip() for value in key)):
            raise ValueError('La clave debe contener: ' + ', '.join(primary))
        condition = ' AND '.join(_quote_column(name) + '=?' for name in primary)
        parameters = tuple(key)
    row = connection.execute(f'SELECT * FROM "{table}" WHERE ({scope}) AND {condition}',
                             (project_id, *parameters)).fetchone()
    return dict(row) if row is not None else None


def _has_ai_schema(connection):
    return connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='AnalisisSemanticos'").fetchone() is not None


def _has_initial_schema(connection):
    return connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='AfirmacionesIniciales'").fetchone() is not None


def project_summary(connection, project_id):
    record = connection.execute('SELECT * FROM Proyectos WHERE project_id=?', (project_id,)).fetchone()
    if record is None:
        raise ValueError('El proyecto seleccionado ya no está registrado.')
    return {'proyecto': dict(record), 'registros': {row['tabla']: row['cantidad'] for row in project_related_tables(connection, project_id)}}


def remove_project_records(connection, project_id):
    """Respeta las claves RESTRICT: borra desde los registros hijos hacia la raíz."""
    with _atomic(connection, 'remove_project_records'):
        project_summary(connection, project_id)
        if _has_ai_schema(connection):
            if connection.execute("SELECT 1 FROM sqlite_master WHERE name='RevisionesComplementarias'").fetchone():
                for table in ('RelacionesComplementarias','HallazgosComplementarios','RevisionesComplementarias'):
                    connection.execute(f'DELETE FROM {table} WHERE analisis_id IN ({_ANALYSES})',(project_id,))
                if connection.execute("SELECT 1 FROM sqlite_master WHERE name='SolicitudesRevisionComplementaria'").fetchone():
                    connection.execute(f'DELETE FROM SolicitudesRevisionComplementaria WHERE analisis_id IN ({_ANALYSES})',(project_id,))
            if connection.execute("SELECT 1 FROM sqlite_master WHERE name='VerificacionesAfirmacion'").fetchone():
                for table in ('CitasVerificacion','RevisionBloques','VerificacionesAfirmacion'):
                    connection.execute(f'DELETE FROM {table} WHERE verificacion_id IN ({_VERIFICATIONS})', (project_id,))
            if connection.execute("SELECT 1 FROM sqlite_master WHERE name='ExtraccionesBloqueIA'").fetchone():
                connection.execute(f'DELETE FROM OrigenesAfirmacion WHERE extraccion_ia_id IN ({_EXTRACTIONS})',(project_id,))
                connection.execute(f'DELETE FROM ExtraccionesBloqueIA WHERE extraccion_ia_id IN ({_EXTRACTIONS})',(project_id,))
                if connection.execute("SELECT 1 FROM sqlite_master WHERE name='SolicitudesExtraccionIA'").fetchone():
                    connection.execute(f'DELETE FROM SolicitudesExtraccionIA WHERE analisis_id IN ({_ANALYSES})',(project_id,))
            connection.execute(f'DELETE FROM BloquesCandidatosAfirmacion WHERE afirmacion_id IN ({_CLAIMS})', (project_id,))
            connection.execute(f'DELETE FROM Afirmaciones WHERE analisis_id IN ({_ANALYSES})', (project_id,))
            connection.execute(f'DELETE FROM AnalisisSemanticos WHERE analisis_id IN ({_ANALYSES})', (project_id,))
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
