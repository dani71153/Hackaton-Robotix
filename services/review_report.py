"""Expedientes reproducibles JSON/HTML desde una instantánea SQLite de solo lectura."""

from collections import Counter
from contextlib import closing
from contextvars import ContextVar
from datetime import datetime, timezone
import hashlib
from html import escape
import json
from pathlib import Path
from uuid import uuid4

from ia_integration import analysis, complementary, logical_verification as logical
from storage.repository import open_database


REPORT_VERSION = 'fase5.3'
OUTPUT_DIRECTORY = ContextVar('directorio_expedientes',default=None)
POLARITY_NOTE = ('La polaridad favorable o contradictoria no está registrada por cita. '
                 'Se conserva el veredicto de la evaluación que la utilizó, sin atribuir polaridad a cada fragmento.')
PENDING_MODULES = ['Verificación de datos y suplementos.', 'Interpretación de figuras.',
                   'Ejecución de código y reproducción de resultados.']


def _json(value):
    return json.dumps(value,ensure_ascii=False,allow_nan=False,indent=2)


def _section_path(sections, identifier):
    names=[]; visited=set()
    while identifier in sections and identifier not in visited:
        visited.add(identifier); section=sections[identifier]
        names.append(section['titulo_original']); identifier=section['padre_id']
    return ' > '.join(reversed(names)) or None


def _location(paper, structure, sections, block=None, *, page=None, start=None, end=None):
    return {'paper_id':paper['id'],'archivo':paper['archivo'],'ruta':paper['ruta'],
        'estructura_id':structure['estructura_id'],'version_estructura':structure['version'],
        'sha256_pdf':structure['sha256'],'bloque_id':block['bloque_id'] if block else None,
        'pagina':page if page is not None else block.get('pagina') if block else None,
        'seccion_id':block.get('seccion_id') if block else None,
        'seccion':_section_path(sections,block.get('seccion_id')) if block else None,
        'tipo':block.get('tipo') if block else None,
        'bbox':json.loads(block['bbox']) if block and isinstance(block.get('bbox'),str) else block.get('bbox') if block else None,
        'inicio_caracter':start,'fin_caracter':end,
        'referencia_offsets':'matriz canónica del contexto archivado del intento; inicio incluido y fin excluido'
                            if block and block.get('tabla') else 'texto del bloque; inicio incluido y fin excluido' if block else
                            'texto de la página en la extracción guardada; inicio incluido y fin excluido'}


def _origins(connection, claim, context, initial, paper, structure, sections, blocks, valid):
    sources=(context or {}).get('fuentes_originales') or []
    if not sources:
        sources=[dict(r) for r in connection.execute('''SELECT o.*,b.pagina FROM OrigenesAfirmacion o
            JOIN Bloques b ON b.estructura_id=o.estructura_id AND b.bloque_id=o.bloque_id
            WHERE o.afirmacion_id=? ORDER BY o.origen_id''',(claim['afirmacion_id'],))]
        sources.extend(dict(r) for r in connection.execute('''SELECT h.*,r.bloque_id,
            json_extract(r.entrada_json,'$.bloque.pagina') AS pagina FROM HallazgosComplementarios h
            JOIN RevisionesComplementarias r ON r.revision_id=h.revision_id WHERE h.afirmacion_id=? ORDER BY h.hallazgo_id''',
            (claim['afirmacion_id'],)))
    if not sources:
        primary=(context or {}).get('origen_fragmento') or {}
        page=primary.get('pagina',1 if initial.get('primera_pagina') else None)
        return [{'fragmento_original':claim['fragmento_original'],'fuente_vigente':valid,
                 'ubicacion':_location(paper,structure,sections,page=page,
                    start=claim['inicio_caracter'],end=claim['fin_caracter'])}]
    return [{'fragmento_original':source['fragmento_original'],'fuente_vigente':valid,
             'extraccion_ia_id':source.get('extraccion_ia_id'),'revision_complementaria_id':source.get('revision_id'),
             'ubicacion':_location(paper,structure,sections,blocks.get(source['bloque_id']),page=source.get('pagina'),
                start=source['inicio_caracter'],end=source['fin_caracter'])} for source in sources]


