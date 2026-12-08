"""Resultados, incidencias y conversiones explícitas para JSON."""

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
import math


@dataclass
class ExtractedData:
    data: dict
    engine: str
    issues: list = field(default_factory=list)


def issue(location, message, severity="advertencia", original=None):
    result = {"ubicacion": location, "nivel": severity, "mensaje": message}
    if original is not None:
        result["representacion_original"] = original
    return result


def normalize(value, issues, location="datos"):
    """Conserva tipos especiales sin recurrir a conversiones silenciosas a texto."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if math.isfinite(value):
            return value
        return {"__tipo__": "float", "valor": str(value)}
    if isinstance(value, (datetime, date, time)):
        return {"__tipo__": type(value).__name__, "valor": value.isoformat()}
    if isinstance(value, timedelta):
        return {"__tipo__": "timedelta", "segundos": value.total_seconds()}
    if isinstance(value, Decimal):
        return {"__tipo__": "decimal", "valor": str(value)}
    if isinstance(value, dict):
        if any(not isinstance(key, str) for key in value):
            return {
                "__tipo__": "mapa",
                "elementos": [
                    [normalize(key, issues, location), normalize(item, issues, location)]
                    for key, item in value.items()
                ],
            }
        return {
            key: normalize(item, issues, f"{location}.{key}")
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [normalize(item, issues, f"{location}[{index}]") for index, item in enumerate(value)]
    if type(value).__module__.startswith("numpy") and hasattr(value, "item"):
        return normalize(value.item(), issues, location)

    representation = repr(value)
    issues.append(issue(location, f"Tipo no serializable: {type(value).__name__}.", original=representation))
    return {"__tipo_no_serializable__": type(value).__name__, "representacion": representation}
