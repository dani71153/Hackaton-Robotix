"""Archivo de interpretaciones tabulares vinculado a sus bloques de origen."""

import json

from extractors.pdf_table_extractor import TABLE_EXTRACTION_VERSION, index_fingerprint, is_indexed_table
from .structure_repository import _atomic


def ensure_table_schema(connection):
    with _atomic(connection, "table_archive_schema"):
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ExtraccionesTabla (
                extraccion_id INTEGER PRIMARY KEY,
                bloque_id INTEGER NOT NULL REFERENCES Bloques(bloque_id) ON DELETE RESTRICT,
                sha256_pdf TEXT NOT NULL,
                huella_indice TEXT NOT NULL,
                version_extractor TEXT NOT NULL,
                estado TEXT NOT NULL CHECK (estado IN ('extraida', 'error')),
                datos_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(datos_json)),
                error TEXT NOT NULL DEFAULT '',
                intentos INTEGER NOT NULL DEFAULT 1 CHECK (intentos >= 1),
                actualizado_en TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                UNIQUE (bloque_id, sha256_pdf, huella_indice, version_extractor)
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS TablasArchivadas (
                tabla_id INTEGER PRIMARY KEY,
                bloque_id INTEGER NOT NULL REFERENCES Bloques(bloque_id) ON DELETE RESTRICT,
                revision INTEGER NOT NULL CHECK (revision >= 1),
                metodo TEXT NOT NULL,
                huella_datos TEXT NOT NULL,
                datos_json TEXT NOT NULL CHECK (json_valid(datos_json)),
                ruta_archivo TEXT,
                manifiesto TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(manifiesto)),
                estado_revision TEXT NOT NULL DEFAULT 'pendiente'
                    CHECK (estado_revision IN ('pendiente', 'revisado')),
                nota_revision TEXT NOT NULL DEFAULT '',
                creado_en TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                UNIQUE (bloque_id, revision)
            )
        """)
        connection.execute("CREATE INDEX IF NOT EXISTS ix_tablas_archivadas_bloque ON TablasArchivadas(bloque_id, revision)")
        connection.execute("CREATE INDEX IF NOT EXISTS ix_tablas_archivadas_huella ON TablasArchivadas(bloque_id, metodo, huella_datos)")
        connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_extracciones_id_bloque ON ExtraccionesTabla(extraccion_id, bloque_id)")


def list_table_blocks(connection, paper_id, structure_id=None):
    return [dict(row) for row in connection.execute("""
        SELECT b.bloque_id, b.estructura_id, b.seccion_id, b.pagina, b.orden, b.datos,
               s.titulo_original AS seccion, e.sha256 AS sha256_fuente,
               (SELECT COUNT(*) FROM TablasArchivadas a WHERE a.bloque_id = b.bloque_id AND a.metodo IN ('guardado', 'segunda_pasada')) AS revisiones
        FROM Bloques b JOIN EstructurasPaper e ON e.estructura_id = b.estructura_id
        LEFT JOIN Secciones s ON s.seccion_id = b.seccion_id
        WHERE e.paper_id = ? AND b.tipo = 'tabla'
          AND ((? IS NULL AND e.activa = 1) OR e.estructura_id = ?) ORDER BY b.orden
    """, (paper_id, structure_id, structure_id))]


def get_table_extraction(connection, context):
    row = connection.execute('''SELECT * FROM ExtraccionesTabla WHERE bloque_id = ? AND sha256_pdf = ?
        AND huella_indice = ? AND version_extractor = ?''', (
            context['bloque_id'], context['sha256_fuente'], index_fingerprint(json.loads(context['datos'])), TABLE_EXTRACTION_VERSION,
        )).fetchone()
    return dict(row) if row is not None else None


def table_status(connection, context):
    data = json.loads(context['datos'])
    if is_indexed_table(data):
        result = get_table_extraction(connection, context)
        return result['estado'] if result else 'pendiente'
    return 'guardada' if data.get('filas') else 'sin_indice'


def save_table_extraction(connection, context, data=None, error=''):
    if (data is None) == (not bool(error)):
        raise ValueError('La segunda pasada debe guardar una matriz o un error.')
    with _atomic(connection, 'save_table_extraction'):
        connection.execute('''INSERT INTO ExtraccionesTabla
            (bloque_id, sha256_pdf, huella_indice, version_extractor, estado, datos_json, error)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (bloque_id, sha256_pdf, huella_indice, version_extractor) DO UPDATE SET
                estado = excluded.estado, datos_json = excluded.datos_json, error = excluded.error,
                intentos = ExtraccionesTabla.intentos + 1,
                actualizado_en = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE ExtraccionesTabla.estado != 'extraida'
        ''', (context['bloque_id'], context['sha256_fuente'], index_fingerprint(json.loads(context['datos'])),
              TABLE_EXTRACTION_VERSION, 'error' if error else 'extraida',
              json.dumps(data or {}, ensure_ascii=False, allow_nan=False), error))
        return get_table_extraction(connection, context)


def table_context(connection, block_id):
    row = connection.execute("""
        SELECT b.*, e.paper_id, e.version AS version_estructura, e.sha256 AS sha256_fuente,
               e.fuente_json, e.activa AS estructura_activa,
               p.project_id, p.archivo AS archivo_pdf, p.ruta AS ruta_pdf, pr.nombre AS proyecto
        FROM Bloques b JOIN EstructurasPaper e ON e.estructura_id = b.estructura_id
        JOIN Papers p ON p.id = e.paper_id JOIN Proyectos pr ON pr.project_id = p.project_id
        WHERE b.bloque_id = ? AND b.tipo = 'tabla'
    """, (block_id,)).fetchone()
    if row is None:
        raise ValueError("No existe una tabla extraída con ese bloque de origen.")
    return dict(row)


def table_support(connection, context):
    """Contexto de la misma página y estructura, más la cadena de secciones."""
    blocks = [dict(row) for row in connection.execute('''
        SELECT bloque_id, estructura_id, seccion_id, tipo, texto, pagina, bbox, orden,
               origen, inicio_caracter, fin_caracter
        FROM Bloques WHERE estructura_id = ? AND pagina = ? ORDER BY orden
    ''', (context['estructura_id'], context['pagina']))]
    sections = {row['seccion_id']: dict(row) for row in connection.execute('''
        SELECT seccion_id, padre_id, titulo_original, categoria, estado_revision
        FROM Secciones WHERE estructura_id = ?
    ''', (context['estructura_id'],))}
    path, visited = [], set()
    section_id = context['seccion_id']
    while section_id in sections and section_id not in visited:
        visited.add(section_id)
        section = sections[section_id]
        path.append(section)
        section_id = section['padre_id']
    return blocks, list(reversed(path))


def find_archive(connection, block_id, method, digest):
    row = connection.execute("SELECT * FROM TablasArchivadas WHERE bloque_id = ? AND metodo = ? AND huella_datos = ? ORDER BY revision DESC LIMIT 1", (block_id, method, digest)).fetchone()
    return dict(row) if row is not None else None


def list_archives(connection, block_id, *, saved_only=False):
    return [dict(row) for row in connection.execute(
        "SELECT * FROM TablasArchivadas WHERE bloque_id = ? AND (? = 0 OR metodo IN ('guardado', 'segunda_pasada')) ORDER BY revision DESC",
        (block_id, saved_only),
    )]


def create_archive_record(connection, block_id, candidate, digest):
    revision = connection.execute("SELECT COALESCE(MAX(revision), 0) + 1 FROM TablasArchivadas WHERE bloque_id = ?", (block_id,)).fetchone()[0]
    cursor = connection.execute("""
        INSERT INTO TablasArchivadas (bloque_id, revision, metodo, huella_datos, datos_json)
        VALUES (?, ?, ?, ?, ?)
    """, (block_id, revision, candidate["metodo"], digest, json.dumps(candidate, ensure_ascii=False, allow_nan=False)))
    return cursor.lastrowid, revision


def finish_archive(connection, archive_id, directory, manifest):
    connection.execute("UPDATE TablasArchivadas SET ruta_archivo = ?, manifiesto = ? WHERE tabla_id = ?",
                       (str(directory), json.dumps(manifest, ensure_ascii=False, allow_nan=False), archive_id))


def set_review(connection, archive_id, state, note=""):
    if state not in ("pendiente", "revisado"):
        raise ValueError("Estado de revisión inválido.")
    with _atomic(connection, 'set_table_review'):
        cursor = connection.execute("UPDATE TablasArchivadas SET estado_revision = ?, nota_revision = ? WHERE tabla_id = ?", (state, note, archive_id))
        if cursor.rowcount != 1:
            raise ValueError("El archivo tabular ya no está disponible.")