def _verification(connection, run, fingerprint, paper, structure, sections, current_blocks):
    snapshot=json.loads(run['entrada_json'])
    blocks={b['bloque_id']:b for b in snapshot.get('bloques',[])}
    citations=[]; alerts=[]
    for citation in connection.execute('SELECT * FROM CitasVerificacion WHERE verificacion_id=? ORDER BY cita_id',(run['verificacion_id'],)):
        block=blocks.get(citation['bloque_id'])
        literal=bool(block and block['texto'][citation['inicio_caracter']:citation['fin_caracter']]==citation['fragmento_original'])
        exists=citation['bloque_id'] in current_blocks
        if not literal or not exists:
            alerts.append(f"Cita {citation['cita_id']} del intento {run['verificacion_id']}: ubicación o fragmento inconsistente.")
        citations.append({'cita_id':citation['cita_id'],'fragmento_original':citation['fragmento_original'],
            'bloque_id':citation['bloque_id'],
            'polaridad':'no_registrada','literal_comprobado':literal,'bloque_existe':exists,
            'veredicto_de_la_evaluacion':run['veredicto'],
            'ubicacion':_location(paper,structure,sections,block,
                start=citation['inicio_caracter'],end=citation['fin_caracter'])})
    response=json.loads(run['respuesta_json'])
    expected=[]
    legacy=run['version_prompt']!=analysis.VERIFICATION_PROMPT_VERSION
    if run['estado']=='completado':
        try:
            expected=analysis.validate_verification(response,snapshot,legacy=legacy)
            saved={(c['bloque_id'],c['ubicacion']['inicio_caracter'],c['ubicacion']['fin_caracter'],c['fragmento_original']) for c in citations}
            required={(c['bloque_id'],c['inicio_caracter'],c['fin_caracter'],c['fragmento_original']) for c in expected}
            if saved!=required:
                alerts.append(f"Intento {run['verificacion_id']}: las citas archivadas no corresponden a la respuesta original.")
        except (ValueError,TypeError,KeyError):
            alerts.append(f"Intento {run['verificacion_id']}: la respuesta original no conserva una verificación válida.")
    for citation in citations:
        matched=next((c for c in expected if c['bloque_id']==citation['bloque_id']
            and c['inicio_caracter']==citation['ubicacion']['inicio_caracter'] and c['fin_caracter']==citation['ubicacion']['fin_caracter']),{})
        citation.update({key:matched.get(key) for key in ('clasificacion','fundamento_adicional','inferencia','pertinencia','suficiencia','inicio_fundamento','fin_fundamento')})
        if matched.get('tabla'):
            citation['tabla']=matched['tabla']
            citation['celdas_fundamento']=matched.get('celdas_fundamento',[])
            citation['tramos_fundamento']=matched.get('tramos_fundamento',[])
            citation['ubicacion']['tabla']=matched['tabla']
        citation['polaridad']=matched.get('clasificacion') or 'no_registrada'
        citation['repeticion_literal_del_origen']=logical.repeats_original(citation['fragmento_original'],snapshot)
    return {'verificacion_id':run['verificacion_id'],'pasada':run['pasada'],'estado':run['estado'],
        'veredicto':run['veredicto'],'provisional':True,'modelo':run['modelo'],
        'contexto_vigente':bool(not legacy and fingerprint and run['huella_entrada']==fingerprint),
        'version_protocolo':run['version_prompt'],
        'evaluacion_logica':logical.legacy_audit(response,snapshot) if legacy else response.get('evaluacion_logica'),
        'justificacion':run['justificacion'],'limitaciones':json.loads(run['limitaciones_json']),
        'informacion_faltante':json.loads(run['faltantes_json']),'error':run['error'],
        'creado_en':run['creado_en'],'finalizado_en':run['finalizado_en'],
        'bloques_consultados':[dict(r) for r in connection.execute('''SELECT bloque_id,estado,usado_evidencia
            FROM RevisionBloques WHERE verificacion_id=? ORDER BY bloque_id''',(run['verificacion_id'],))],
        'evidencias':citations,'alertas_trazabilidad':alerts}


def _claim(connection, claim, coverage, initial, paper, structure, sections, blocks):
    context=None; source_error=''
    try:
        context=analysis._verification_context(connection,claim['afirmacion_id'])
    except ValueError as error:
        source_error=str(error)
    fingerprint=analysis.verification_fingerprint(context) if context else None
    history=[_verification(connection,dict(r),fingerprint,paper,structure,sections,blocks)
        for r in connection.execute('SELECT * FROM VerificacionesAfirmacion WHERE afirmacion_id=? ORDER BY pasada DESC',(claim['afirmacion_id'],))]
    selected=coverage['ultimas'].get(claim['afirmacion_id'])
    current=next((v for v in history if selected and v['verificacion_id']==selected['verificacion_id']),None)
    if current and current['alertas_trazabilidad']:
        current=None
    status=('evaluada' if current else 'fuente_no_vigente' if source_error else 'trazabilidad_inconsistente'
            if selected else 'pendiente_actualizacion' if any(v['estado']=='completado' for v in history) else 'pendiente')
    citations=current['evidencias'] if current else []
    return {'afirmacion_id':claim['afirmacion_id'],'id':claim['id_respuesta'],'afirmacion':claim['afirmacion'],
        'fragmento_original':claim['fragmento_original'],'estado':status,'error_fuente':source_error,
        'origenes':_origins(connection,claim,context,initial,paper,structure,sections,blocks,context is not None),
        'veredicto_final':current['veredicto'] if current else None,'provisional':True,
        'verificacion_vigente_id':current['verificacion_id'] if current else None,
        'justificacion':current['justificacion'] if current else '',
        'evaluacion_logica':current['evaluacion_logica'] if current else None,
        'evidencias':{'favorables':[c for c in citations if c['clasificacion']=='Supporting'],
            'contradictorias':[c for c in citations if c['clasificacion']=='Contradicting'],
            'reformulaciones':[c for c in citations if c['clasificacion']=='Restatement'],
            'contextuales':[c for c in citations if c['clasificacion']=='Contextual'],
            'insuficientes':[c for c in citations if c['clasificacion']=='Insufficient'],
            'sin_polaridad_registrada':[c for c in citations if not c['clasificacion']],
            'nota':'Clasificación individual registrada por la IA y sometida a restricciones de fundamento adicional; interpretación provisional.' if current else POLARITY_NOTE},
        'limitaciones':current['limitaciones'] if current else [],
        'informacion_faltante':current['informacion_faltante'] if current else [],'historial':history}


