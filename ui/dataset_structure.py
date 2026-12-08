"""Explorador de carpetas y archivos del dataset sin leer su contenido."""

from pathlib import Path
import stat


def _print_directory(directory, prefix, totals):
    try:
        entries = sorted(
            directory.iterdir(),
            key=lambda entry: (not entry.is_dir(), entry.name.casefold(), entry.name),
        )
    except OSError as error:
        print(f"{prefix}[No se pudo leer la carpeta: {error}]")
        totals["errors"] += 1
        return

    for index, entry in enumerate(entries):
        is_last = index == len(entries) - 1
        branch = "`-- " if is_last else "|-- "
        child_prefix = prefix + ("    " if is_last else "|   ")

        try:
            metadata = entry.lstat()
        except OSError as error:
            print(f"{prefix}{branch}{entry.name} [No se pudo inspeccionar: {error}]")
            totals["errors"] += 1
            continue

        is_directory = stat.S_ISDIR(metadata.st_mode)
        is_link = stat.S_ISLNK(metadata.st_mode) or getattr(
            metadata, "st_reparse_tag", 0
        ) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1)

        if is_link:
            print(f"{prefix}{branch}{entry.name} [enlace; no se recorre]")
            totals["links"] += 1
        elif is_directory:
            print(f"{prefix}{branch}{entry.name}/")
            totals["directories"] += 1
            _print_directory(entry, child_prefix, totals)
        else:
            print(f"{prefix}{branch}{entry.name}")
            totals["files"] += 1


def read_dataset_structure(dataset_root):
    """Imprime el árbol de la raíz seleccionada y devuelve sus recuentos."""
    if not dataset_root:
        print("Primero selecciona el directorio dataset con la opción 2.")
        return None

    root = Path(dataset_root)
    if not root.is_dir():
        print("La carpeta del dataset no está disponible. Selecciónala con la opción 2.")
        return None

    root = root.resolve()
    print(f"\nEstructura del dataset: {root}\n")
    print(f"{root.name}/")
    totals = {"directories": 0, "files": 0, "links": 0, "errors": 0}
    _print_directory(root, "", totals)

    print(
        f"\nResumen: {totals['directories']} subcarpetas, "
        f"{totals['files']} archivos."
    )
    if totals["links"]:
        print(f"Enlaces sin recorrer: {totals['links']}.")
    if totals["errors"]:
        print(f"Lectura incompleta: {totals['errors']} errores de acceso.")

    return totals
