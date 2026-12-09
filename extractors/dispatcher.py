"""Selecciona el lector por formato y normaliza su resultado."""

from datetime import datetime, timezone
import hashlib
from importlib import import_module
import json
from pathlib import Path

from .common import issue, normalize


SCHEMA_VERSION = 1
EXTRACTOR_VERSIONS = {".pdf": 7}
PDF_FULL_EXTRACTION_VERSION = 3
EXTRACTORS = {
    ".pdf": ("pdf_extractor", "extract_pdf"),
    ".csv": ("csv_extractor", "extract_csv"),
    ".xlsx": ("xlsx_extractor", "extract_xlsx"),
    ".xls": ("xls_extractor", "extract_xls"),
    ".rda": ("rda_extractor", "extract_rda"),
    ".rdata": ("rda_extractor", "extract_rda"),
    ".txt": ("text_extractor", "extract_text"),
    ".md": ("text_extractor", "extract_text"),
    ".rd": ("text_extractor", "extract_text"),
}


def extractor_version(path, *, defer_pdf_tables=True):
    if Path(path).suffix.lower() == '.pdf' and not defer_pdf_tables:
        return PDF_FULL_EXTRACTION_VERSION
    return EXTRACTOR_VERSIONS.get(Path(path).suffix.lower(), 1)


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def extract_file(path, progress=None, sha256=None, *, defer_pdf_tables=True):
    path = Path(path)
    payload = {
        "version_esquema": SCHEMA_VERSION,
        "version_extractor": extractor_version(path, defer_pdf_tables=defer_pdf_tables),
        "archivo": path.name,
        "formato": path.suffix.lower() or "texto",
        "sha256": sha256,
        "extraido_en": datetime.now(timezone.utc).isoformat(),
        "extractor": None,
        "estado_extraccion": "correcto",
        "datos": None,
        "incidencias": [],
    }
    try:
        payload["sha256"] = sha256 or file_hash(path)
        extractor = EXTRACTORS.get(path.suffix.lower())
        if extractor is None and path.name.upper() in ("LICENSE", "DESCRIPTION"):
            extractor = ("text_extractor", "extract_text")
        if extractor is None:
            payload["estado_extraccion"] = "no_compatible"
            payload["incidencias"].append(issue("archivo", f"Formato no compatible: {path.suffix or 'sin extensión'}.", "error"))
            return payload

        module_name, function_name = extractor
        module = import_module(f"extractors.{module_name}")
        if path.suffix.lower() == '.pdf':
            result = getattr(module, function_name)(path, progress, defer_tables=defer_pdf_tables)
        else:
            result = getattr(module, function_name)(path, progress)
        payload["extractor"] = result.engine
        payload["incidencias"] = result.issues
        payload["datos"] = normalize(result.data, payload["incidencias"])
        if payload["incidencias"]:
            payload["estado_extraccion"] = "parcial"
        json.dumps(payload, ensure_ascii=False, allow_nan=False)
        if file_hash(path) != payload["sha256"]:
            raise ValueError("El archivo cambió durante la extracción. Vuelve a procesarlo.")
    except ImportError as error:
        payload["estado_extraccion"] = "error"
        payload["incidencias"].append(issue("dependencias", f"Falta una dependencia: {error}. Instala requirements.txt.", "error"))
    except Exception as error:
        payload["estado_extraccion"] = "error"
        payload["datos"] = None
        payload["incidencias"].append(issue("archivo", f"{type(error).__name__}: {error}", "error"))
    return payload
