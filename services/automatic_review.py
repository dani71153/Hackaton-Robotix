"""Ejecuta la revisión de una selección usando los registros reanudables existentes."""

from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
from importlib import import_module
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from ia_integration import analysis, client, complementary, providers
from services import ingestion, review_report, structure_service, table_extraction_service
from storage.repository import open_database


DEPENDENCIES = {'.pdf':'pymupdf','.xlsx':'openpyxl','.xls':'xlrd','.rda':'pyreadr','.rdata':'pyreadr'}
CONNECTION_SCHEMA = {'type':'object','properties':{'ok':{'type':'boolean'}},
                     'required':['ok'],'additionalProperties':False}
STAGE_ERRORS = (ValueError,OSError,sqlite3.Error,ImportError)


class ReviewPaused(Exception):
    """Pausa solicitada por el usuario en una etapa guiada."""


def discover_papers(dataset):
    catalog = {}
    for project in ingestion.discover_projects(dataset):
        for path in ingestion._collect_files(project,[]):
            if ingestion._destination(project,path)[0] == 'Papers':
                catalog[path.relative_to(dataset).as_posix()] = project
    return dict(sorted(catalog.items(),key=lambda item:item[0].casefold()))


def validate_paths(dataset,database,output,projects):
    if not dataset.is_dir():
        raise ValueError('El directorio del dataset no existe.')
    if database.exists() and not database.is_file():
        raise ValueError('La ruta de SQLite debe apuntar a un archivo.')
    if output.exists() and not output.is_dir():
        raise ValueError('La ruta de resultados debe apuntar a una carpeta.')
    if database == output:
        raise ValueError('Usa rutas distintas para la base de datos y los resultados.')
    for project in projects:
        for path in (database,output,database.parent/'reports',database.parent/'runtime'):
            if path.is_relative_to(project):
                raise ValueError('Ubica la base y los resultados fuera de las carpetas de los papers para evitar que se importen como suplementos.')


def check_dependencies(projects):
    modules = {'pymupdf'}
    for project in projects:
        modules.update(DEPENDENCIES[path.suffix.lower()] for path in ingestion._collect_files(project,[])
                       if path.suffix.lower() in DEPENDENCIES)
    unavailable = []
    for name in sorted(modules):
        try:
            import_module(name)
        except (ImportError,OSError):
            unavailable.append(name)
    if unavailable:
        raise ValueError('Dependencias no disponibles: '+', '.join(unavailable)+'. Instala requirements.txt en este entorno.')


def validate_connection(profile, key, progress=print):
    """Prueba autenticación, modelo y salida JSON con un mensaje sin datos del dataset."""
    with providers.using(profile,key):
        client.check_configuration()
        result, metadata = analysis._wait_for_claims({'prueba':True},profile.model,progress,
            instructions='Prueba de conexión. Devuelve solo el objeto JSON {"ok":true}.',
            schema=CONNECTION_SCHEMA,max_output_tokens=min(profile.max_tokens,1024))
    if result != {'ok':True} or result['ok'] is not True:
        raise client.AIError('La conexión respondió pero el modelo no produjo el JSON de prueba.',metadata)
    return metadata


def _verify_pending(database, analysis_id, attempted, ensure_connection, progress, on_error):
    analysis.recover_interrupted_verifications(database,analysis_id)
    coverage = analysis.verification_coverage(database,analysis_id)
    pending = [c for c in coverage['afirmaciones'] if c['afirmacion_id'] not in coverage['ultimas']]
    for count,claim in enumerate(pending,1):
        claim_id = claim['afirmacion_id']
        try:
            context = analysis.prepare_verification_context(database,claim_id)
            fingerprint = analysis.verification_fingerprint(context)
            identity = (claim_id,fingerprint)
            if identity in attempted:
                continue
            attempted.add(identity)
            progress(f"Verificación [{count}/{len(pending)}] · {claim['id_respuesta']}")
            for old in analysis.verification_history(database,claim_id):
                if old['estado']!='error' or old['huella_entrada']!=fingerprint or old['respuesta_json']=='{}':
                    continue
                try:
                    analysis.revalidate_verification(database,old['verificacion_id'],claim_id)
                except ValueError:
                    continue
                progress(f"Verificación {old['verificacion_id']} recuperada localmente.")
                break
            else:
                ensure_connection()
                analysis.run_verification(database,claim_id,expected_context=context,progress=progress)
        except STAGE_ERRORS as error:
            on_error('verificacion',f"{claim['id_respuesta']}: {error}")
    return analysis.verification_coverage(database,analysis_id)


