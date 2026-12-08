"""Lectura de CSV sin inferir tipos ni eliminar filas."""

import csv
import io

from .common import ExtractedData, issue


def _read_csv(path, encoding):
    with path.open("r", encoding=encoding, newline="") as source:
        sample = source.read(8192)
        source.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except csv.Error:
            # Sniffer puede fallar con muestras cortas y delimitadores entre comillas.
            # Se comparan registros parseados, sin contar separadores dentro de campos.
            candidates = []
            for delimiter in (",", ";", "\t", "|"):
                widths = [len(row) for row in csv.reader(io.StringIO(sample), delimiter=delimiter) if row]
                multi_column_rows = sum(width > 1 for width in widths)
                consistency = max((widths.count(width) for width in set(widths)), default=0)
                candidates.append(((multi_column_rows, consistency), delimiter))
            dialect = csv.excel()
            dialect.delimiter = max(candidates, key=lambda candidate: candidate[0])[1]
        dialect.skipinitialspace = False
        rows = list(csv.reader(source, dialect, strict=True))
    return rows, dialect.delimiter


def extract_csv(path, progress=None):
    issues = []
    with path.open("rb") as source:
        prefix = source.read(4)
    encoding = "utf-16" if prefix.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    try:
        rows, delimiter = _read_csv(path, encoding)
    except UnicodeDecodeError:
        encoding = "cp1252"
        rows, delimiter = _read_csv(path, encoding)
        issues.append(issue("archivo", "Se utilizó cp1252 porque el archivo no era UTF-8."))

    if not rows:
        issues.append(issue("archivo", "El CSV está vacío."))
    elif len({len(row) for row in rows}) > 1:
        issues.append(issue("filas", "Las filas tienen distintas cantidades de columnas; se conservaron completas."))
    if progress:
        progress(f"CSV: {len(rows)} filas leídas; codificación {encoding}.")
    return ExtractedData(
        {"codificacion": encoding, "delimitador": delimiter, "numero_filas": len(rows), "filas": rows},
        "csv (biblioteca estándar)",
        issues,
    )
