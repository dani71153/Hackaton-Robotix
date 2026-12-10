"""Administra SQLite, la carpeta raíz del dataset y su estructura."""

import json
from pathlib import Path
import sqlite3

from ui.console_formatting import clear_screen, pause_screen, print_wrapped
from ui.dataset_structure import read_dataset_structure
from ui.database_viewer import show_database
from services.ingestion import ingest_project, select_project
from storage.structure_repository import ensure_structure_schema
from storage.table_repository import ensure_table_schema
from ui.structure_viewer import show_structure_menu
from ui.table_viewer import show_table_menu
from ui.project_manager import show_project_manager
from ui.review_report_viewer import show_report_menu
from ia_integration.analysis import ensure_ai_schema, show_ai_menu


BASE_DIR = Path(__file__).resolve().parent
DATABASE_PATH = BASE_DIR / "database.db"
CONFIG_PATH = BASE_DIR / "config.json"


def initialize_database(database_path=None):
    database_path = Path(database_path) if database_path is not None else DATABASE_PATH
    if database_path.exists():
        confirmation = input(
            "La base de datos ya existe. Se borrarán todos sus registros.\n"
            "¿Quieres borrarla y crearla de nuevo? [s/N]: "
        ).strip().lower()
        if confirmation not in ("s", "si", "sí"):
            print("Operación cancelada. La base de datos se conserva.")
            return
        database_path.unlink()

    tables = ensure_database(database_path)
    print(f"Base de datos '{database_path.name}' inicializada correctamente.")
    print(f"\nTablas disponibles ({len(tables)}):")
    for table_name in tables:
        print(f"  - {table_name}")


def ensure_database(database_path):
    """Crea el esquema y conserva los datos de una base existente."""
    connection = sqlite3.connect(database_path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")

        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS Proyectos (
                project_id INTEGER PRIMARY KEY,
                nombre TEXT,
                ruta TEXT,
                estado INTEGER DEFAULT 0,
                resultados TEXT,
                conclusiones TEXT,
                fecha_revision DATETIME
            )
            """
        )

        for table_name in ("Papers", "Data", "Supplements"):
            connection.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {table_name} (
                    id INTEGER PRIMARY KEY,
                    project_id INTEGER,
                    archivo TEXT,
                    ruta TEXT,
                    contenido TEXT,
                    estado INTEGER DEFAULT 0,
                    resultados TEXT,
                    FOREIGN KEY (project_id) REFERENCES Proyectos (project_id)
                )
                """
            )

        ensure_structure_schema(connection)
        ensure_table_schema(connection)
        ensure_ai_schema(connection)
        connection.commit()
        tables = connection.execute(
            """
            SELECT name
            FROM sqlite_master
            WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
            ORDER BY name
            """
        ).fetchall()
    finally:
        connection.close()

    return [row[0] for row in tables]


def load_dataset_root():
    """Recupera la carpeta guardada si todavía existe."""
    try:
        config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        print(f"No se pudo leer la configuración: {error}")
        return None

    dataset_root = config.get("dataset_root") if isinstance(config, dict) else None
    if not isinstance(dataset_root, str) or not dataset_root.strip():
        print("La configuración no contiene una ruta de dataset válida.")
        return None

    directory = CONFIG_PATH.parent / Path(dataset_root).expanduser()
    if not directory.is_dir():
        print(f"La carpeta guardada ya no está disponible: {dataset_root}")
        return None

    return str(directory.resolve())


