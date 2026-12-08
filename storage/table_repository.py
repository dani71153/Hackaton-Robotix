"""Archivo de interpretaciones tabulares vinculado a sus bloques de origen."""

import json

from .structure_repository import _atomic


def ensure_table_schema(connection):
    with _atomic(connection, "table_archive_schema"):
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


def list_table_blocks(connection, paper_id, structure_id=None):
    return [dict(row) for row in connection.execute("""
        SELECT b.bloque_id, b.estructura_id, b.seccion_id, b.pagina, b.orden, b.datos,
               s.titulo_original AS seccion,
               (SELECT COUNT(*) FROM TablasArchivadas a WHERE a.bloque_id = b.bloque_id AND a.metodo = 'guardado') AS revisiones
        FROM Bloques b JOIN EstructurasPaper e ON e.estructura_id = b.estructura_id
        LEFT JOIN Secciones s ON s.seccion_id = b.seccion_id
        WHERE e.paper_id = ? AND b.tipo = 'tabla'
          AND ((? IS NULL AND e.activa = 1) OR e.estructura_id = ?) ORDER BY b.orden
    """, (paper_id, structure_id, structure_id))]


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


def find_archive(connection, block_id, method, digest):
    row = connection.execute("SELECT * FROM TablasArchivadas WHERE bloque_id = ? AND metodo = ? AND huella_datos = ? ORDER BY revision DESC LIMIT 1", (block_id, method, digest)).fetchone()
    return dict(row) if row is not None else None


def list_archives(connection, block_id, *, saved_only=False):
    return [dict(row) for row in connection.execute(
        "SELECT * FROM TablasArchivadas WHERE bloque_id = ? AND (? = 0 OR metodo = 'guardado') ORDER BY revision DESC",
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
    with connection:
        cursor = connection.execute("UPDATE TablasArchivadas SET estado_revision = ?, nota_revision = ? WHERE tabla_id = ?", (state, note, archive_id))
        if cursor.rowcount != 1:
            raise ValueError("El archivo tabular ya no está disponible.")