def _build(connection, paper_id, analysis_id, generated_at):
    if type(paper_id) is not int or (analysis_id is not None and type(analysis_id) is not int):
        raise ValueError('Selecciona IDs válidos de paper y análisis.')
    paper=connection.execute('''SELECT p.*,pr.nombre AS proyecto FROM Papers p JOIN Proyectos pr
        ON pr.project_id=p.project_id WHERE p.id=?''',(paper_id,)).fetchone()
    if not paper:
        raise ValueError('El paper seleccionado no existe.')
    paper=dict(paper)
    choices=[dict(r) for r in connection.execute('''SELECT a.*,e.activa,
        (SELECT count(*) FROM Afirmaciones c WHERE c.analisis_id=a.analisis_id AND c.formato='fase1') AS afirmaciones
        FROM AnalisisSemanticos a JOIN EstructurasPaper e ON e.estructura_id=a.estructura_id
        WHERE e.paper_id=? AND json_extract(a.entrada_json,'$.fase')=1
        ORDER BY (a.estado='en_proceso'),(afirmaciones=0),a.analisis_id DESC''',(paper_id,))]
    selected=next((r for r in choices if r['analisis_id']==analysis_id),None) if analysis_id is not None else next((r for r in choices if r['activa']),None)
    if analysis_id is not None and not selected:
        raise ValueError('El análisis seleccionado no pertenece a ese paper o no contiene extracción de afirmaciones.')
    structure=connection.execute('SELECT * FROM EstructurasPaper WHERE estructura_id=?',(selected['estructura_id'],)).fetchone() if selected else connection.execute(
        'SELECT * FROM EstructurasPaper WHERE paper_id=? AND activa=1',(paper_id,)).fetchone()
    if not structure:
        raise ValueError('Genera primero la estructura interna del paper.')
    structure=dict(structure)
    blocks={r['bloque_id']:dict(r) for r in connection.execute('SELECT * FROM Bloques WHERE estructura_id=? ORDER BY orden',(structure['estructura_id'],))}
    sections={r['seccion_id']:dict(r) for r in connection.execute('SELECT * FROM Secciones WHERE estructura_id=?',(structure['estructura_id'],))}
    claims=[]; coverage=None; extraction=None
    if selected:
        coverage=analysis.verification_coverage(None,selected['analisis_id'],connection=connection)
        initial=json.loads(selected['entrada_json'])
        claims=[_claim(connection,c,coverage,initial,paper,structure,sections,blocks) for c in coverage['afirmaciones']]
        extraction=coverage.get('complementaria')
    verdicts={key:sum(c['veredicto_final']==key for c in claims) for key in analysis.VERDICTS}
    verdicts['Sin veredicto vigente']=sum(c['veredicto_final'] is None for c in claims)
    evaluated=sum(verdicts[k] for k in analysis.VERDICTS)
    resolved=verdicts['Verified']+verdicts['Contradicted']
    current_ids={c['verificacion_vigente_id'] for c in claims if c['verificacion_vigente_id'] is not None}
    reviewed={b['bloque_id'] for c in claims for v in c['historial'] if v['verificacion_id'] in current_ids
              for b in v['bloques_consultados'] if b['estado']=='Revisado' and b['bloque_id'] in blocks}
    def metric(n,d):
        return {'numerador':n,'denominador':d,'porcentaje':100*n/d if d else 0.0}
    extraction_states={b['bloque_id']:b['estado_extraccion'] for b in extraction['bloques']} if extraction else {}
    verification_states={b['bloque_id']:b['estado'] for b in coverage['bloques']} if coverage else {}
    latest_errors={}
    if selected:
        for r in connection.execute('SELECT bloque_id,estado,error FROM RevisionesComplementarias WHERE analisis_id=? ORDER BY revision_id',(selected['analisis_id'],)):
            latest_errors[r['bloque_id']]=dict(r)
        for r in connection.execute('SELECT bloque_id,estado,error FROM ExtraccionesBloqueIA WHERE analisis_id=? ORDER BY extraccion_ia_id',(selected['analisis_id'],)):
            latest_errors.setdefault(r['bloque_id'],dict(r))
    pending_blocks=[]
    for identifier,block in blocks.items():
        ext=extraction_states.get(identifier,'Sin texto' if not block['texto'].strip() else 'Pendiente')
        ver=verification_states.get(identifier,'Pendiente')
        if ext not in ('Fase 1','Complementaria') or ver!='Revisado':
            latest=latest_errors.get(identifier,{})
            pending_blocks.append({'bloque_id':identifier,'extraccion':ext,'verificacion':ver,
                'ultimo_error_extraccion':latest.get('error','') if latest.get('estado')=='error' else '',
                'ubicacion':_location(paper,structure,sections,block)})
    alerts=[message for c in claims for v in c['historial'] for message in v['alertas_trazabilidad']]
    report={'version_informe':REPORT_VERSION,'generado_en':generated_at,'fase':5,'provisional':True,
        'paper':{key:paper[key] for key in ('id','project_id','proyecto','archivo','ruta')},
        'estructura':{key:structure[key] for key in ('estructura_id','version','activa','sha256','huella_extraccion','titulo_documento')},
        'analisis':{'analisis_id':selected['analisis_id'] if selected else None,'estado':selected['estado'] if selected else 'sin_analisis',
            'criterio':'Análisis seleccionado explícitamente.' if analysis_id is not None else
                       'Análisis más reciente de la estructura activa, priorizando ejecuciones terminadas y con afirmaciones.',
            'otros_analisis':[{'analisis_id':r['analisis_id'],'estructura_id':r['estructura_id'],'estado':r['estado'],
                              'afirmaciones':r['afirmaciones']} for r in choices if not selected or r['analisis_id']!=selected['analisis_id']]},
        'resumen_general':{'total_afirmaciones':len(claims),'distribucion_veredictos':verdicts,
            'cobertura_documental_verificacion':metric(len(reviewed),len(blocks)),
            'verificacion':metric(evaluated,len(claims)),'resolucion':metric(resolved,len(claims)),
            'cobertura_extraccion':metric(extraction['cubiertos'],extraction['con_texto']) if extraction else None,
            'bloques_totales':len(blocks),'bloques_sin_texto':sum(not b['texto'].strip() for b in blocks.values())},
        'afirmaciones':claims,
        'inconsistencias_y_pendientes':{
            'contradicciones_detectadas':[c['id'] for c in claims if c['veredicto_final']=='Contradicted'],
            'evidencia_insuficiente':[c['id'] for c in claims if c['veredicto_final']=='Cannot be assessed'],
            'afirmaciones_pendientes':[{'id':c['id'],'estado':c['estado'],'error_fuente':c['error_fuente']} for c in claims if c['veredicto_final'] is None],
            'bloques_pendientes_o_error':pending_blocks,'alertas_trazabilidad':alerts},
        'alcance':{'fuente':'Datos almacenados en SQLite; no se ejecutan llamadas a IA durante la exportación.',
            'unidad':'Un análisis y sus ampliaciones complementarias por expediente; las ejecuciones independientes permanecen identificadas.',
            'veredictos':'Últimos veredictos vigentes del análisis, provisionales y limitados a los bloques consultados.',
            'polaridad_citas':'El protocolo lógico clasifica cada evidencia. Las evaluaciones anteriores mantienen su clasificación no registrada y no son vigentes.',
            'control_logico':logical.VERSION,'modulos_pendientes':PENDING_MODULES}}
    report['huella_contenido_sha256']=hashlib.sha256(analysis._json(report).encode('utf-8')).hexdigest()
    return report