def summarize_usage(accounts):
    tokens = [item['tokens']['total'] for item in accounts]
    costs = [item['costo_estimado']['total'] for item in accounts]
    return {'solicitudes':len(accounts),'tokens_conocidos':sum(t for t in tokens if t is not None),
            'tokens_entrada_conocidos':sum(item['tokens']['entrada'] or 0 for item in accounts),
            'tokens_salida_conocidos':sum(item['tokens']['salida_facturable'] or 0 for item in accounts),
            'solicitudes_sin_tokens':tokens.count(None),
            'costo_estimado_conocido_usd':str(sum((Decimal(c) for c in costs if c is not None),Decimal(0))),
            'solicitudes_sin_costo':costs.count(None)}


def run_review(dataset, database, output, selection, scopes, manual, review, profile, key, *,
               progress=print, review_tables=None, authorize_ai=None, inspect_claims=None):
    """Una ejecución sobre papers concretos. SQLite conserva el progreso y las respuestas."""
    from initialize import ensure_database

    dataset,database,output = (Path(p).expanduser().resolve() for p in (dataset,database,output))
    catalog = discover_papers(dataset)
    selected = list(catalog) if selection == 'all' else list(dict.fromkeys(selection))
    if not selected or any(name not in catalog for name in selected):
        raise ValueError('La selección está vacía o contiene papers que ya no existen en el dataset.')
    projects = dict.fromkeys(catalog[name] for name in selected)
    validate_paths(dataset,database,output,projects)
    check_dependencies(projects)
    if 'manual' in scopes and any(not manual.get(name) for name in selected):
        raise ValueError('Configura los IDs de bloques manuales para cada paper seleccionado.')
    database.parent.mkdir(parents=True,exist_ok=True)
    output.mkdir(parents=True,exist_ok=True)
    lock = hashlib.sha256(str(database).casefold().encode('utf-8')).hexdigest()[:32]
    with analysis._execution_lock(database,lock,create=True), providers.using(profile,key):
        if database.exists():
            with closing(open_database(database,readonly=True)):
                pass
        ensure_database(database)
        return _run_selected(dataset,database,output,selected,catalog,scopes,manual,review,profile,key,progress,
                             review_tables,authorize_ai,inspect_claims)


