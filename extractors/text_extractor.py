"""Conserva documentación textual del proyecto."""

from .common import ExtractedData, issue


def extract_text(path, progress=None):
    issues = []
    encoding = "utf-8-sig"
    try:
        text = path.read_text(encoding=encoding)
    except UnicodeDecodeError:
        encoding = "cp1252"
        text = path.read_text(encoding=encoding)
        issues.append(issue("archivo", "Se utilizó cp1252 porque el texto no era UTF-8."))
    if progress:
        progress(f"Texto: {len(text)} caracteres leídos.")
    return ExtractedData({"texto": text, "codificacion": encoding}, "lector de texto de Python", issues)
