"""Matrices guardadas como evidencia local, con referencias reproducibles por celda."""

import hashlib
import json
import re

from extractors.pdf_table_extractor import is_indexed_table, validate_rows
from services.table_service import _saved_candidate
from storage.table_repository import get_table_extraction, table_context


VERSION = 'matrices_citables.1'
MAX_TABLES = 3
MIN_SCORE = 0.08
CELL_LINE = re.compile(r'^F([1-9][0-9]*)C([1-9][0-9]*) = (.+)$',re.M)
QUOTED_CELL = re.compile(r'\s*F([1-9][0-9]*)C([1-9][0-9]*)\s*=\s*(.*?)\s*')
TABLE_REFERENCE = re.compile(r'\b(?:table|tabla)\s+(S?\d+[A-Za-z]?)\b',re.I)
INSTRUCTIONS = ('Las matrices se transmiten completas como bloques tipo tabla: cada línea F<n>C<m> = valor_JSON '
    'identifica una celda física, con filas y columnas desde 1. Los valores conservan sus tipos y no se convierten. '
    'Para citar datos, copia literalmente líneas completas F<n>C<m>, incluidas sus coordenadas. '
    'fundamento_adicional debe incluir al menos una celda del cuerpo de datos, no solo el título o encabezados. '
    'Usa encabezados, etiqueta de fila y notas para comprobar población, modelo, variables y condiciones. '
    'Una tabla del propio paper puede fundamentar una comprobación documental; no se exige reproducir '
    'estadísticas ni ejecutar código en esta fase. No se garantiza veracidad externa ni calidad de extracción. '
    'Conserva las advertencias sobre encabezados propuestos o celdas no interpretadas.')


def _hash(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(',',':')).encode('utf-8')).hexdigest()


def _search_text(value):
    # Solo recuperación: conserva intactos los valores y las citas que se envían.
    return re.sub(r'(?<=[^\W\d_])-\s*\n\s*(?=[^\W\d_])','',value)


def _tokens(value):
    from .complementary import _tokens as tokenize
    return set(tokenize(_search_text(value)))


def evidence_candidate(connection, block_id):
    context=table_context(connection,block_id)
    data=json.loads(context['datos'])
    if not isinstance(data,dict):
        raise ValueError('El bloque no conserva datos tabulares compatibles.')
    indexed=is_indexed_table(data)
    extraction=get_table_extraction(connection,context) if indexed else None
    matrix_data=json.loads(extraction['datos_json']) if extraction and extraction['estado']=='extraida' else data
    source_rows=matrix_data.get('filas') if isinstance(matrix_data,dict) else None
    archives=connection.execute("SELECT * FROM TablasArchivadas WHERE bloque_id=? AND metodo IN ('guardado','segunda_pasada') ORDER BY revision DESC",(block_id,)).fetchall()
    for row in archives:
        try:
            candidate=json.loads(row['datos_json'])
            if not isinstance(candidate,dict):
                continue
            digest=hashlib.sha256((json.dumps(candidate,ensure_ascii=False,allow_nan=False,sort_keys=True,indent=2)+'\n').encode('utf-8')).hexdigest()
            if (digest!=row['huella_datos'] or any(candidate.get(k)!=context[k] for k in ('bloque_id','estructura_id','paper_id','sha256_fuente'))):
                continue
            if indexed and (not extraction or extraction['estado']!='extraida' or any(
                    candidate.get(key)!=extraction[field] for key,field in (
                        ('extraccion_id','extraccion_id'),('huella_indice','huella_indice'),
                        ('version_extractor_tablas','version_extractor')))):
                continue
            validate_rows(candidate['filas'])
            if source_rows is None or _hash(candidate['filas'])!=_hash(source_rows):
                continue
        except (ValueError,TypeError,KeyError):
            continue
        return context,candidate,{'tabla_registro':'TablasArchivadas','registro_id':row['tabla_id'],'revision':row['revision'],
            'huella_registro':row['huella_datos'],'estado_revision':row['estado_revision']}
    candidate=_saved_candidate(connection,context)
    validate_rows(candidate['filas'])
    return context,candidate,{'tabla_registro':'ExtraccionesTabla' if candidate.get('extraccion_id') else 'Bloques',
        'registro_id':candidate.get('extraccion_id') or block_id,'revision':None,
        'huella_registro':_hash(candidate),'estado_revision':'pendiente'}


