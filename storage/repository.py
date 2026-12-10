"""Acceso a SQLite y guardado de documentos sin duplicar sus rutas."""

import json
from pathlib import Path
import sqlite3

from .structure_repository import ensure_structure_schema
from .table_repository import ensure_table_schema
from ia_integration.analysis import ensure_ai_schema


FILE_TABLES = ("Papers", "Data", "Supplements")
REQUIRED_COLUMNS = {
    "Proyectos": {"project_id", "nombre", "ruta", "estado", "resultados", "conclusiones", "fecha_revision"},
    **{table: {"id", "project_id", "archivo", "ruta", "contenido", "estado", "resultados"} for table in FILE_TABLES},
}


def open_database(database_path, readonly=False):
    path = Path(database_path).resolve()
    if not path.is_file():
        raise ValueError("Primero inicializa la base de datos con la opción 1.")
    connection = sqlite3.connect(path.as_uri() + ("?mode=ro" if readonly else "?mode=rw"), uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        for table, columns in REQUIRED_COLUMNS.items():
            actual = {row["name"] for row in connection.execute(f'PRAGMA table_info("{table}")')}
            if not columns.issubset(actual):
                raise ValueError(f"La base de datos no contiene el esquema esperado de {table}.")
        if not readonly:
            ensure_structure_schema(connection)
            ensure_table_schema(connection)
            ensure_ai_schema(connection)
    except Exception:
        connection.close()
        raise
    return connection


def prepare_import(connection):
    with connection:
        connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_proyectos_ruta ON Proyectos (ruta)")
        for table in FILE_TABLES:
            connection.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS ux_{table.lower()}_proyecto_ruta ON {table} (project_id, ruta)")


def get_or_create_project(connection, directory):
    directory = Path(directory).resolve()
    with connection:
        connection.execute(
            "INSERT OR IGNORE INTO Proyectos (nombre, ruta) VALUES (?, ?)",
            (directory.name, str(directory)),
        )
    return connection.execute("SELECT * FROM Proyectos WHERE ruta = ?", (str(directory),)).fetchone()


def get_document(connection, table, project_id, path):
    if table not in FILE_TABLES:
        raise ValueError("Tabla de documentos inválida.")
    return connection.execute(
        f"SELECT * FROM {table} WHERE project_id = ? AND ruta = ?",
        (project_id, str(Path(path).resolve())),
    ).fetchone()


def parse_content(record):
    if record is None or not record["contenido"]:
        return None
    try:
        content = json.loads(record["contenido"])
    except (TypeError, ValueError):
        return None
    return content if isinstance(content, dict) else None


def save_document(connection, table, project_id, path, payload):
    previous = get_document(connection, table, project_id, path)
    previous_content = parse_content(previous)
    if (
        previous_content
        and previous_content.get("datos") is not None
        and payload["estado_extraccion"] in ("error", "no_compatible")
    ):
        return previous["id"], "conservado"

    content = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    path = Path(path).resolve()
    with connection:
        if previous is None:
            cursor = connection.execute(
                f"INSERT INTO {table} (project_id, archivo, ruta, contenido) VALUES (?, ?, ?, ?)",
                (project_id, path.name, str(path), content),
            )
            return cursor.lastrowid, "insertado"
        connection.execute(
            f"UPDATE {table} SET archivo = ?, contenido = ? WHERE id = ?",
            (path.name, content, previous["id"]),
        )
    return previous["id"], "actualizado"


def list_projects(connection):
    return connection.execute(
        """
        SELECT p.*,
               (SELECT COUNT(*) FROM Papers WHERE project_id = p.project_id) AS papers,
               (SELECT COUNT(*) FROM Data WHERE project_id = p.project_id) AS data,
               (SELECT COUNT(*) FROM Supplements WHERE project_id = p.project_id) AS supplements
        FROM Proyectos AS p ORDER BY p.nombre, p.project_id
        """
    ).fetchall()


def list_documents(connection, project_id):
    return [
        (table, dict(row))
        for table in FILE_TABLES
        for row in connection.execute(
            f"""
            SELECT id, project_id, archivo, ruta, estado, resultados,
                   length(CAST(contenido AS BLOB)) AS bytes_contenido,
                   CASE WHEN json_valid(contenido)
                        THEN json_extract(contenido, '$.estado_extraccion')
                        ELSE NULL END AS estado_extraccion
            FROM {table} WHERE project_id = ? ORDER BY archivo, id
            """,
            (project_id,),
        )
    ]


def get_document_by_id(connection, table, document_id):
    if table not in FILE_TABLES:
        raise ValueError("Tabla de documentos inválida.")
    row = connection.execute(f"SELECT * FROM {table} WHERE id = ?", (document_id,)).fetchone()
    return dict(row) if row is not None else None
