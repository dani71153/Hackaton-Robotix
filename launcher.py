"""Asistente reproducible para revisar papers y abrir el menú avanzado."""

import argparse
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from getpass import getpass
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import NamedTemporaryFile
import webbrowser

import initialize
from ia_integration import analysis, client, providers
from services import automatic_review, review_report
from storage.repository import open_database
from ui.console_formatting import clear_screen, is_interactive, panel, pause_screen, print_wrapped
from ui.database_viewer import _print_paginated
from ui.table_viewer import review_paper_tables


DEFAULT_CONFIG = initialize.BASE_DIR/'launcher.json'

MODEL_PRESETS = {
    'gemini': (
        (client.DEFAULT_MODEL, 'Recomendado'),
        ('gemini-3.5-flash-lite', 'Económico'),
        ('gemini-4-hydrogen', 'De la serie Gemini 4'),
    ),
    'openai': (
        ('gpt-6.2-sol', 'Recomendado'),
        ('gpt-6-luna', 'Económico'),
        ('gpt-6.2-astra', 'Análisis más exigente'),
    ),
    'anthropic': (
        ('claude-sonnet-5-5', 'Recomendado'),
        ('claude-haiku-5-5', 'Económico'),
        ('claude-opus-5-5', 'Análisis más exigente'),
    ),
    'mistral': (
        ('mistral-small-4-0-26-03', 'Recomendado'),
        ('mistral-large-4-0', 'Análisis más exigente'),
    ),
}


@dataclass
class Preferences:
    dataset: str
    database: str
    output: str
    papers: str | list[str]
    scopes: list[str]
    manual: dict[str,list[int]]
    complementary: bool
    ai: providers.Profile

    def __post_init__(self):
        if not all(isinstance(value,str) and value.strip() for value in (self.dataset,self.database,self.output)):
            raise ValueError('Indica las rutas de dataset, base y resultados.')
        if self.papers!='all' and (not isinstance(self.papers,list) or
                                  any(not isinstance(name,str) or not name for name in self.papers)):
            raise ValueError('Indica una lista de papers o usa all para seleccionar todos.')
        if not isinstance(self.scopes,list) or not self.scopes or any(k not in analysis.SCOPE_OPTIONS for k in self.scopes):
            raise ValueError('Elige al menos un alcance válido.')
        if (not isinstance(self.manual,dict) or any(not isinstance(ids,list) or
                any(type(i) is not int or i<1 for i in ids) for ids in self.manual.values())):
            raise ValueError('Los bloques manuales deben ser listas de IDs enteros positivos por paper.')
        if type(self.complementary) is not bool:
            raise ValueError('La revisión complementaria se configura con true o false.')


def load_preferences(path):
    data = json.loads(path.read_text(encoding='utf-8'))
    try:
        for key in ('dataset','database','output'):
            data[key] = str((path.parent / Path(data[key]).expanduser()).resolve())
        return Preferences(**{**data,'ai':providers.Profile(**data['ai'])})
    except (KeyError,TypeError) as error:
        raise ValueError('El archivo de preferencias del launcher no tiene los campos esperados.') from error


def save_preferences(path,prefs):
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,delete=False) as handle:
            temporary = Path(handle.name)
            data = asdict(prefs)
            for key in ('dataset','database','output'):
                target = (path.parent / Path(data[key]).expanduser()).resolve()
                data[key] = target.relative_to(path.parent).as_posix() if target.is_relative_to(path.parent) else str(target)
            json.dump(data,handle,ensure_ascii=False,allow_nan=False,indent=2)
            handle.write('\n')
        temporary.replace(path)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def _ask(label,default=''):
    suffix = f' [{default}]' if default != '' else ''
    return input(f'{label}{suffix}: ').strip() or str(default)


def _yes(label,default=False):
    return _ask(label,'s' if default else 'n').lower() in ('s','si','sí')


def _numbers(raw,size):
    try:
        numbers = list(dict.fromkeys(int(x.strip()) for x in raw.replace(',',' ').split()))
    except ValueError:
        numbers = []
    if not numbers or any(n<1 or n>size for n in numbers):
        raise ValueError('Usa uno o varios números de la lista, separados por espacios o comas.')
    return [n-1 for n in numbers]


