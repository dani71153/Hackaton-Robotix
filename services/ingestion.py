"""Descubrimiento y extracción de un proyecto por ejecución."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import stat

from extractors.common import issue
from extractors.dispatcher import SCHEMA_VERSION, extract_file, extractor_version, file_hash
from storage.repository import (
    FILE_TABLES, get_document, get_or_create_project, open_database,
    parse_content, prepare_import, save_document,
)
from .structure_service import ensure_paper_structure


def _is_link(path):
    metadata = path.lstat()
    return stat.S_ISLNK(metadata.st_mode) or getattr(metadata, "st_reparse_tag", 0) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1)


def discover_projects(dataset_root):
    root = Path(dataset_root)
    projects = []
    def on_error(error):
        print(f"No se pudo explorar una carpeta: {error}")

    for folder, directories, filenames in os.walk(root, followlinks=False, onerror=on_error):
        for name in list(directories):
            try:
                if _is_link(Path(folder) / name):
                    directories.remove(name)
            except OSError as error:
                directories.remove(name)
                on_error(error)
        directories.sort(key=str.casefold)
        if any(name.casefold() == "paper.pdf" for name in filenames):
            projects.append(Path(folder).resolve())
            directories.clear()
    return sorted(projects, key=lambda path: str(path).casefold())


def select_project(dataset_root):
    if not dataset_root or not Path(dataset_root).is_dir():
        print("Primero selecciona una carpeta dataset válida con la opción 2.")
        return None
    projects = discover_projects(dataset_root)
    if not projects:
        print("No se encontraron proyectos: cada carpeta debe contener paper.pdf.")
        return None
    print(f"\nCarpeta dataset: {dataset_root}")
    print("Proyectos disponibles:")
    for number, project in enumerate(projects, start=1):
        print(f"  {number}. {project.name}")
        print(f"     Carpeta: {project}")
    while True:
        choice = input("Selecciona un proyecto (0 para cancelar): ").strip()
        if choice == "0":
            return None
        if choice.isdecimal() and 1 <= int(choice) <= len(projects):
            return projects[int(choice) - 1]
        print("Selecciona un número de la lista.")


def _collect_files(project, incidents):
    files = []
    def on_error(error):
        incidents.append({"archivo": str(error.filename or project), **issue("carpeta", str(error), "error")})

    for folder, directories, filenames in os.walk(project, followlinks=False, onerror=on_error):
        for name in list(directories):
            path = Path(folder) / name
            try:
                is_link = _is_link(path)
            except OSError as error:
                directories.remove(name)
                incidents.append({"archivo": str(path), **issue("carpeta", str(error), "error")})
                continue
            if is_link:
                directories.remove(name)
                incidents.append({"archivo": str(path), **issue("carpeta", "Enlace de carpeta sin recorrer.")})
        directories.sort(key=str.casefold)
        for name in sorted(filenames, key=str.casefold):
            path = Path(folder) / name
            try:
                if _is_link(path):
                    incidents.append({"archivo": str(path), **issue("archivo", "Enlace de archivo sin recorrer.")})
                elif path.is_file():
                    files.append(path)
            except OSError as error:
                incidents.append({"archivo": str(path), **issue("archivo", str(error), "error")})
    return files


def _destination(project, path):
    relative = path.relative_to(project)
    first_folder = relative.parts[0].casefold()
    if first_folder == "data":
        return "Data", "datos"
    if first_folder == "supplements":
        return "Supplements", "suplemento"
    if path.suffix.lower() == ".pdf":
        return "Papers", "paper"
    return "Supplements", "documentacion"


def print_import_report(report):
    print("\n=== Resultado de la extracción ===")
    print(f"Base de datos: {report['base_de_datos']}")
    print(f"Proyectos.project_id={report['project_id']}: {report['proyecto']}")
    print(f"Carpeta: {report['carpeta']}")
    for table in FILE_TABLES:
        documents = [item for item in report["archivos"] if item["tabla"] == table]
        print(f"\n  {table}: {len(documents)} archivos")
        for item in documents:
            print(f"    [{table}.id={item['id']}] {item['archivo']} | {item['operacion']} | {item['estado']}")
            print(f"      Ruta: {item['ruta']}")
    counters = report["recuento"]
    print(f"\nInsertados: {counters['insertado']} | Actualizados: {counters['actualizado']} | Reutilizados: {counters['reutilizado']} | Conservados: {counters['conservado']} | Fallos de guardado: {counters['fallido']}")
    for status in ("correcto", "parcial", "error", "no_compatible"):
        print(f"  Archivos con extracción {status}: {sum(item['estado'] == status for item in report['archivos'])}")
    print("\n=== Información no serializada o que no se pudo interpretar ===")
    if not report["incidencias"]:
        print("Sin incidencias detectadas.")
    for incident in report["incidencias"]:
        print(f"  - {incident['archivo']} | {incident['ubicacion']} | {incident['nivel']}: {incident['mensaje']}")
        if "representacion_original" in incident:
            print(f"    Representación original: {incident['representacion_original']}")
    print("Primera pasada del paper: texto e índice de tablas guardados. Usa la opción 7 para extraer sus matrices y revisarlas.")
    if report.get("informe"):
        print(f"Informe JSON: {report['informe']}")


def ingest_project(project_directory, database_path, progress=print, *, force=False):
    project = Path(project_directory).resolve()
    if not project.is_dir() or not (project / "paper.pdf").is_file():
        raise ValueError("La carpeta seleccionada debe contener paper.pdf.")
    report = {
        "proyecto": project.name,
        "carpeta": str(project),
        "base_de_datos": str(Path(database_path).resolve()),
        "iniciado_en": datetime.now(timezone.utc).isoformat(),
        "relectura_forzada": force,
        "archivos": [],
        "incidencias": [],
        "recuento": {key: 0 for key in ("insertado", "actualizado", "reutilizado", "conservado", "fallido")},
    }
    files = _collect_files(project, report["incidencias"])
    connection = open_database(database_path)
    try:
        prepare_import(connection)
        project_record = get_or_create_project(connection, project)
        report["project_id"] = project_record["project_id"]
        progress(f"\nProyecto activo: {project.name}\nCarpeta: {project}\nArchivos encontrados: {len(files)}")
        if force:
            progress('Relectura forzada: se procesan los archivos actuales y se conservan las versiones y revisiones anteriores.')
        for number, path in enumerate(files, start=1):
            table, role = _destination(project, path)
            relative = str(path.relative_to(project))
            progress(f"\n[{number}/{len(files)}] Carpeta: {path.parent}\nLeyendo: {path.name} | Destino: {table} | Rol: {role}")
            previous = get_document(connection, table, report["project_id"], path)
            previous_content = parse_content(previous)
            try:
                digest = file_hash(path)
            except OSError:
                digest = None
            if (
                not force and digest and previous_content
                and previous_content.get("sha256") == digest
                and previous_content.get("version_esquema") == SCHEMA_VERSION
                and previous_content.get("version_extractor", 1) == extractor_version(path, defer_pdf_tables=table == 'Papers')
                and previous_content.get("estado_extraccion") in ("correcto", "parcial")
                and not any(item.get("nivel") == "error" for item in previous_content.get("incidencias", []))
            ):
                payload = previous_content
                document_id, operation = previous["id"], "reutilizado"
                progress("Sin cambios: se reutiliza el contenido almacenado.")
            else:
                options = {'defer_pdf_tables': False} if path.suffix.lower() == '.pdf' and table != 'Papers' else {}
                payload = extract_file(path, progress, digest, **options)
                payload["rol"] = role
                payload["ruta_relativa"] = relative
                try:
                    document_id, operation = save_document(connection, table, report["project_id"], path, payload)
                except (OSError, ValueError, TypeError, sqlite3.Error) as error:
                    document_id, operation = None, "fallido"
                    payload["incidencias"].append(issue("SQLite", f"No se pudo guardar: {error}.", "error"))
                progress(f"{operation.capitalize()}: {table}.id={document_id} | {payload['estado_extraccion']}")
            report["recuento"][operation] += 1
            report["archivos"].append({
                "archivo": relative, "ruta": str(path.resolve()), "tabla": table,
                "id": document_id, "operacion": operation, "estado": payload["estado_extraccion"],
            })
            report["incidencias"].extend({"archivo": relative, **item} for item in payload["incidencias"])
            if table == "Papers" and document_id is not None and operation != "conservado" and payload.get("datos") is not None:
                try:
                    structure_id, created = ensure_paper_structure(connection, document_id)
                    report["archivos"][-1]["estructura_id"] = structure_id
                    progress(f"Estructura interna {'generada' if created else 'reutilizada'}: EstructurasPaper.estructura_id={structure_id}.")
                except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as error:
                    report["incidencias"].append({"archivo": relative, **issue("estructura interna", f"No se pudo generar la estructura: {error}.", "error")})
    finally:
        connection.close()

    report["finalizado_en"] = datetime.now(timezone.utc).isoformat()
    report_path = Path(database_path).resolve().parent / "reports" / f"project_{report['project_id']}_last.json"
    try:
        report_path.parent.mkdir(exist_ok=True)
        report["informe"] = str(report_path)
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    except OSError as error:
        report.pop("informe", None)
        report["incidencias"].append({"archivo": str(report_path), **issue("informe", f"No se pudo guardar el informe: {error}.", "error")})
    print_import_report(report)
    return report