def serialize_table(context, candidate, source):
    rows=candidate['filas']; profile=candidate.get('ficha') or {}
    validate_rows(rows)
    title=(profile.get('titulo') or {}).get('texto') or 'Tabla sin título identificado'
    columns=[{'columna':c['columna'],'texto':c['texto']} for c in (profile.get('encabezados') or {}).get('columnas',[])]
    notes=[n.get('texto') or n.get('texto_original') or '' for n in profile.get('notas',[]) if isinstance(n,dict)]
    lines=[f'Matriz de tabla: {title}']
    for r,row in enumerate(rows,1):
        lines.extend(f'F{r}C{c} = '+json.dumps(value,ensure_ascii=False,allow_nan=False) for c,value in enumerate(row,1))
    metadata={**source,'version_formato':VERSION,'sha256_pdf':context['sha256_fuente'],
        'huella_matriz':_hash(rows),'titulo':title,'numero_filas':len(rows),
        'numero_columnas':max(map(len,rows),default=0),'encabezados':columns,'notas':notes,
        'filas_cuerpo':profile.get('filas_cuerpo',[]),'filas_titulo':profile.get('filas_titulo',[]),
        'filas_encabezados':(profile.get('encabezados') or {}).get('filas',[]),
        'filas_sin_clasificar':profile.get('filas_sin_clasificar',[]),
        'incidencias':candidate.get('incidencias',[]),
        'encabezados_estado':(profile.get('encabezados') or {}).get('estado','pendiente')}
    return {'bloque_id':context['bloque_id'],'pagina':context['pagina'],'tipo':'tabla',
        'texto':'\n'.join(lines),'origen':'matriz_tabla_canonica','inicio_caracter':None,'fin_caracter':None,
        'bbox':json.dumps(candidate.get('bbox')),'seccion_id':context['seccion_id'],
        'seccion':None,'tabla':metadata}


def available_tables(connection, structure_id):
    tables=[]; unavailable=[]
    for row in connection.execute("SELECT bloque_id FROM Bloques WHERE estructura_id=? AND tipo='tabla' ORDER BY orden",(structure_id,)).fetchall():
        try:
            context,candidate,source=evidence_candidate(connection,row['bloque_id'])
            block=serialize_table(context,candidate,source)
            section=connection.execute('SELECT titulo_original FROM Secciones WHERE seccion_id=?',(context['seccion_id'],)).fetchone()
            block['seccion']=section[0] if section else None
            tables.append(block)
        except (ValueError,TypeError,KeyError) as error:
            unavailable.append({'bloque_id':row['bloque_id'],'motivo':str(error)})
    return tables,unavailable


def select_tables(connection, claim, candidates):
    tables,_=available_tables(connection,claim['estructura_id'])
    rejected={r[0] for r in connection.execute("SELECT bloque_id FROM BloquesCandidatosAfirmacion WHERE afirmacion_id=? AND pertinencia='no_pertinente'",(claim['afirmacion_id'],))}
    explicit={b['bloque_id'] for b in candidates if b['tipo']=='tabla'}
    query=claim['afirmacion']+'\n'+claim['fragmento_original']
    terms=_tokens(query)
    references={m.group(1).casefold() for m in TABLE_REFERENCE.finditer(query+'\n'+'\n'.join(b['texto'] for b in candidates))}
    ranked=[]
    for table in tables:
        if table['bloque_id'] in rejected:
            continue
        info=table['tabla']
        metadata=' '.join([info['titulo'],*(c['texto'] for c in info['encabezados']),*info['notas']])
        words=_tokens(metadata+'\n'+table['texto'])
        overlap=terms&words
        matching_reference=bool(references & {m.group(1).casefold() for m in TABLE_REFERENCE.finditer(info['titulo'])})
        proposed=table['bloque_id'] in explicit
        # Las cifras específicas del resultado pesan más que palabras generales del título.
        # Solo se puntúa la recuperación; ningún valor de la matriz se modifica.
        decimals={word for word in overlap if re.search(r'\d[.,]\d',word)}
        score=(len(overlap)+2*len(decimals)+0.35*len(terms&_tokens(metadata)))/max(1,len(terms))
        if proposed or matching_reference or (len(overlap)>=2 and score>=MIN_SCORE):
            ranked.append((2*proposed+matching_reference+score,table['pagina'],table['bloque_id'],table))
    ranked.sort(key=lambda r:(-r[0],r[1],r[2]))
    selected=[r[3] for r in ranked[:MAX_TABLES]]
    for block in selected:
        if 'seleccion' not in block['tabla']:
            block['tabla']['seleccion']='candidato explícito, referencia documental o búsqueda léxica local; pertinencia por evaluar'
    return selected