def _choose_model(kind, current_model):
    presets = MODEL_PRESETS.get(kind)
    if presets:
        options = {str(number): preset for number, preset in enumerate(presets, 1)}
        print(f'\nModelos sugeridos para {providers.PROVIDERS[kind][0]}')
        for number, (model, description) in options.items():
            print(f'{number}. {model} · {description}')
        print('m. Escribir otro identificador\n0. Volver sin cambios')
        default_model = current_model or presets[0][0]
        while True:
            choice = input(f'Modelo [Enter: {default_model}]: ').strip().lower()
            if not choice:
                return default_model
            if choice == '0':
                return None
            if choice in options:
                return options[choice][0]
            if choice == 'm':
                break
            print('Elige un modelo de la lista, pulsa Enter o escribe m para usar otro.')

    print('Indica el identificador del modelo de tu API. Usa 0 para volver sin cambios.')
    model = _ask('Identificador del modelo', current_model)
    return None if model == '0' else model


def _choose_provider(previous):
    choices = list(providers.PROVIDERS)
    for i,kind in enumerate(choices,1):
        print(f'{i}. {providers.PROVIDERS[kind][0]}')
    print('0. Volver')
    choice = _ask('Proveedor',choices.index(previous.provider)+1)
    if choice=='0':
        return previous
    selected = _numbers(choice,len(choices))
    if len(selected)!=1:
        raise ValueError('Selecciona un solo proveedor.')
    kind = choices[selected[0]]
    _,url,key_env = providers.PROVIDERS[kind]
    same_provider = kind==previous.provider
    current_model = previous.model if same_provider else ''
    if kind == 'gemini' and not current_model:
        current_model = client.configured_model()
    model = _choose_model(kind, current_model)
    if model is None:
        return previous
    if kind=='compatible':
        url = _ask('URL base de la API',previous.base_url if same_provider else url)
        key_env = _ask('Variable de la clave (- si el servidor no pide clave)',(previous.key_env or '-') if same_provider else key_env)
        key_env = '' if key_env=='-' else key_env
    if same_provider:
        if kind=='compatible':
            return replace(previous,model=model,base_url=url,key_env=key_env)
        return replace(previous,model=model)
    return providers.Profile(kind,model,url,key_env)


def _edit_provider_options(profile):
    url = _ask('URL base de la API',profile.base_url)
    key_env = _ask('Variable de la clave'+(' (- si el servidor no pide clave)' if profile.provider=='compatible' else ''),
                   profile.key_env or '-')
    temperature = _ask('Temperatura (auto usa la del modelo)',profile.temperature if profile.temperature is not None else 'auto')
    max_tokens = int(_ask('Máximo de tokens de salida',profile.max_tokens))
    timeout = int(_ask('Tiempo total por solicitud en segundos',profile.timeout))
    retries = int(_ask('Reintentos por límite de uso',profile.retries))
    json_mode,token_field = profile.json_mode,profile.token_field
    if profile.provider=='compatible':
        json_mode = _yes('¿Usar response_format JSON? (s/n)',json_mode)
        token_field = _ask('Campo del límite de salida',token_field)
    print('Tarifas opcionales en USD por millón de tokens. Usa auto para la referencia disponible o N/D.')
    def rate(label,existing):
        value = _ask(label,existing or 'auto')
        return None if value.lower()=='auto' else value
    return replace(profile,base_url=url,key_env='' if key_env=='-' and profile.provider=='compatible' else key_env,
        temperature=None if temperature.lower()=='auto' else float(temperature),max_tokens=max_tokens,timeout=timeout,
        retries=retries,input_rate=rate('Entrada',profile.input_rate),output_rate=rate('Salida',profile.output_rate),
        cache_rate=rate('Entrada en caché',profile.cache_rate),json_mode=json_mode,token_field=token_field)


