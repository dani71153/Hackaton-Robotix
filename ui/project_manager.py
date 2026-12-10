"""Consulta, relectura y eliminación confirmada de proyectos registrados."""

from services.project_service import delete_project, get_project_summary, reread_project
from storage.repository import list_projects, open_database
from .console_formatting import clear_screen, format_table, panel, pause_screen, print_wrapped


def _summary_text(summary):
    project = summary['proyecto']
    return panel('PROYECTO SELECCIONADO', f"{project['nombre']}\nID: {project['project_id']}\nCarpeta: {project['ruta']}") + '\n\n' + format_table(
        ['Registros relacionados', 'Cantidad'], [[name, count] for name, count in summary['registros'].items()])


def show_project_manager(database_path):
    while True:
        clear_screen()
        connection = open_database(database_path, readonly=True)
        try:
            projects = [dict(row) for row in list_projects(connection)]
        finally:
            connection.close()
        if not projects:
            print_wrapped('Todavía no hay proyectos registrados. Usa la opción 4 para extraer uno.')
            pause_screen()
            return None
        print(panel('ADMINISTRAR PROYECTOS', 'Selecciona un proyecto registrado para releerlo o eliminarlo de la base de datos.'))
        print(format_table(['Opción', 'Proyecto', 'Papers', 'Data', 'Supplements'], [
            [index, project['nombre'], project['papers'], project['data'], project['supplements']]
            for index, project in enumerate(projects, 1)
        ]))
        choice = input('Proyecto (0 para volver): ').strip()
        if choice in ('0', 'q'):
            return None
        if not choice.isdecimal() or not 1 <= int(choice) <= len(projects):
            print_wrapped('Selecciona un proyecto de la lista.')
            pause_screen()
            continue
        project = projects[int(choice) - 1]
        summary = get_project_summary(database_path, project['project_id'])
        clear_screen()
        print(_summary_text(summary))
        print_wrapped('\n1. Releer todos los archivos del proyecto\n2. Eliminar el proyecto de la base de datos\n3. Consultar tablas y registros relacionados\n0. Volver a proyectos')
        action = input('Acción del proyecto: ').strip()
        if action == '0':
            continue
        if action == '3':
            from .database_viewer import show_project_tables
            show_project_tables(database_path,project['project_id'])
            continue
        if action == '1':
            clear_screen()
            print_wrapped(f"Releyendo: {project['nombre']}\nSe conservan los IDs, revisiones manuales e historial. Los archivos ausentes no se borran automáticamente.")
            report = reread_project(database_path, project['project_id'], print_wrapped)
            pause_screen()
            return {'accion': 'releido', 'ruta': project['ruta'], 'informe': report}
        if action == '2':
            clear_screen()
            print(_summary_text(summary))
            print_wrapped('\nSe eliminarán estos registros de SQLite, incluidas todas las versiones y revisiones de tablas del proyecto.\n'
                          'Antes se guardará una copia de la base y se trasladarán las tablas exportadas y el último informe al respaldo.\n'
                          'La carpeta original del dataset se conserva.')
            token = f"ELIMINAR {project['project_id']}"
            confirmation = input(f'Escribe {token} para confirmar (Enter para cancelar): ').strip().upper()
            if confirmation != token:
                print_wrapped('Eliminación cancelada.')
                pause_screen()
                continue
            result = delete_project(database_path, project['project_id'], expected=summary)
            print_wrapped(f"Proyecto eliminado de SQLite: {project['nombre']}\nRespaldo de la base y salidas: {result['respaldo']}")
            pause_screen()
            return {'accion': 'eliminado', 'ruta': project['ruta'], 'respaldo': result['respaldo']}
        print_wrapped('Selecciona una acción de la lista.')
        pause_screen()