def build_dossier(database_path, paper_id, analysis_id=None):
    with closing(open_database(database_path,readonly=True)) as connection:
        connection.execute('BEGIN')
        return _build(connection,paper_id,analysis_id,datetime.now(timezone.utc).isoformat())


def _e(value):
    return escape(str(value if value is not None else 'N/D'),quote=True)


def _list(values, empty='No registrado.'):
    return '<ul>'+''.join('<li>'+_e(v)+'</li>' for v in values)+'</ul>' if values else '<p class="muted">'+_e(empty)+'</p>'


def _badge(verdict):
    style={'Verified':'verified','Contradicted':'contradicted','Cannot be assessed':'unknown'}.get(verdict,'pending')
    return f'<span class="badge {style}">{_e(verdict or "Sin veredicto vigente")}</span>'


def _location_html(location):
    span=f" · caracteres {location['inicio_caracter']}:{location['fin_caracter']}" if location['inicio_caracter'] is not None else ''
    return ('<p class="location">'+_e(f"Paper {location['paper_id']} · estructura {location['estructura_id']} · página {location['pagina'] if location['pagina'] is not None else 'N/D'}")+
            _e(f" · bloque {location['bloque_id']}" if location['bloque_id'] is not None else ' · texto de la página')+_e(span)+
            '<br>'+_e(location['seccion'] or 'Sección sin identificar')+'<br><span class="path">'+_e(location['ruta'])+'</span></p>')