def _choose_dataset(prefs,choice=None):
    if choice is None:
        print_wrapped(f'Carpeta actual: {prefs.dataset}')
        print('Enter: abrir el explorador · 0: volver · también puedes escribir una ruta')
        choice = input('Dataset: ').strip()
    if choice=='0':
        return prefs
    chosen = initialize.select_dataset_directory(prefs.dataset,save=False) if choice.lower() in ('','e') else choice
    dataset = Path(chosen or prefs.dataset).expanduser().resolve()
    if not dataset.is_dir():
        raise ValueError('Selecciona una carpeta de dataset que exista.')
    if dataset == Path(prefs.dataset):
        return prefs
    scopes = [scope for scope in prefs.scopes if scope!='manual'] or ['primera_pagina']
    return replace(prefs,dataset=str(dataset),papers=[],scopes=scopes,manual={})


def _choose_papers(prefs,catalog):
    if not catalog:
        raise ValueError('Elige en la opción 1 una carpeta que contenga proyectos con paper.pdf.')
    names = list(catalog)
    for i,name in enumerate(names,1):
        checked = prefs.papers=='all' or name in prefs.papers
        print_wrapped(f'{i}. {"[x]" if checked else "[ ]"} {name}')
    print('Escribe un número o varios separados por espacios. t: todos · 0/Enter: volver')
    choice = input('Papers: ').strip().lower()
    if choice in ('','0'):
        return prefs
    papers = 'all' if choice.lower()=='t' else [names[i] for i in _numbers(choice,len(names))]
    return replace(prefs,papers=papers)


def _choose_scope(prefs,catalog):
    keys = list(analysis.SCOPE_OPTIONS)
    for i,scope in enumerate(keys,1):
        print(f'{i}. {"[x]" if scope in prefs.scopes else "[ ]"} {analysis.SCOPE_OPTIONS[scope][0]}')
    print('Elige una o varias partes. Escribe un número o varios separados por espacios, como 2 3.')
    print('Enter o 0 conserva la selección marcada.')
    choice = input('Alcance: ').strip()
    if choice in ('','0'):
        return prefs
    scopes = [keys[i] for i in _numbers(choice,len(keys))]
    manual = {}
    if 'manual' in scopes:
        names = list(catalog) if prefs.papers=='all' else prefs.papers
        if not names or any(name not in catalog for name in names):
            raise ValueError('Selecciona los papers en la opción 2 antes de elegir bloques manuales.')
        print('Usa los IDs de la estructura guardada. Puedes consultarlos en el menú manual (opción 7).')
        for name in names:
            existing = ' '.join(str(i) for i in prefs.manual.get(name,[]))
            ids = [int(v) for v in _ask(f'Bloques de {name}',existing).replace(',',' ').split()]
            if not ids or any(i<1 for i in ids):
                raise ValueError('Indica IDs positivos de bloques manuales para cada PDF.')
            manual[name] = list(dict.fromkeys(ids))
    return replace(prefs,scopes=scopes,manual=manual)


def configure_key(profile):
    if not profile.key_env:
        raise ValueError('El perfil está configurado para un servidor sin clave.')
    key = getpass(f'Clave para {profile.key_env} (entrada oculta): ').strip()
    if not key or any(not 33 <= ord(c) <= 126 for c in key):
        raise ValueError('La clave está vacía o contiene caracteres no válidos.')
    if _yes('¿Guardar en el almacén de credenciales del sistema? (s/n)'):
        vault = providers.native_vault()
        if not vault:
            print('El almacén nativo no está disponible. La clave queda disponible en esta sesión.')
        else:
            try:
                vault.set_password(profile.credential_service,profile.key_env,key)
            except Exception:
                print('No se pudo guardar en el almacén del sistema. La clave se usará en esta sesión.')
            else:
                print('Credencial guardada en el almacén del sistema.')
    return key


def _connection(prefs,key):
    metadata = automatic_review.validate_connection(prefs.ai,key)
    print(panel('CONEXIÓN VALIDADA',f'{providers.PROVIDERS[prefs.ai.provider][0]} · {prefs.ai.model}\n'
        +analysis._account_text(metadata['contabilidad'])))


