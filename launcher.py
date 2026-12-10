"""Asistente reproducible para revisar papers y abrir el menú avanzado."""

import argparse
from dataclasses import asdict, dataclass
from getpass import getpass
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import NamedTemporaryFile

import initialize
from ia_integration import analysis, client, providers
from services import automatic_review, review_report
from storage.repository import open_database
from contextlib import closing
from ui.console_formatting import panel


DEFAULT_CONFIG = initialize.BASE_DIR/'launcher.json'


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
        if self.papers!='all' and (not isinstance(self.papers,list) or not self.papers or
                                  any(not isinstance(name,str) or not name for name in self.papers)):
            raise ValueError('Indica papers como lista de rutas del dataset o usa all.')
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


def _configure_provider(previous):
    choices = list(providers.PROVIDERS)
    for i,kind in enumerate(choices,1):
        print(f'{i}. {providers.PROVIDERS[kind][0]}')
    selected = _numbers(_ask('Proveedor',choices.index(previous.provider)+1 if previous else 1),len(choices))
    if len(selected)!=1:
        raise ValueError('Selecciona un solo proveedor.')
    kind = choices[selected[0]]
    _,url,key_env = providers.PROVIDERS[kind]
    current = previous if previous and previous.provider==kind else None
    model = _ask('Modelo',current.model if current else client.configured_model() if kind=='gemini' else '')
    url = _ask('URL base del API',current.base_url if current else url)
    key_env = _ask('Variable de entorno para la clave' + (' (- para servidores sin clave)' if kind=='compatible' else ''),
                   (current.key_env or '-') if current else key_env)
    if kind=='compatible' and key_env=='-':
        key_env=''
    temperature = _ask('Temperatura (auto para usar la del modelo)',current.temperature if current and current.temperature is not None else 'auto')
    max_tokens = int(_ask('Máximo de tokens de salida',current.max_tokens if current else client.MAX_OUTPUT_TOKENS))
    timeout = int(_ask('Tiempo total por solicitud en segundos',current.timeout if current else client.DEFAULT_TIMEOUT_SECONDS))
    retries = int(_ask('Reintentos por límite de uso',current.retries if current else 0))
    json_mode = True
    token_field = 'max_tokens'
    if kind=='compatible':
        json_mode = _yes('¿Usar response_format JSON? (s/n)',current.json_mode if current else True)
        token_field = _ask('Campo del límite de salida',current.token_field if current else token_field)
    print('Tarifas opcionales en USD por millón de tokens. Usa auto para la referencia disponible o N/D.')
    def rate(label,existing):
        value = _ask(label,existing or 'auto')
        return None if value.lower()=='auto' else value
    return providers.Profile(kind,model,url,key_env,None if temperature.lower()=='auto' else float(temperature),
        max_tokens,timeout,retries,rate('Entrada',current.input_rate if current else None),
        rate('Salida',current.output_rate if current else None),rate('Entrada en caché',current.cache_rate if current else None),
        json_mode,token_field)


def configure(previous):
    saved_dataset = previous.dataset if previous else initialize.load_dataset_root()
    value = _ask('Carpeta del dataset (e abre el explorador)',saved_dataset or initialize.BASE_DIR/'dataset')
    if value.lower()=='e':
        value = initialize.select_dataset_directory(saved_dataset)
    if not value:
        raise ValueError('Selecciona la carpeta del dataset.')
    dataset = Path(value).expanduser().resolve()
    catalog = automatic_review.discover_papers(dataset)
    if not catalog:
        raise ValueError('El dataset no contiene proyectos con paper.pdf.')
    names = list(catalog)
    for i,name in enumerate(names,1):
        print(f'{i}. {name}')
    default = 't'
    if previous and previous.dataset==str(dataset) and previous.papers!='all':
        default = ' '.join(str(names.index(name)+1) for name in previous.papers if name in catalog) or 't'
    choice = _ask('Papers (números separados por espacios o t para todos)',default)
    papers = 'all' if choice.lower()=='t' else [names[i] for i in _numbers(choice,len(names))]
    database = Path(_ask('Archivo de la base SQLite',previous.database if previous else initialize.DATABASE_PATH)).expanduser().resolve()
    output = Path(_ask('Carpeta de resultados',previous.output if previous else database.parent/'outputs')).expanduser().resolve()
    keys = list(analysis.SCOPE_OPTIONS)
    for i,scope in enumerate(keys,1):
        print(f'{i}. {analysis.SCOPE_OPTIONS[scope][0]}')
    default = ' '.join(str(keys.index(s)+1) for s in previous.scopes) if previous else '1'
    scopes = [keys[i] for i in _numbers(_ask('Alcance de extracción (uno o varios números)',default),len(keys))]
    manual = {}
    if 'manual' in scopes:
        print('Usa los IDs de la estructura guardada, disponibles en el menú avanzado.')
        for name in names if papers=='all' else papers:
            existing = ' '.join(str(i) for i in previous.manual.get(name,[])) if previous else ''
            ids = [int(v) for v in _ask(f'Bloques de {name}',existing).replace(',',' ').split()]
            if not ids or any(i<1 for i in ids):
                raise ValueError('Indica IDs positivos de bloques manuales para cada PDF.')
            manual[name] = list(dict.fromkeys(ids))
    complement = _yes('¿Activar revisión complementaria? (s/n)',previous.complementary if previous else False)
    ai = _configure_provider(previous.ai if previous else None)
    selected_names = names if papers=='all' else papers
    automatic_review.validate_paths(dataset,database,output,{catalog[name] for name in selected_names})
    return Preferences(str(dataset),str(database),str(output),papers,scopes,manual,complement,ai)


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