def select_dataset_directory(current_directory=None, *, save=True):
    """Abre el selector de carpetas y guarda la ruta elegida."""
    try:
        import tkinter as tk
        from tkinter import filedialog
    except ImportError:
        selected_directory = input('Ruta de la carpeta dataset (Enter para cancelar): ').strip()
    else:
        try:
            window = tk.Tk()
            try:
                window.withdraw()
                window.attributes("-topmost", True)
                selected_directory = filedialog.askdirectory(
                    parent=window, title="Selecciona la carpeta dataset",
                    initialdir=current_directory or str(BASE_DIR), mustexist=True,
                )
            finally:
                window.destroy()
        except tk.TclError:
            selected_directory = input('Ruta de la carpeta dataset (Enter para cancelar): ').strip()

    if not selected_directory:
        print("Selección cancelada. Se conserva la ruta anterior.")
        return current_directory

    directory = (BASE_DIR / Path(selected_directory).expanduser()).resolve()
    if not directory.is_dir():
        print("La carpeta seleccionada no está disponible.")
        return current_directory

    dataset_root = str(directory.resolve())
    print(f"Dataset seleccionado: {dataset_root}")
    if not save:
        return dataset_root
    try:
        CONFIG_PATH.write_text(
            json.dumps({"dataset_root": dataset_root if not directory.is_relative_to(CONFIG_PATH.parent)
                        else directory.relative_to(CONFIG_PATH.parent).as_posix()}, ensure_ascii=False, indent=2)
            + "\n",
            encoding="utf-8",
        )
    except OSError as error:
        print(f"La ruta queda en memoria, pero no se pudo guardar: {error}")
    else:
        print(f"Ruta guardada en: {CONFIG_PATH}")

    return dataset_root


def main(*, database_path=None, dataset_directory=None):
    clear_screen()
    database_path = Path(database_path) if database_path is not None else DATABASE_PATH
    dataset_root = dataset_directory if dataset_directory is not None else load_dataset_root()
    active_project = None

    while True:
        print("\n=== Configuración del proyecto ===")
        print_wrapped(f"Dataset: {dataset_root or 'sin seleccionar'}")
        print_wrapped(f"Proyecto activo: {active_project or 'sin seleccionar'}")
        print_wrapped(f"Base de datos: {database_path} | {'disponible' if database_path.is_file() else 'pendiente de inicializar'}")
        print("1. Inicializar la base de datos")
        print("2. Seleccionar el directorio dataset")
        print("3. Leer estructura del dataset")
        print("4. Primera pasada: extraer proyecto y localizar tablas")
        print("5. Consultar base de datos: archivos y tablas relacionadas")
        print("6. Explorar estructura interna de los papers")
        print("7. Segunda pasada: extraer, visualizar y archivar tablas")
        print('8. Administrar proyectos: consultar, releer o eliminar')
        print('9. IA: extracción configurable, verificación y cobertura')
        print('10. Fase 5: generar expedientes JSON y HTML en outputs (sin IA)')
        print("0. Salir")
        option = input("Selecciona una opción: ").strip()
        clear_screen()
        wait_for_result = option in ('1', '2', '3', '4')
        try:
            if option == "1":
                if database_path == DATABASE_PATH:
                    initialize_database()
                else:
                    initialize_database(database_path)
            elif option == "2":
                selected_dataset = select_dataset_directory(dataset_root)
                if selected_dataset != dataset_root:
                    active_project = None
                dataset_root = selected_dataset
            elif option == "3":
                read_dataset_structure(dataset_root)
            elif option == "4":
                selected_project = select_project(dataset_root)
                if selected_project is not None:
                    active_project = selected_project
                    clear_screen()
                    ingest_project(active_project, database_path)
            elif option == "5":
                show_database(database_path)
            elif option == "6":
                show_structure_menu(database_path)
            elif option == "7":
                show_table_menu(database_path)
            elif option == '8':
                result = show_project_manager(database_path)
                if result:
                    if result['accion'] == 'releido':
                        active_project = Path(result['ruta'])
                    elif active_project is not None and Path(active_project).resolve() == Path(result['ruta']).resolve():
                        active_project = None
            elif option == '9':
                show_ai_menu(database_path)
            elif option == '10':
                show_report_menu(database_path)
            elif option == "0":
                print("Programa finalizado.")
                break
            else:
                print("Opción inválida. Elige una opción entre 0 y 10.")
                wait_for_result = True
        except (OSError, ValueError, sqlite3.Error) as error:
            print(f"No se pudo completar la operación: {error}")
            wait_for_result = True
            wait_for_result = True
        if wait_for_result:
            pause_screen()
        clear_screen()


if __name__ == "__main__":
    try:
        main()
    except (EOFError, KeyboardInterrupt):
        print("\nPrograma finalizado.")