def _authorize_ai(name,stage,context):
    body = [name,'La preparación local terminó. El proveedor recibirá el contenido necesario para el análisis.']
    if stage=='extraccion':
        body.append(analysis._scope_preview_text(context,client.configured_model()))
        body.append('Estas cifras corresponden a la extracción. Las etapas posteriores pueden requerir más solicitudes.')
    print(panel('CONTINUAR CON IA', '\n'.join(body)))
    return _yes('¿Enviar el contenido y continuar con la revisión?')


def _inspect_claims(database,analysis_id,name):
    with closing(open_database(database,readonly=True)) as connection:
        count = connection.execute('SELECT COUNT(*) FROM Afirmaciones WHERE analisis_id=?',(analysis_id,)).fetchone()[0]
    if not count:
        return True
    print(panel('PASO 4 DE 6 · VERIFICAR AFIRMACIONES',
                f'{name}\nAnálisis {analysis_id} · {count} afirmaciones guardadas.'))
    while True:
        choice = input('1: ver afirmaciones y citas de origen · Enter: seguir · 0: pausar: ').strip()
        if choice=='':
            return True
        if choice=='0':
            return False
        if choice=='1':
            _print_paginated(analysis._analysis_text(database,analysis_id),heading='Afirmaciones extraídas')
        else:
            print('Selecciona 1, Enter o 0.')


def _run(prefs,key,*,guided=False):
    guidance = ({'review_tables':review_paper_tables,'authorize_ai':_authorize_ai,'inspect_claims':_inspect_claims}
                if guided else {})
    result = automatic_review.run_review(prefs.dataset,prefs.database,prefs.output,prefs.papers,prefs.scopes,
        prefs.manual,prefs.complementary,prefs.ai,key,**guidance)
    usage = result['consumo_revision']
    completed = sum(p['estado']=='completado' for p in result['papers'])
    lines = [f"Estado: {result['estado']} · {completed}/{len(result['papers'])} papers completados.",
             f"Revisión: {usage['solicitudes']} solicitudes nuevas · {usage['tokens_conocidos']:,} tokens conocidos.",
             f"Desglose conocido: {usage['tokens_entrada_conocidos']:,} de entrada y {usage['tokens_salida_conocidos']:,} de salida.",
             f"Costo estimado conocido USD {usage['costo_estimado_conocido_usd']} · {usage['solicitudes_sin_costo']} solicitudes con costo N/D.",
             f"Solicitudes de revisión con tokens N/D: {usage['solicitudes_sin_tokens']}."]
    if result.get('prueba_conexion'):
        probe = result['prueba_conexion']
        cost = 'N/D' if probe['solicitudes_sin_costo'] else f"USD {probe['costo_estimado_conocido_usd']}"
        lines.append(f"Prueba de conexión: {probe.get('tokens_conocidos','N/D')} tokens · costo {cost}.")
    if result.get('expedientes'):
        lines.append(f"Índice HTML: {result['expedientes']['indice']}")
    lines.extend([f"Incidencias: {len(result['errores'])}",f"Resumen JSON: {result['resumen']}",f"Registro: {result['registro']}"])
    if result['estado']=='pausado':
        lines.append('Usa 4 para retomar. El avance guardado se reutilizará.')
    print(panel('RESUMEN DE EJECUCIÓN','\n'.join(lines)))
    if guided and is_interactive():
        if result.get('expedientes'):
            if input('a: abrir el informe HTML · Enter: volver al menú: ').strip().lower()=='a':
                webbrowser.open(Path(result['expedientes']['indice']).resolve().as_uri())
        else:
            pause_screen()
    return {'completado':0,'interrumpido':130}.get(result['estado'],1)


