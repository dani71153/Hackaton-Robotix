"""Recupera objetos tabulares de archivos de R compatibles con pyreadr."""

import warnings

from .common import ExtractedData, issue


def extract_rda(path, progress=None):
    import pyreadr

    issues = []
    with warnings.catch_warnings(record=True) as captured:
        warnings.simplefilter("always")
        objects = pyreadr.read_r(str(path))
    for warning in captured:
        issues.append(issue("archivo", str(warning.message)))
    if not objects:
        raise ValueError("No se encontraron objetos de R compatibles con pyreadr.")

    data = []
    for name, frame in objects.items():
        if progress:
            progress(f"RDA: leyendo objeto '{name}'.")
        if not hasattr(frame, "itertuples"):
            issues.append(issue(str(name), "Objeto no tabular; no se pudo convertir.", original=repr(frame)))
            continue
        data.append({
            "nombre": name,
            "columnas": frame.columns.tolist(),
            "tipos": [str(dtype) for dtype in frame.dtypes],
            "indice": frame.index.tolist(),
            "filas": list(frame.itertuples(index=False, name=None)),
            "categorias": {
                str(column): frame[column].cat.categories.tolist()
                for column in frame.columns
                if str(frame[column].dtype) == "category"
            },
        })
    return ExtractedData(
        {"objetos": data, "limitaciones": "pyreadr no admite todos los tipos de R, incluidas listas y objetos S4."},
        f"pyreadr {pyreadr.__version__}",
        issues,
    )