def _citations_html(citations):
    parts=[]
    for c in citations:
        note='<p class="warning">La cita presenta una inconsistencia de trazabilidad.</p>' if not c['literal_comprobado'] or not c['bloque_existe'] else ''
        classification='<p><strong>'+_e(c['clasificacion'])+'</strong> · pertinencia '+_e(c['pertinencia'])+' · suficiencia '+_e(c['suficiencia'])+'</p>' if c.get('clasificacion') else ''
        proof=c.get('fundamento_adicional')
        if len(c.get('tramos_fundamento',[]))>1:
            proof='\n[... celdas intermedias no citadas ...]\n'.join(p['fragmento_original'] for p in c['tramos_fundamento'])
        foundation=('<h4>Fundamento adicional</h4><blockquote><pre>'+_e(proof)+'</pre></blockquote><p>Inferencia: '+_e(c['inferencia'])+'</p>') if proof else ''
        circular=('<p class="muted">La cita incluye el enunciado original; el control lógico utiliza por separado el fundamento adicional.</p>'
                  if c.get('fundamento_adicional') else '<p class="warning">El fragmento reproduce la afirmación original. Por sí solo no constituye verificación.</p>') if c.get('repeticion_literal_del_origen') else ''
        table=''
        if c.get('tabla'):
            t=c['tabla']
            rows=''.join('<tr><td>'+_e(f"F{cell['fila']}C{cell['columna']}")+'</td><td>'+
                _e(cell['etiqueta_fila'])+'</td><td>'+_e(cell['encabezado'])+'</td><td>'+
                _e(json.dumps(cell['valor'],ensure_ascii=False))+'</td></tr>' for cell in t['celdas'])
            table=('<h4>'+_e(t['titulo'])+'</h4><p class="location">'+
                _e(f"{t['tabla_registro']} ID {t['registro_id']} · revisión {t['revision'] or 'sin archivar'} · encabezados {t['encabezados_estado']} · revisión {t['estado_revision']}")+
                '</p><div class="scroll"><table><thead><tr><th>Celda fuente</th><th>Fila</th><th>Columna</th><th>Valor exacto</th></tr></thead><tbody>'+rows+'</tbody></table></div>')
        quote=c['fragmento_original']
        if c.get('tabla',{}).get('intervalo_incluye_celdas_no_citadas'):
            note+='<p class="muted">Cita por celdas no contiguas: se muestran solo los tramos citados. Los offsets delimitan el intervalo completo del origen.</p>'
            quote='\n[... celdas intermedias no citadas ...]\n'.join(p['fragmento_original'] for p in c['tabla']['tramos'])
        parts.append('<div class="citation">'+classification+_location_html(c['ubicacion'])+note+circular+
                     '<blockquote><pre>'+_e(quote)+'</pre></blockquote>'+table+foundation+'</div>')
    return ''.join(parts) or '<p class="muted">Sin citas registradas para esta evaluación.</p>'


STYLE = '''
:root{color-scheme:light;font-family:system-ui,-apple-system,"Segoe UI",sans-serif;color:#172638;background:#f3f5f7}
*{box-sizing:border-box}body{margin:0}main{max-width:1120px;margin:auto;padding:40px 28px 72px}header{border-bottom:3px solid #20455d;padding-bottom:24px;margin-bottom:24px}
h1{font-size:2rem;line-height:1.25;margin:8px 0 16px}h2{font-size:1.45rem;margin:36px 0 16px}h3{margin:0 0 12px}h4{margin:22px 0 8px}
p,li{line-height:1.6}a{color:#135c89}pre{font-family:inherit;white-space:pre-wrap;overflow-wrap:anywhere;margin:0;line-height:1.65}
.eyebrow{font-size:.8rem;letter-spacing:.08em;text-transform:uppercase;color:#436277}.muted,.location{color:#526477;font-size:.9rem}.path{overflow-wrap:anywhere}
.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px}.metric,.claim{background:white;border:1px solid #d4dfe6;padding:22px;border-radius:6px}.metric strong{display:block;font-size:1.8rem;margin-bottom:8px}.metric small{display:block;margin-top:6px;color:#526477}
.claim{margin:20px 0;scroll-margin-top:18px}.claim-title{font-size:1.15rem;font-weight:600}.badge{display:inline-block;border-radius:4px;padding:5px 9px;font-size:.8rem;font-weight:650;margin:3px 0}.verified{background:#e1f1e8;color:#185839}.contradicted{background:#f9e2e2;color:#8b2626}.unknown{background:#fff0d0;color:#795318}.pending{background:#e9edf2;color:#46556a}
blockquote{border-left:3px solid #b0c6d5;background:#f6f9fb;margin:10px 0;padding:14px 18px}.warning{background:#fff3d6;padding:12px 16px;border-left:3px solid #bc8a20}.citation{margin:14px 0}table{width:100%;border-collapse:collapse;background:white;font-size:.9rem}th,td{text-align:left;vertical-align:top;border-bottom:1px solid #dbe3e9;padding:11px;overflow-wrap:anywhere}th{background:#e9eff4}details{margin:16px 0}summary{cursor:pointer;font-weight:600;padding:10px 0}.history{border-top:1px solid #dbe3e9;padding:16px 0}.scroll{overflow-x:auto}footer{margin-top:36px;border-top:1px solid #ccd7df;padding-top:20px;color:#526477;font-size:.85rem}
@media print{body{background:white}main{max-width:none;padding:0}.claim{break-inside:avoid}a{color:inherit}details{display:block}.metrics{grid-template-columns:repeat(4,1fr)}}
'''