def initialize_workspace(prefs=None):
    root = initialize.BASE_DIR
    dataset = Path(prefs.dataset) if prefs else root/'dataset'
    database = Path(prefs.database) if prefs else initialize.DATABASE_PATH
    output = Path(prefs.output) if prefs else root/'outputs'
    if prefs and not dataset.is_dir():
        raise ValueError(f'El dataset configurado no está disponible: {dataset}')
    for directory in (dataset,output,database.parent,*(database.parent / name for name in ('reports','exports','runtime','backups'))):
        directory.mkdir(parents=True,exist_ok=True)
    if database.exists():
        with closing(open_database(database,readonly=True)):
            pass
    initialize.ensure_database(database)
    return database


def _default_preferences():
    dataset = initialize.load_dataset_root() or initialize.BASE_DIR/'dataset'
    _,url,key_env = providers.PROVIDERS['gemini']
    try:
        profile = providers.Profile('gemini',client.configured_model(),url,key_env,timeout=client.configured_timeout())
    except ValueError:
        profile = providers.Profile('gemini',client.DEFAULT_MODEL,url,key_env)
    return Preferences(str(dataset),str(initialize.DATABASE_PATH),str(initialize.BASE_DIR/'outputs'),
                       [],['primera_pagina'],{},False,profile)


def _selection_issue(prefs,catalog):
    if not catalog:
        return 'Opción 1: elige una carpeta que contenga proyectos con paper.pdf.'
    if not prefs.papers:
        return 'Opción 2: elige los papers que quieres revisar.'
    names = list(catalog) if prefs.papers=='all' else prefs.papers
    if any(name not in catalog for name in names):
        return 'Opción 2: actualiza la selección. Algunos papers ya no están en el dataset.'
    if 'manual' in prefs.scopes and any(not prefs.manual.get(name) for name in names):
        return 'Opción 3: elige los bloques manuales de cada paper seleccionado.'
    return ''


def _credential_id(profile):
    return profile.credential_service,profile.key_env


def _key_for(profile,session_keys):
    key_id = _credential_id(profile)
    return session_keys[key_id] if key_id in session_keys else providers.resolve_key(profile)


def _initial_setup(prefs,session_keys):
    print(panel('CONFIGURACIÓN INICIAL · 1/4 · DATASET',
        f'Carpeta actual: {prefs.dataset}\nUbica los proyectos que contienen paper.pdf.'))
    choice = input('Enter: usar carpeta actual · e: explorar · 0: cancelar · o escribe una ruta: ').strip()
    if choice=='0':
        return prefs
    draft = _choose_dataset(prefs,choice) if choice else prefs
    catalog = automatic_review.discover_papers(Path(draft.dataset))
    print(panel('CONFIGURACIÓN INICIAL · 2/4 · PAPERS','Elige qué papers quieres revisar.'))
    draft = _choose_papers(draft,catalog)
    if not draft.papers:
        return prefs
    print(panel('CONFIGURACIÓN INICIAL · 3/4 · ALCANCE',
        'Para la primera revisión, puedes empezar con la primera página.'))
    draft = _choose_scope(draft,catalog)
    draft = replace(draft,complementary=_yes('¿Revisar también los bloques de texto restantes?',draft.complementary))
    while True:
        print(panel('CONFIGURACIÓN INICIAL · 4/4 · IA Y RESULTADOS',
            f'{providers.PROVIDERS[draft.ai.provider][0]} · {draft.ai.model}\n'
            f'Base: {draft.database}\nResultados: {draft.output}'))
        choice = input('Enter: guardar · p: elegir proveedor y modelo · k: ingresar clave · 0: cancelar: ').strip().lower()
        if choice=='0':
            return prefs
        if choice=='':
            return draft
        if choice=='p':
            draft = replace(draft,ai=_choose_provider(draft.ai))
        elif choice=='k':
            session_keys[_credential_id(draft.ai)] = configure_key(draft.ai)
        else:
            print('Usa Enter, p, k o 0.')


