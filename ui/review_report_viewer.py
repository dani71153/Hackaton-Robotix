"""Exportación local de expedientes y apertura opcional de su índice HTML."""

from contextlib import closing
from pathlib import Path
import webbrowser

from services.review_report import export_dossiers
from storage.repository import open_database
from .console_formatting import clear_screen, panel, pause_screen, print_wrapped


def show_report_menu(database_path, *, paper_id=None, analysis_id=None):
    with closing(open_database(database_path,readonly=True)) as connection:
        if analysis_id is not None:
            row=connection.execute('''SELECT e.paper_id FROM AnalisisSemanticos a JOIN EstructurasPaper e
                ON e.estructura_id=a.estructura_id WHERE a.analisis_id=?''',(analysis_id,)).fetchone()
            if not row or (paper_id is not None and paper_id!=row['paper_id']):
                raise ValueError('El análisis no pertenece al paper seleccionado.')
            paper_id=row['paper_id']
        papers=[dict(r) for r in connection.execute('''SELECT p.id,p.archivo,pr.nombre FROM Papers p
            JOIN Proyectos pr ON pr.project_id=p.project_id WHERE EXISTS(
                SELECT 1 FROM EstructurasPaper e WHERE e.paper_id=p.id AND e.activa=1) ORDER BY p.id''')]
    clear_screen()
    print(panel('FASE 5 · EXPEDIENTES DE VERIFICACIÓN',
        'Exportación local en outputs: JSON y HTML legible sin conexión.\n'
        'Sin nuevas llamadas a IA. Conserva citas, métricas, pendientes e historial.\n'
        'Veredictos provisionales. Figuras, suplementos y reproducción de código quedan pendientes.'))
    if paper_id is None:
        if not papers:
            print_wrapped('No hay papers con estructura disponible para generar expedientes.'); pause_screen(); return
        for number,paper in enumerate(papers,1):
            print_wrapped(f"{number}. {paper['nombre']} / {paper['archivo']} · Papers.id={paper['id']}")
        choice=input('Paper (número de la lista) · t: todos · 0: volver: ').strip().lower()
        if choice=='0':
            return
        if choice!='t':
            if not choice.isdecimal() or not 1<=int(choice)<=len(papers):
                raise ValueError('Selecciona un paper de la lista o t para todos.')
            paper_id=papers[int(choice)-1]['id']
    result=export_dossiers(database_path,paper_id,analysis_id)
    print(panel('EXPEDIENTES GENERADOS',
        f"{len(result['expedientes'])} papers · {len(result['errores'])} incidencias\n"
        f"Carpeta: {result['directorio']}\nÍndice HTML: {result['indice']}\n"
        f"Resumen JSON: {result['resumen_json']}\nCada paper contiene expediente.json y expediente.html.\n"
        'Consumo adicional de IA: 0 tokens.'))
    if result['errores']:
        print(panel('PAPERS QUE REQUIEREN REVISIÓN','\n'.join(f"Paper {r['paper_id']}: {r['error']}" for r in result['errores'])))
    if input('a: abrir el índice HTML · Enter/0: volver: ').strip().lower()=='a':
        webbrowser.open(Path(result['indice']).resolve().as_uri())