def _page(title, body):
    return '<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+_e(title)+'</title><style>'+STYLE+'</style></head><body><main>'+body+'</main></body></html>'


def render_html(report):
    structure=report['estructura']; paper=report['paper']; overview=report['resumen_general']
    parts=['<header><div class="eyebrow">Fase 5 · Expediente de revisión provisional</div><h1>'+_e(structure['titulo_documento'])+'</h1>',
        '<p>'+_e(paper['proyecto'])+' · Paper '+_e(paper['id'])+' · '+_e(paper['archivo'])+'</p>',
        '<p class="muted">Análisis '+_e(report['analisis']['analisis_id'])+' · estructura '+_e(structure['version'])+
        ' · generado '+_e(report['generado_en'])+'</p></header>',
        '<h2>Resumen general</h2><div class="metrics">']
    for label,key in [('Cobertura documental de verificación','cobertura_documental_verificacion'),('Afirmaciones evaluadas','verificacion'),('Resolución','resolucion'),('Cobertura de extracción','cobertura_extraccion')]:
        value=overview[key]
        parts.append('<div class="metric"><strong>'+_e(f"{value['porcentaje']:.1f}%" if value else 'N/D')+'</strong>'+_e(label)+
                     '<small>'+_e(f"{value['numerador']} / {value['denominador']}" if value else 'Cobertura no disponible para esta fuente.')+'</small></div>')
    parts.extend(['</div><p>'+_e(f"{overview['total_afirmaciones']} afirmaciones · {overview['bloques_totales']} bloques · {overview['bloques_sin_texto']} bloques sin texto.")+'</p>',
        '<table><thead><tr><th>Veredicto</th><th>Afirmaciones</th></tr></thead><tbody>'])
    parts.extend('<tr><td>'+_badge(k if k in analysis.VERDICTS else None)+'</td><td>'+_e(v)+'</td></tr>' for k,v in overview['distribucion_veredictos'].items())
    parts.extend(['</tbody></table><p class="muted">Verificación incluye Cannot be assessed. Resolución incluye Verified y Contradicted. La cobertura documental cuenta bloques únicos consultados.</p>',
        '<h2>Alcance</h2>',_list([report['alcance']['veredictos'],report['alcance']['unidad'],report['analisis']['criterio']]),
        '<p class="warning">'+_e(report['alcance']['polaridad_citas'])+'</p>', '<h2>Índice de afirmaciones</h2><ol>'])
    parts.extend('<li><a href="#afirmacion-'+_e(c['id'])+'">'+_e(c['id']+' · '+c['afirmacion'])+'</a> '+_badge(c['veredicto_final'])+'</li>' for c in report['afirmaciones'])
    parts.append('</ol><h2>Resultados individuales</h2>')
    if not report['afirmaciones']:
        parts.append('<p class="warning">No hay afirmaciones identificadas en el análisis seleccionado. La revisión de afirmaciones permanece pendiente.</p>')
    for c in report['afirmaciones']:
        parts.extend(['<article class="claim" id="afirmacion-'+_e(c['id'])+'"><h3>'+_e(c['id'])+' '+_badge(c['veredicto_final'])+'</h3>',
            '<p class="claim-title">'+_e(c['afirmacion'])+'</p><p class="muted">ID global: '+_e(c['afirmacion_id'])+' · '+_e(c['estado'])+'</p>'])
        for source in c['origenes']:
            parts.extend(['<h4>Fragmento original</h4>',_location_html(source['ubicacion']),
                '<blockquote><pre>'+_e(source['fragmento_original'])+'</pre></blockquote>'])
        if c['error_fuente']:
            parts.append('<p class="warning">'+_e(c['error_fuente'])+'</p>')
        if c['evaluacion_logica']:
            logic=c['evaluacion_logica']; test=logic['prueba_circularidad']
            parts.append('<h4>Control lógico y prueba de circularidad</h4><p>'+_e('Prueba superada: '+('sí' if test['superada'] else 'no'))+
                ' · pertinencia '+_e(logic['pertinencia'])+' · suficiencia '+_e(logic['suficiencia'])+'</p><p>'+_e(logic['condiciones_variables'])+
                '</p><p>Sin la afirmación: '+_e(test['conclusion_sin_afirmacion'])+'</p><p>Inferencia: '+_e(logic['inferencia'])+'</p>')
        parts.extend(['<h4>Justificación del último veredicto vigente</h4><p>'+_e(c['justificacion'] or 'Evaluación pendiente o desactualizada; consulta el historial.')+'</p>',
            '<h4>Evidencias favorables · Supporting</h4>',_citations_html(c['evidencias']['favorables']),
            '<h4>Evidencias contradictorias · Contradicting</h4>',_citations_html(c['evidencias']['contradictorias']),
            '<h4>Reformulaciones, contexto y evidencia insuficiente</h4>',_citations_html(c['evidencias']['reformulaciones']+c['evidencias']['contextuales']+c['evidencias']['insuficientes']+c['evidencias']['sin_polaridad_registrada']),
            '<p class="muted">'+_e(c['evidencias']['nota'])+'</p>',
            '<h4>Limitaciones</h4>',_list(c['limitaciones']),'<h4>Información faltante</h4>',_list(c['informacion_faltante']),
            '<details><summary>Historial de verificaciones ('+_e(len(c['historial']))+')</summary>'])
        for v in c['historial']:
            parts.extend(['<div class="history"><h4>Verificación '+_e(v['verificacion_id'])+' · pasada '+_e(v['pasada'])+' '+_badge(v['veredicto'])+'</h4>',
                '<p class="muted">'+_e(v['estado'])+' · '+_e(v['modelo'])+' · '+('Contexto vigente' if v['contexto_vigente'] else 'Contexto histórico')+'</p>',
                '<p>'+_e(v['justificacion'] or v['error'])+'</p>',_citations_html(v['evidencias']),_list(v['alertas_trazabilidad'],empty=''),'</div>'])
            if v['version_protocolo']!=logical.VERSION:
                parts.append('<p class="warning">Protocolo anterior sin control lógico: requiere nueva evaluación. Se conserva únicamente como historial.</p>')
        parts.append('</details></article>')
    pending=report['inconsistencias_y_pendientes']
    parts.extend(['<h2>Inconsistencias y pendientes</h2><h3>Contradicciones detectadas · veredictos provisionales</h3>',
        _list(pending['contradicciones_detectadas'],empty='Sin afirmaciones con veredicto vigente Contradicted.'),
        '<h3>Evidencia insuficiente</h3>',_list(pending['evidencia_insuficiente'],empty='Sin veredictos vigentes Cannot be assessed.'),
        '<h3>Afirmaciones pendientes</h3>',_list([c['id']+' · '+c['estado'] for c in pending['afirmaciones_pendientes']],empty='Sin afirmaciones pendientes.'),
        '<h3>Alertas de trazabilidad</h3>',_list(pending['alertas_trazabilidad'],empty='Sin inconsistencias detectadas en las citas archivadas.'),
        '<details><summary>Bloques pendientes o con errores ('+_e(len(pending['bloques_pendientes_o_error']))+')</summary><div class="scroll"><table><thead><tr><th>Bloque</th><th>Página / sección</th><th>Extracción</th><th>Verificación</th><th>Error de extracción</th></tr></thead><tbody>'])
    for b in pending['bloques_pendientes_o_error']:
        parts.append('<tr><td>'+_e(b['bloque_id'])+'</td><td>'+_e(b['ubicacion']['pagina'])+' · '+_e(b['ubicacion']['seccion'])+'</td><td>'+_e(b['extraccion'])+'</td><td>'+_e(b['verificacion'])+'</td><td>'+_e(b['ultimo_error_extraccion'])+'</td></tr>')
    parts.extend(['</tbody></table></div></details><h2>Módulos pendientes</h2>',_list(PENDING_MODULES),
        '<footer><p>Fuente original: <span class="path">'+_e(paper['ruta'])+'</span></p><p>SHA-256 del PDF: '+_e(structure['sha256'])+'</p>',
        '<p>Huella del expediente: '+_e(report['huella_contenido_sha256'])+'</p><p>Generado localmente desde SQLite. Sin llamadas adicionales a IA.</p></footer>'])
    return _page(structure['titulo_documento'],''.join(parts))


