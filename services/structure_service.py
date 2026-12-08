"""Genera estructuras a partir de la extracción de origen guardada en SQLite."""

from structure.paper_structure import DETECTOR_VERSION, build_structure, extraction_fingerprint
from storage.repository import get_document_by_id, open_database, parse_content
from storage.structure_repository import get_structure, save_structure


def ensure_paper_structure(connection, paper_id):
    document = get_document_by_id(connection, "Papers", paper_id)
    payload = parse_content(document)
    if not payload or not (payload.get("datos") or {}).get("paginas"):
        raise ValueError("El paper todavía no tiene páginas extraídas. Usa la opción 4.")
    fingerprint = extraction_fingerprint(payload)
    current = get_structure(connection, paper_id)
    if current and current["sha256"] == payload.get("sha256") and current["huella_extraccion"] == fingerprint and current["version_detector"] == DETECTOR_VERSION:
        return current["estructura_id"], False
    structure = build_structure(payload)
    return save_structure(connection, paper_id, payload, structure)


def generate_for_paper(database_path, paper_id):
    connection = open_database(database_path)
    try:
        structure_id, created = ensure_paper_structure(connection, paper_id)
        return get_structure(connection, paper_id, structure_id), created
    finally:
        connection.close()