def cells_in_span(block, start, end):
    """Localiza valores completos y conserva tipos; los offsets apuntan a la matriz canónica."""
    info=block.get('tabla')
    if not info:
        return []
    cells=[]
    labels={c['columna']:c['texto'] for c in info['encabezados']}
    row_labels={int(m[1]):json.loads(m[3]) for m in CELL_LINE.finditer(block['texto']) if m[2]=='1'}
    for match in CELL_LINE.finditer(block['texto']):
        row,column=int(match[1]),int(match[2]); raw=match[3]
        value=json.loads(raw)
        left,right=match.start(3),match.end(3)
        if isinstance(value,str):
            left+=1;right-=1
        # Las coordenadas completas evitan atribuir a otra celda cifras repetidas.
        if start<=match.start() and end>=match.end():
            numeric=(type(value) in (int,float,bool) or isinstance(value,str)
                     and bool(re.fullmatch(r'[\s\d.,%±+−–/()<>≤≥*-]+',value)) and any(c.isdigit() for c in value))
            datum=(row in info['filas_cuerpo'] and (column>1 or info['numero_columnas']==1 or numeric)
                   and value is not None and not (isinstance(value,str) and not value.strip()))
            cells.append({'fila':row,'columna':column,'valor':value,'encabezado':labels.get(column),
                          'etiqueta_fila':row_labels.get(row) if column>1 else None,
                          'es_dato':datum,'inicio_caracter':left,'fin_caracter':right})
    return cells


def locate_quote(block, quote):
    """Valida cada celda citada, sin convertir una selección dispersa en una cita continua."""
    source={(int(m[1]),int(m[2])):m for m in CELL_LINE.finditer(block['texto'])}
    parts=[]; previous=-1
    for line in quote.split('\n'):
        if not line.strip():
            continue
        cell=QUOTED_CELL.fullmatch(line)
        if not cell:
            raise ValueError('La cita tabular debe contener líneas completas F<n>C<m> = valor_JSON.')
        coordinates=(int(cell[1]),int(cell[2]))
        original=source.get(coordinates)
        if original is None:
            raise ValueError(f'La celda F{cell[1]}C{cell[2]} no existe en la matriz enviada.')
        if cell[3]!=original[3]:
            raise ValueError(f'Celda F{cell[1]}C{cell[2]}: el valor citado no coincide exactamente con la matriz. No se corrigen cifras, tipos, palabras ni símbolos.')
        if original.start()<=previous:
            raise ValueError('Las celdas citadas deben ser únicas y conservar el orden de la matriz.')
        if parts and parts[-1]['fin_caracter']+1==original.start():
            parts[-1]['fin_caracter']=original.end()
        else:
            parts.append({'inicio_caracter':original.start(),'fin_caracter':original.end()})
        previous=original.start()
    if not parts:
        raise ValueError('La cita tabular no contiene celdas localizables.')
    for part in parts:
        part['fragmento_original']=block['texto'][part['inicio_caracter']:part['fin_caracter']]
    start,end=parts[0]['inicio_caracter'],parts[-1]['fin_caracter']
    method=('celdas_tabulares_no_contiguas' if len(parts)>1 else
            'literal' if block['texto'][start:end]==quote else 'coordenadas_tabulares')
    return start,end,method,parts


def citation_table_data(block, start, end, *, parts=None):
    if not block.get('tabla'):
        return None
    parts=parts if parts is not None else [{'inicio_caracter':start,'fin_caracter':end,
                                           'fragmento_original':block['texto'][start:end]}]
    cells=[cell for part in parts for cell in cells_in_span(block,part['inicio_caracter'],part['fin_caracter'])]
    if not cells:
        raise ValueError('La cita tabular debe incluir al menos un valor de celda completo, con su referencia F/C.')
    return {'bloque_id':block['bloque_id'],**{k:block['tabla'][k] for k in
            ('tabla_registro','registro_id','revision','huella_registro','huella_matriz','titulo','estado_revision','encabezados_estado')},
            'celdas':cells,'tramos':parts,'intervalo_incluye_celdas_no_citadas':len(parts)>1}


def summary(block, citation=None):
    """Identificación visible de la matriz y de las coordenadas de una cita."""
    info=block.get('tabla')
    if not info:
        return ''
    lines=[info['titulo'],f"{info['numero_filas']} filas × {info['numero_columnas']} columnas · "
           f"{info['tabla_registro']} ID {info['registro_id']} · revisión {info['revision'] or 'sin archivar'}",
           f"Encabezados: {info['encabezados_estado']} · revisión de extracción: {info['estado_revision']}"]
    if citation:
        lines.append('Coordenadas físicas de la matriz guardada (desde 1):')
        for cell in citation['celdas']:
            lines.append(f"F{cell['fila']}C{cell['columna']} = {json.dumps(cell['valor'],ensure_ascii=False)}"
                         +f" · {cell['encabezado'] or 'encabezado sin identificar'}")
    lines.extend(info['incidencias'])
    return '\n'.join(lines)