def _run_selected(dataset,database,output,selected,catalog,scopes,manual,review,profile,key,progress,
                  review_tables,authorize_ai,inspect_claims):
    run_id = uuid4().hex
    log = output/f'ejecucion_{run_id}.jsonl'
    summary_path = output/f'ejecucion_{run_id}.json'
    summary = {'ejecucion':run_id,'base':str(database),'proveedor':profile.provider,'modelo':profile.model,
               'alcance':scopes,'revision_complementaria':review,'estado':'en_proceso',
               'papers':[],'errores':[],'registro':str(log),'resumen':str(summary_path)}
    artifacts = {}
    imported = {}
    paper_ids = set()
    connection_test = None
    connection_error = None
    baseline = set()
    with closing(open_database(database,readonly=True)) as conn:
        baseline.update(r['solicitud_local'] for r in analysis._usage_entries(conn))

    def event(stage,message,paper=None,level='info'):
        item = {'fecha_utc':datetime.now(timezone.utc).isoformat(),'etapa':stage,'paper':paper,'nivel':level,'mensaje':message}
        with log.open('a',encoding='utf-8') as handle:
            handle.write(json.dumps(item,ensure_ascii=False,allow_nan=False)+'\n')
        if level in ('error','advertencia'):
            summary['errores'].append(item)
        progress(message)

    def connection_ready():
        nonlocal connection_test,connection_error
        if connection_error:
            raise connection_error
        if connection_test is None:
            try:
                client.check_configuration()
            except client.AIError as error:
                connection_error = error
                raise
            event('conexion',f'Validando conexión con {client.provider_label()} y el modelo {profile.model}.')
            try:
                connection_test = validate_connection(profile,key,lambda msg:event('conexion',msg))
            except client.AIError as error:
                connection_error = error
                raise

    def checkpoint():
        temporary = summary_path.with_suffix('.tmp')
        temporary.write_text(json.dumps(summary,ensure_ascii=False,allow_nan=False,indent=2)+'\n',encoding='utf-8')
        temporary.replace(summary_path)

    def usage_for(paper_id):
        with closing(open_database(database,readonly=True)) as conn:
            return [analysis._account_for_run(row) for row in analysis._usage_entries(conn,paper_id)
                    if row['solicitud_local'] not in baseline]

    try:
        paused = False
        for number,name in enumerate(selected,1):
            paper = {'archivo':name,'estado':'en_proceso'}
            summary['papers'].append(paper)
            stage = 'preprocesamiento'
            context = None
            error_count = len(summary['errores'])
            authorized = False

            def paper_connection():
                nonlocal authorized
                if authorize_ai is not None and not authorized:
                    if not authorize_ai(name,stage,context):
                        raise ReviewPaused('Revisión pausada antes del siguiente envío a IA.')
                    authorized = True
                connection_ready()

            try:
                event(stage,f'Paso 1 de 6 · Preparar paper {number}/{len(selected)} · {name}',name)
                project = catalog[name]
                if project not in imported:
                    imported[project] = ingestion.ingest_project(project,database,progress=lambda msg:event(stage,msg,name))
                    for issue in imported[project]['incidencias']:
                        if issue['nivel']=='error':
                            event(stage,f"{issue.get('archivo','')}: {issue['mensaje']}",name,'advertencia')
                # El reporte vincula cada PDF del proyecto con su ID real en SQLite.
                source = next((f for f in imported[project]['archivos'] if f['tabla']=='Papers'
                    and Path(f['ruta'])==dataset/name),None)
                if source is None or source['id'] is None or source['operacion'] in ('fallido','conservado'):
                    raise ValueError('No hay una extracción vigente del PDF seleccionado.')
                paper_id = source['id']
                paper_ids.add(paper_id)
                paper['paper_id'] = paper_id
                structure = structure_service.generate_for_paper(database,paper_id)[0]
                structure_id = structure['estructura_id']
                stage = 'tablas'
                event(stage,'Paso 2 de 6 · Extraer matrices de las tablas.',name)
                matrices = table_extraction_service.run_second_pass(database,paper_id,structure_id,progress=lambda msg:event(stage,msg,name))
                paper['tablas'] = {k:matrices[k] for k in ('extraidas','reutilizadas','anteriores','errores')}
                if matrices['errores']:
                    event(stage,f"{matrices['errores']} matrices pendientes por error de extracción.",name,'advertencia')
                if review_tables is not None:
                    decision = review_tables(database,paper_id,structure_id)
                    paper['validacion_tablas'] = decision
                    if not decision['continuar']:
                        raise ReviewPaused('Revisión pausada en las tablas. Las aprobaciones se guardaron en SQLite.')
                    event(stage,f"Tablas validadas: {decision['revisadas']} · sin matriz: {decision['sin_matriz']}.",name)
                stage = 'extraccion'
                event(stage,'Paso 3 de 6 · Extraer afirmaciones del alcance seleccionado.',name)
                configuration = {'selecciones':scopes,'bloques_manuales':manual.get(name,[]) if 'manual' in scopes else []}
                context = analysis.prepare_extraction_context(database,paper_id,configuration,structure_id)
                with closing(open_database(database,readonly=True)) as conn:
                    cached = analysis._find_extraction(conn,context,profile.model)
                if not cached or cached['estado']!='completado':
                    paper_connection()
                identifier,created = analysis.run_analysis(database,paper_id,configuration=configuration,
                    structure_id=structure_id,expected_context=context,progress=lambda msg:event(stage,msg,name))
                artifacts[paper_id]=identifier
                paper.update(analisis_id=identifier,extraccion_nueva=created)
                coverage = analysis.extraction_coverage(database,identifier)
                paper['extraccion'] = {k:coverage[k] for k in ('completados','seleccionados','cobertura_seleccion','cobertura_documental')}
                if coverage['completados']<coverage['seleccionados']:
                    event(stage,'Extracción inicial parcial. Se conservan las afirmaciones válidas.',name,'advertencia')
                attempted = set()
                stage = 'verificacion'
                event(stage,'Paso 4 de 6 · Verificar afirmaciones y citar sus evidencias.',name)
                if inspect_claims is not None and not inspect_claims(database,identifier,name):
                    raise ReviewPaused('Revisión pausada antes de verificar las afirmaciones. La extracción quedó guardada.')
                def verify():
                    return _verify_pending(database,identifier,attempted,paper_connection,
                        lambda msg:event(stage,msg,name),lambda category,msg:event(category,msg,name,'error'))
                verified = verify()
                if review:
                    stage = 'complementaria'
                    event(stage,'Paso 5 de 6 · Revisar el texto pendiente.',name)
                    plan = complementary.plan_review(database,identifier,model=profile.model)
                    if plan['pasos']:
                        try:
                            paper_connection()
                            complementary.run_pending(database,identifier,expected_plan=plan,progress=lambda msg:event(stage,msg,name))
                        except STAGE_ERRORS as error:
                            event(stage,str(error),name,'error')
                    state = complementary.coverage(database,identifier)
                    paper['complementaria'] = {k:state[k] for k in ('cubiertos','con_texto','porcentaje')}
                    stage = 'verificacion_complementaria'
                    verified = verify()
                else:
                    event('complementaria','Paso 5 de 6 · Revisión complementaria desactivada.',name)
                paper['verificacion'] = {k:verified[k] for k in ('identificadas','evaluadas','resueltas','progreso','resolucion','cobertura_documental')}
                paper['estado'] = 'completado' if len(summary['errores'])==error_count else 'parcial'
                event('cobertura',f"{name} · {verified['evaluadas']}/{verified['identificadas']} afirmaciones evaluadas · cobertura documental de verificación {verified['cobertura_documental']:.1f}%.",name)
            except ReviewPaused as request:
                paused = True
                paper['estado'] = 'pausado'
                event(stage,str(request),name)
            except STAGE_ERRORS as error:
                if stage=='extraccion' and context is not None:
                    with closing(open_database(database,readonly=True)) as conn:
                        saved = analysis._find_extraction(conn,context,profile.model)
                    if saved and saved['estado'] in ('completado','parcial','error'):
                        paper['analisis_id'] = saved['analisis_id']
                        artifacts[paper['paper_id']] = saved['analisis_id']
                paper['estado'] = 'parcial' if paper.get('analisis_id') else 'error'
                event(stage,str(error),name,'error')
            if paper.get('paper_id'):
                usage = summarize_usage(usage_for(paper['paper_id']))
                paper['consumo_revision'] = usage
                event('consumo',f"{name} · {usage['solicitudes']} solicitudes nuevas · {usage['tokens_conocidos']:,} tokens conocidos · "
                     f"USD {usage['costo_estimado_conocido_usd']} estimados de importe conocido · {usage['solicitudes_sin_costo']} costos N/D.",name)
            checkpoint()
            if paused:
                break
        if artifacts:
            try:
                event('expedientes','Paso 6 de 6 · Generar expedientes HTML y JSON con el avance guardado.')
                summary['expedientes'] = review_report.export_dossiers(database,selection=artifacts,output_dir=output)
                for error in summary['expedientes']['errores']:
                    event('expedientes',f"Paper {error['paper_id']}: {error['error']}",level='error')
            except STAGE_ERRORS as error:
                event('expedientes',str(error),level='error')
        summary['estado'] = 'pausado' if paused else 'completado' if not summary['errores'] else 'parcial' if artifacts else 'error'
    except (KeyboardInterrupt,EOFError):
        summary['estado'] = 'interrumpido'
        event('ejecucion','Ejecución interrumpida. Vuelve a ejecutar para continuar el trabajo guardado.')
    finally:
        accounts = [item for paper_id in sorted(paper_ids) for item in usage_for(paper_id)]
        probe = connection_test or (connection_error.metadata if connection_error else None)
        if probe:
            summary['prueba_conexion'] = summarize_usage([probe['contabilidad']]) if 'contabilidad' in probe else {
                'solicitudes':1,'solicitudes_sin_tokens':1,'solicitudes_sin_costo':1}
        summary['consumo_revision'] = summarize_usage(accounts)
        checkpoint()
    return summary