def _settings(prefs,session_keys):
    profile = prefs.ai
    print(panel('AJUSTES DE LA REVISIÓN',
        f'IA: {providers.PROVIDERS[profile.provider][0]} · {profile.model}\n'
        f'Base de datos: {prefs.database}\nResultados: {prefs.output}'))
    print('1. Elegir proveedor y modelo\n2. Ingresar o cambiar clave de IA\n3. Probar conexión\n'
          '4. Cambiar rutas de base y resultados\n5. Ajustar conexión, límites y tarifas\n0. Volver')
    choice = input('Ajustes: ').strip()
    if choice=='1':
        return replace(prefs,ai=_choose_provider(profile))
    if choice=='2':
        session_keys[_credential_id(profile)] = configure_key(profile)
        print('Clave disponible para esta sesión.')
    elif choice=='3':
        if _yes('¿Enviar una prueba breve? Puede consumir tokens'):
            _connection(prefs,_key_for(profile,session_keys))
    elif choice=='4':
        database = Path(_ask('Archivo SQLite',prefs.database)).expanduser().resolve()
        output = Path(_ask('Carpeta de resultados',prefs.output)).expanduser().resolve()
        catalog = automatic_review.discover_papers(Path(prefs.dataset))
        automatic_review.validate_paths(Path(prefs.dataset),database,output,set(catalog.values()))
        return replace(prefs,database=str(database),output=str(output))
    elif choice=='5':
        return replace(prefs,ai=_edit_provider_options(profile))
    elif choice not in ('','0'):
        raise ValueError('Selecciona un número del menú de ajustes.')
    if choice in ('2','3'):
        pause_screen()
    return prefs


def _show_menu(prefs,catalog,message):
    clear_screen()
    issue = _selection_issue(prefs,catalog)
    if prefs.papers=='all':
        selection = f'Todos ({len(catalog)})'
    elif len(prefs.papers)==1:
        selection = prefs.papers[0]
    else:
        selection = f'{len(prefs.papers)} seleccionados' if prefs.papers else 'Sin seleccionar'
    scope = ', '.join(analysis.SCOPE_OPTIONS[key][0] for key in prefs.scopes)
    next_step = issue or 'Selección lista. La opción 4 guía la revisión desde las tablas hasta el informe.'
    if issue and not prefs.papers:
        next_step += '\n¿Primera vez? La opción 8 te guía por la configuración inicial.'
    print(panel('REVISIÓN DE PAPERS',
        f'Dataset: {prefs.dataset}\nPapers: {selection}\nAlcance: {scope}\n'
        f'Complementaria: {"Activada" if prefs.complementary else "Desactivada"}\n'
        f'IA: {providers.PROVIDERS[prefs.ai.provider][0]} · {prefs.ai.model}\n'
        f'{next_step}'))
    if message:
        print_wrapped(message)
    print('1. Elegir carpeta del dataset\n2. Elegir papers\n3. Elegir qué partes leer\n'
          '4. Iniciar o retomar la revisión guiada\n'
          f'5. {"Desactivar" if prefs.complementary else "Activar"} revisión complementaria\n'
          '6. Ajustes de IA y rutas\n7. Abrir menú manual (initialize.py)\n'
          '8. Configuración inicial paso a paso\n0. Salir')


def _confirm_run(prefs,catalog,session_keys):
    issue = _selection_issue(prefs,catalog)
    if issue:
        raise ValueError(issue)
    names = list(catalog) if prefs.papers=='all' else prefs.papers
    automatic_review.validate_paths(Path(prefs.dataset),Path(prefs.database),Path(prefs.output),
                                    {catalog[name] for name in names})
    provider = providers.PROVIDERS[prefs.ai.provider][0]
    scope = ', '.join(analysis.SCOPE_OPTIONS[key][0] for key in prefs.scopes)
    listing = '\n'.join(f'• {name}' for name in names[:5])
    if len(names)>5:
        listing += f'\n• {len(names)-5} más'
    print(panel('REVISAR ANTES DE EJECUTAR',
        f'{len(names)} paper(s)\n{listing}\nAlcance: {scope}\n'
        f'Complementaria: {"Activada" if prefs.complementary else "Desactivada"}\n'
        f'Resultados: {prefs.output}\nPrimero se preparan los papers y se abren las tablas pendientes. '
        f'El contenido se enviará a {provider} cuando lo confirmes después de revisar las tablas.'))
    if not _yes('¿Preparar los papers y revisar sus tablas?'):
        return
    key = _key_for(prefs.ai,session_keys)
    if prefs.ai.key_env and not key:
        print_wrapped(f'Falta la clave de {provider}. Puedes ingresarla ahora o continuar con los resultados guardados.')
        if _yes('¿Ingresar una clave ahora?'):
            key = session_keys[_credential_id(prefs.ai)] = configure_key(prefs.ai)
    _run(prefs,key,guided=True)


