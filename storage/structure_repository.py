"""Persistencia y esquema aditivo de las estructuras versionadas de los papers."""

from contextlib import contextmanager
import json


PROFILES = ("general", "experimental", "observacional", "revision", "metodologico", "teorico", "datos", "mixto")


@contextmanager
def _atomic(connection, name):
    connection.execute(f"SAVEPOINT {name}")
    try:
        yield
    except BaseException:
        connection.execute(f"ROLLBACK TO {name}")
        connection.execute(f"RELEASE {name}")
        raise
    else:
        connection.execute(f"RELEASE {name}")


def ensure_structure_schema(connection):
    """Añade tablas e índices dentro de una transacción, preservando el esquema base."""
    statements = (
        """
        CREATE TABLE IF NOT EXISTS EstructurasPaper (
            estructura_id INTEGER PRIMARY KEY,
            paper_id INTEGER NOT NULL REFERENCES Papers(id) ON DELETE RESTRICT,
            version INTEGER NOT NULL CHECK (version >= 1),
            sha256 TEXT NOT NULL,
            huella_extraccion TEXT NOT NULL,
            version_detector TEXT NOT NULL,
            titulo_documento TEXT,
            perfil TEXT NOT NULL DEFAULT 'general',
            perfil_origen TEXT NOT NULL DEFAULT 'sin_asignar',
            estado_revision TEXT NOT NULL DEFAULT 'pendiente'
                CHECK (estado_revision IN ('pendiente', 'revisado')),
            activa INTEGER NOT NULL DEFAULT 1 CHECK (activa IN (0, 1)),
            fuente_json TEXT NOT NULL CHECK (json_valid(fuente_json)),
            metadatos TEXT NOT NULL CHECK (json_valid(metadatos)),
            creado_en TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            UNIQUE (paper_id, version),
            UNIQUE (paper_id, sha256, huella_extraccion, version_detector)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS Secciones (
            seccion_id INTEGER PRIMARY KEY,
            estructura_id INTEGER NOT NULL REFERENCES EstructurasPaper(estructura_id) ON DELETE RESTRICT,
            padre_id INTEGER,
            clave TEXT NOT NULL,
            titulo_original TEXT NOT NULL,
            categoria TEXT NOT NULL,
            nivel INTEGER NOT NULL CHECK (nivel >= 1),
            orden INTEGER NOT NULL CHECK (orden >= 0),
            pagina_inicio INTEGER NOT NULL CHECK (pagina_inicio >= 1),
            pagina_fin INTEGER NOT NULL CHECK (pagina_fin >= pagina_inicio),
            confianza TEXT NOT NULL CHECK (confianza IN ('alta', 'media', 'baja')),
            fuente TEXT NOT NULL,
            evidencia TEXT NOT NULL CHECK (json_valid(evidencia)),
            estado_revision TEXT NOT NULL DEFAULT 'pendiente'
                CHECK (estado_revision IN ('pendiente', 'revisado')),
            UNIQUE (estructura_id, clave),
            UNIQUE (estructura_id, orden),
            UNIQUE (estructura_id, seccion_id),
            CHECK (padre_id IS NULL OR padre_id <> seccion_id),
            FOREIGN KEY (estructura_id, padre_id)
                REFERENCES Secciones(estructura_id, seccion_id) ON DELETE RESTRICT
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS Bloques (
            bloque_id INTEGER PRIMARY KEY,
            estructura_id INTEGER NOT NULL REFERENCES EstructurasPaper(estructura_id) ON DELETE RESTRICT,
            seccion_id INTEGER,
            clave TEXT NOT NULL,
            tipo TEXT NOT NULL,
            texto TEXT NOT NULL,
            pagina INTEGER NOT NULL CHECK (pagina >= 1),
            bbox TEXT CHECK (bbox IS NULL OR json_valid(bbox)),
            orden INTEGER NOT NULL CHECK (orden >= 0),
            origen TEXT NOT NULL,
            inicio_caracter INTEGER,
            fin_caracter INTEGER,
            datos TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(datos)),
            metadatos TEXT NOT NULL CHECK (json_valid(metadatos)),
            CHECK (
                (inicio_caracter IS NULL AND fin_caracter IS NULL) OR
                (inicio_caracter IS NOT NULL AND fin_caracter IS NOT NULL
                 AND inicio_caracter >= 0 AND fin_caracter >= inicio_caracter)
            ),
            UNIQUE (estructura_id, clave),
            UNIQUE (estructura_id, orden),
            FOREIGN KEY (estructura_id, seccion_id)
                REFERENCES Secciones(estructura_id, seccion_id) ON DELETE RESTRICT
        )
        """,
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_estructuras_paper_activa ON EstructurasPaper(paper_id) WHERE activa = 1",
        "CREATE INDEX IF NOT EXISTS ix_secciones_padre ON Secciones(estructura_id, padre_id, orden)",
        "CREATE INDEX IF NOT EXISTS ix_bloques_seccion ON Bloques(estructura_id, seccion_id, orden)",
        "CREATE INDEX IF NOT EXISTS ix_bloques_pagina ON Bloques(estructura_id, pagina, orden)",
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_bloques_estructura_id ON Bloques(estructura_id, bloque_id)",
    )
    with _atomic(connection, "structure_schema"):
        for statement in statements:
            connection.execute(statement)


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def save_structure(connection, paper_id, payload, structure):
    """Conserva versiones anteriores y reutiliza los IDs de una versión idéntica."""
    with _atomic(connection, "save_structure"):
        existing = connection.execute(
            """SELECT estructura_id, activa FROM EstructurasPaper
               WHERE paper_id = ? AND sha256 = ? AND huella_extraccion = ? AND version_detector = ?""",
            (paper_id, payload["sha256"], structure["huella_extraccion"], structure["version_detector"]),
        ).fetchone()
        if existing is not None:
            if not existing["activa"]:
                connection.execute("UPDATE EstructurasPaper SET activa = 0 WHERE paper_id = ? AND activa = 1", (paper_id,))
                connection.execute("UPDATE EstructurasPaper SET activa = 1 WHERE estructura_id = ?", (existing["estructura_id"],))
            return existing["estructura_id"], False

        version = connection.execute("SELECT COALESCE(MAX(version), 0) + 1 FROM EstructurasPaper WHERE paper_id = ?", (paper_id,)).fetchone()[0]
        connection.execute("UPDATE EstructurasPaper SET activa = 0 WHERE paper_id = ? AND activa = 1", (paper_id,))
        cursor = connection.execute(
            """INSERT INTO EstructurasPaper
               (paper_id, version, sha256, huella_extraccion, version_detector, titulo_documento, fuente_json, metadatos)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (paper_id, version, payload["sha256"], structure["huella_extraccion"], structure["version_detector"],
             structure["titulo_documento"], _json(payload), _json(structure["metadatos"])),
        )
        structure_id = cursor.lastrowid
        section_ids = {}
        for section in structure["secciones"]:
            if section["padre"] is not None and section["padre"] not in section_ids:
                raise ValueError("La sección padre debe existir en esta estructura antes que sus hijas.")
            cursor = connection.execute(
                """INSERT INTO Secciones
                   (estructura_id, padre_id, clave, titulo_original, categoria, nivel, orden,
                    pagina_inicio, pagina_fin, confianza, fuente, evidencia)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (structure_id, section_ids.get(section["padre"]), section["clave"], section["titulo_original"],
                 section["categoria"], section["nivel"], section["orden"], section["pagina_inicio"],
                 section["pagina_fin"], section["confianza"], section["fuente"], _json(section["evidencia"])),
            )
            section_ids[section["clave"]] = cursor.lastrowid
        for block in structure["bloques"]:
            if block["seccion"] is not None and block["seccion"] not in section_ids:
                raise ValueError("El bloque apunta a una sección ajena o inexistente.")
            connection.execute(
                """INSERT INTO Bloques
                   (estructura_id, seccion_id, clave, tipo, texto, pagina, bbox, orden,
                    origen, inicio_caracter, fin_caracter, datos, metadatos)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (structure_id, section_ids.get(block["seccion"]), block["clave"], block["tipo"], block["texto"],
                 block["pagina"], _json(block["bbox"]) if block["bbox"] is not None else None, block["orden"],
                 block["origen"], block["inicio_caracter"], block["fin_caracter"], _json(block.get("datos", {})),
                 _json(block["metadatos"])),
            )
        return structure_id, True


def get_structure(connection, paper_id, structure_id=None):
    if structure_id is None:
        row = connection.execute("SELECT * FROM EstructurasPaper WHERE paper_id = ? AND activa = 1", (paper_id,)).fetchone()
    else:
        row = connection.execute("SELECT * FROM EstructurasPaper WHERE paper_id = ? AND estructura_id = ?", (paper_id, structure_id)).fetchone()
    return dict(row) if row is not None else None


def list_structures(connection, paper_id):
    return [dict(row) for row in connection.execute(
        """SELECT estructura_id, version, sha256, version_detector, perfil, activa, creado_en
           FROM EstructurasPaper WHERE paper_id = ? ORDER BY version DESC""", (paper_id,)
    )]


def list_sections(connection, structure_id):
    return [dict(row) for row in connection.execute(
        """SELECT s.*, (SELECT COUNT(*) FROM Bloques b WHERE b.seccion_id = s.seccion_id) AS bloques_directos
           FROM Secciones s WHERE estructura_id = ? ORDER BY orden""", (structure_id,)
    )]


def list_blocks(connection, structure_id, section_id=None, unassigned=False):
    if unassigned:
        return [dict(row) for row in connection.execute(
            "SELECT * FROM Bloques WHERE estructura_id = ? AND seccion_id IS NULL ORDER BY orden", (structure_id,)
        )]
    if section_id is None:
        return [dict(row) for row in connection.execute("SELECT * FROM Bloques WHERE estructura_id = ? ORDER BY orden", (structure_id,))]
    return [dict(row) for row in connection.execute(
        """WITH RECURSIVE descendientes(seccion_id) AS (
               SELECT seccion_id FROM Secciones WHERE estructura_id = ? AND seccion_id = ?
               UNION
               SELECT s.seccion_id FROM Secciones s JOIN descendientes d ON s.padre_id = d.seccion_id
               WHERE s.estructura_id = ?
           ) SELECT b.* FROM Bloques b WHERE b.estructura_id = ?
             AND b.seccion_id IN (SELECT seccion_id FROM descendientes) ORDER BY b.orden""",
        (structure_id, section_id, structure_id, structure_id),
    )]


def set_profile(connection, structure_id, profile):
    if profile not in PROFILES:
        raise ValueError("Perfil de paper inválido.")
    with connection:
        cursor = connection.execute("UPDATE EstructurasPaper SET perfil = ?, perfil_origen = 'manual' WHERE estructura_id = ?", (profile, structure_id))
        if cursor.rowcount != 1:
            raise ValueError("La estructura ya no está disponible.")