def _run(prefs,key):
    result = automatic_review.run_review(prefs.dataset,prefs.database,prefs.output,prefs.papers,prefs.scopes,
        prefs.manual,prefs.complementary,prefs.ai,key)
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
    print(panel('RESUMEN DE EJECUCIÓN','\n'.join(lines)))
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
            raise ValueError('Ejecuta el asistente interactivo y guarda las preferencias primero.')
        key = providers.resolve_key(prefs.ai)
        if args.check:
            _connection(prefs,key)
            return 0
        return _run(prefs,key)

    # El asistente permite corregir rutas guardadas antes de volver a ejecutar.
    initialize_workspace()
    session_keys = {}
    while True:
        try:
            if prefs:
                print(panel('LAUNCHER DE REVISIÓN',f'Dataset: {prefs.dataset}\nBase: {prefs.database}\nResultados: {prefs.output}\n'
                    f'Proveedor: {providers.PROVIDERS[prefs.ai.provider][0]} · {prefs.ai.model}\n'
                    f"Papers: {'todos' if prefs.papers=='all' else len(prefs.papers)} · Complementaria: {'sí' if prefs.complementary else 'no'}"))
            print('[c] Configurar · [s] Guardar preferencias · [k] Credencial · [v] Validar conexión')
            print('[r] Ejecutar o reanudar · [a] Menú avanzado · [0] Salir')
            command = _ask('Acción','c' if prefs is None else 'r').lower()
            if command=='0':
                return 0
            if command=='c':
                prefs = configure(prefs)
                if _yes('¿Guardar preferencias? (s/n)',True):
                    save_preferences(path,prefs)
                    print(f'Preferencias guardadas en {path}.')
                continue
            if command=='a' and prefs is None:
                initialize.main()
                continue
            if prefs is None:
                raise ValueError('Configura el launcher con c.')
            if command=='s':
                save_preferences(path,prefs)
                print(f'Preferencias guardadas en {path}.')
                continue
            key_id = (prefs.ai.credential_service,prefs.ai.key_env)
            if command=='k':
                session_keys[key_id] = configure_key(prefs.ai)
                continue
            if command not in ('v','r','a'):
                raise ValueError('Selecciona una opción del menú.')
            key = session_keys[key_id] if key_id in session_keys else providers.resolve_key(prefs.ai)
            if command=='v':
                if _yes('¿Enviar una prueba breve al proveedor? Puede consumir tokens (s/n)'):
                    _connection(prefs,key)
            elif command=='r':
                if _yes('¿Ejecutar la selección y autorizar el envío de contenido al proveedor configurado? (s/n)'):
                    _run(prefs,key)
            else:
                initialize_workspace(prefs)
                token = review_report.OUTPUT_DIRECTORY.set(Path(prefs.output))
                try:
                    with providers.using(prefs.ai,key):
                        initialize.main(database_path=prefs.database,dataset_directory=prefs.dataset)
                finally:
                    review_report.OUTPUT_DIRECTORY.reset(token)
        except (ValueError,OSError,sqlite3.Error) as error:
            print(f'No se pudo completar la acción. {error}')


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError,OSError,sqlite3.Error) as error:
        print(f'El launcher se detuvo. {error}',file=sys.stderr)
        sys.exit(1)
    except (EOFError,KeyboardInterrupt):
        print('\nLauncher cerrado.')
        sys.exit(130)