def export_dossiers(database_path, paper_id=None, analysis_id=None, *, selection=None, output_dir=None):
    """Publica una carpeta nueva solo cuando todos sus JSON y HTML están escritos."""
    if analysis_id is not None and paper_id is None:
        raise ValueError('Indica el paper al seleccionar un análisis específico.')
    if selection is not None and (paper_id is not None or analysis_id is not None or not isinstance(selection,dict)
                                  or not selection or any(type(k) is not int or type(v) is not int for k,v in selection.items())):
        raise ValueError('Indica una selección de expedientes o un paper individual.')
    generated=datetime.now(timezone.utc)
    reports=[]; errors=[]
    with closing(open_database(database_path,readonly=True)) as connection:
        connection.execute('BEGIN')
        ids=list(selection) if selection is not None else ([paper_id] if paper_id is not None else
            [r[0] for r in connection.execute('SELECT DISTINCT paper_id FROM EstructurasPaper WHERE activa=1 ORDER BY paper_id')])
        for identifier in ids:
            try:
                chosen_analysis=selection[identifier] if selection is not None else analysis_id
                reports.append(_build(connection,identifier,chosen_analysis,generated.isoformat()))
            except ValueError as error:
                if paper_id is not None:
                    raise
                errors.append({'paper_id':identifier,'error':str(error)})
    if not reports:
        raise ValueError('No hay papers con estructura disponible para generar expedientes.')
    base=Path(database_path).resolve().parent
    configured_root=output_dir if output_dir is not None else OUTPUT_DIRECTORY.get()
    root=Path(configured_root).resolve() if configured_root is not None else (base/'outputs').resolve()
    if configured_root is None and not root.is_relative_to(base):
        raise ValueError('La carpeta outputs queda fuera del directorio de la base de datos.')
    token=uuid4().hex
    final=root/f"revision_{generated.strftime('%Y%m%dT%H%M%S%fZ')}_{token[:8]}"
    staging=root/f'.preparando_{token}'
    files={}; entries=[]; distribution=Counter()
    for report in reports:
        identifier=report['paper']['id']; prefix=f'paper_{identifier}'
        files[f'{prefix}/expediente.json']=_json(report)+'\n'
        files[f'{prefix}/expediente.html']=render_html(report)
        distribution.update(report['resumen_general']['distribucion_veredictos'])
        entries.append({'paper_id':identifier,'titulo':report['estructura']['titulo_documento'],
                        'analisis_id':report['analisis']['analisis_id'],'afirmaciones':report['resumen_general']['total_afirmaciones'],
                        'json':f'{prefix}/expediente.json','html':f'{prefix}/expediente.html'})
    summary={'version_informe':REPORT_VERSION,'generado_en':generated.isoformat(),'provisional':True,
             'papers_generados':len(entries),'afirmaciones_totales':sum(r['afirmaciones'] for r in entries),
             'distribucion_veredictos':dict(distribution),'expedientes':entries,'errores':errors,'llamadas_ia':0}
    files['resumen_coleccion.json']=_json(summary)+'\n'
    links=''.join('<tr><td>'+_e(r['paper_id'])+'</td><td><a href="'+_e(r['html'])+'">'+_e(r['titulo'])+'</a></td><td>'+_e(r['analisis_id'])+'</td><td>'+_e(r['afirmaciones'])+'</td></tr>' for r in entries)
    files['index.html']=_page('Expedientes de revisión','<header><div class="eyebrow">Fase 5 · Colección</div><h1>Expedientes de revisión</h1><p>'+_e(generated.isoformat())+'</p></header><p>'+_e(f"{len(entries)} papers · {summary['afirmaciones_totales']} afirmaciones · veredictos provisionales.")+'</p><table><thead><tr><th>Paper</th><th>Expediente</th><th>Análisis</th><th>Afirmaciones</th></tr></thead><tbody>'+links+'</tbody></table><h2>Distribución de veredictos</h2>'+_list([f'{k}: {v}' for k,v in distribution.items()])+'<h2>Incidencias de exportación</h2>'+_list([f"Paper {e['paper_id']}: {e['error']}" for e in errors],empty='Sin incidencias.')+'<p>Exportación local, sin llamadas a IA. Figuras, suplementos y reproducción mediante código quedan pendientes.</p>')
    files['manifest.json']=_json({'generado_en':generated.isoformat(),'base_origen':str(Path(database_path).resolve()),
        'archivos':[{'ruta':name,'sha256':hashlib.sha256(content.encode('utf-8')).hexdigest()} for name,content in files.items()]})+'\n'
    root.mkdir(parents=True,exist_ok=True)
    staging.mkdir(exist_ok=False)
    written=[]
    try:
        for name,content in files.items():
            destination=staging/name
            if not destination.resolve().is_relative_to(staging.resolve()):
                raise ValueError('La ruta del expediente queda fuera de outputs.')
            destination.parent.mkdir(parents=True,exist_ok=True)
            written.append(destination)
            destination.write_text(content,encoding='utf-8',newline='\n')
        staging.rename(final)
    except BaseException:
        for path in reversed(written):
            path.unlink(missing_ok=True)
        for directory in sorted({p.parent for p in written if p.parent!=staging},key=lambda p:len(p.parts),reverse=True):
            directory.rmdir()
        staging.rmdir()
        raise
    return {'directorio':str(final),'indice':str(final/'index.html'),'expedientes':[
        {**entry,'json':str(final/entry['json']),'html':str(final/entry['html'])} for entry in entries],
        'resumen_json':str(final/'resumen_coleccion.json'),'errores':errors,'llamadas_ia':0}