def _open_manual_menu(prefs,session_keys):
    dataset = prefs.dataset if Path(prefs.dataset).is_dir() else None
    if dataset:
        initialize_workspace(prefs)
    try:
        key = _key_for(prefs.ai,session_keys)
    except ValueError:
        key = ''
    token = review_report.OUTPUT_DIRECTORY.set(Path(prefs.output))
    try:
        with providers.using(prefs.ai,key):
            initialize.main(database_path=prefs.database,dataset_directory=dataset)
    finally:
        review_report.OUTPUT_DIRECTORY.reset(token)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',type=Path,default=DEFAULT_CONFIG,help='Archivo de preferencias del launcher.')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--run',action='store_true',help='Ejecuta o reanuda la selección guardada sin preguntas.')
    action.add_argument('--check',action='store_true',help='Valida la conexión con una generación breve de prueba.')
    action.add_argument('--init',action='store_true',help='Inicializa las carpetas y SQLite sin llamar a IA.')
    args = parser.parse_args(argv)
    path = args.config.expanduser().resolve()
    prefs = load_preferences(path) if path.is_file() else None
    if args.init:
        print(f'Workspace ready. SQLite: {initialize_workspace(prefs)}')
        return 0
    if args.run or args.check:
        if prefs is None:
            raise ValueError('Abre el launcher y selecciona los papers en la opción 2.')
        if args.run:
            issue = _selection_issue(prefs,automatic_review.discover_papers(Path(prefs.dataset)))
            if issue:
                raise ValueError(issue)
        key = providers.resolve_key(prefs.ai)
        if args.check:
            _connection(prefs,key)
            return 0
        return _run(prefs,key)

    prefs = prefs or _default_preferences()
    session_keys = {}
    message = ''
    try:
        initialize_workspace(prefs if path.is_file() else None)
    except (ValueError,OSError,sqlite3.Error) as error:
        message = f'{error} Puedes ajustar las rutas desde el menú.'
    while True:
        catalog = automatic_review.discover_papers(Path(prefs.dataset))
        _show_menu(prefs,catalog,message)
        message = ''
        try:
            command = input('Selecciona una opción: ').strip().lower()
            if command=='0':
                return 0
            if command=='':
                continue
            clear_screen()
            next_prefs = prefs
            if command=='1':
                next_prefs = _choose_dataset(prefs)
            elif command=='2':
                next_prefs = _choose_papers(prefs,catalog)
            elif command=='3':
                next_prefs = _choose_scope(prefs,catalog)
            elif command in ('4','r'):
                _confirm_run(prefs,catalog,session_keys)
            elif command=='5':
                next_prefs = replace(prefs,complementary=not prefs.complementary)
            elif command in ('6','c'):
                next_prefs = _settings(prefs,session_keys)
            elif command in ('7','a'):
                _open_manual_menu(prefs,session_keys)
            elif command=='8':
                next_prefs = _initial_setup(prefs,session_keys)
            else:
                raise ValueError('Selecciona una opción del 0 al 8.')
            if next_prefs != prefs:
                save_preferences(path,next_prefs)
                prefs = next_prefs
                message = ('Configuración guardada. Usa 4 para iniciar la revisión guiada.' if command=='8'
                           else 'Preferencias guardadas.')
        except (ValueError,OSError,sqlite3.Error) as error:
            message = str(error)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError,OSError,sqlite3.Error) as error:
        print(f'El launcher se detuvo. {error}',file=sys.stderr)
        sys.exit(1)
    except (EOFError,KeyboardInterrupt):
        print('\nLauncher cerrado.')
        sys.exit(130)
