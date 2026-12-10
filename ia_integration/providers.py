"""Perfiles de conexión y adaptadores REST del launcher."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from http.client import HTTPException
import json
import math
import os
import re
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request


PROVIDERS = {
    'gemini': ('Google Gemini', 'https://generativelanguage.googleapis.com/v1beta', 'GEMINI_API_KEY'),
    'openai': ('OpenAI', 'https://api.openai.com/v1', 'OPENAI_API_KEY'),
    'anthropic': ('Anthropic (Claude)', 'https://api.anthropic.com/v1', 'ANTHROPIC_API_KEY'),
    'mistral': ('Mistral AI', 'https://api.mistral.ai/v1', 'MISTRAL_API_KEY'),
    'compatible': ('Compatible con OpenAI', '', 'COMPATIBLE_API_KEY'),
}
ACTIVE = ContextVar('perfil_ia', default=None)


@dataclass(frozen=True)
class Profile:
    provider: str
    model: str
    base_url: str
    key_env: str
    temperature: float | None = None
    max_tokens: int = 16000
    timeout: int = 300
    retries: int = 0
    input_rate: str | None = None
    output_rate: str | None = None
    cache_rate: str | None = None
    json_mode: bool = True
    token_field: str = 'max_tokens'

    def __post_init__(self):
        if self.provider not in PROVIDERS or not isinstance(self.model, str) or not re.fullmatch(r'[\w.:-]+(?:/[\w.:-]+)*', self.model, re.ASCII):
            raise ValueError('Selecciona un proveedor y un identificador de modelo válidos.')
        if self.provider == 'gemini' and not re.fullmatch(r'gemini-[A-Za-z0-9._-]+', self.model):
            raise ValueError('Usa el identificador Gemini sin el prefijo models/.')
        if not isinstance(self.base_url,str):
            raise ValueError('Indica la URL base del proveedor.')
        url = urlsplit(self.base_url)
        port = url.port
        if (url.scheme != 'https' and not (url.scheme == 'http' and self.provider == 'compatible' and url.hostname in ('localhost','127.0.0.1','::1'))
                or not url.hostname or url.username is not None or url.password is not None or url.query or url.fragment
                or port == 0 or any(c.isspace() or ord(c) < 32 or c in '\\?#' for c in self.base_url)):
            raise ValueError('Usa una URL base HTTPS sin credenciales ni parámetros. HTTP se admite para servidores compatibles locales.')
        object.__setattr__(self, 'base_url', self.base_url.rstrip('/'))
        if not isinstance(self.key_env, str) or (not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',self.key_env)
                and not (self.provider == 'compatible' and self.key_env == '')):
            raise ValueError('Indica el nombre de una variable de entorno para la clave.')
        boundary = 1 if self.provider == 'anthropic' else 2
        if self.temperature is not None and (type(self.temperature) not in (int,float) or not 0 <= self.temperature <= boundary):
            raise ValueError(f'La temperatura debe estar entre 0 y {boundary}.')
        for value,low,high,name in ((self.max_tokens,1,65536,'tokens de salida'),(self.timeout,1,1800,'espera total'),(self.retries,0,5,'reintentos')):
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f'Configura {name} como entero entre {low} y {high}.')
        for rate in (self.input_rate,self.output_rate,self.cache_rate):
            if rate is not None:
                try:
                    if not isinstance(rate,str) or not re.fullmatch(r'[0-9]{1,8}(?:\.[0-9]{1,9})?',rate) or Decimal(rate)<0:
                        raise ValueError
                except (InvalidOperation,ValueError):
                    raise ValueError('Indica tarifas decimales no negativas en USD por millón de tokens.') from None
        if type(self.json_mode) is not bool or self.token_field not in ('max_tokens','max_completion_tokens'):
            raise ValueError('Configuración incompatible de JSON o límite de salida.')

    @property
    def signature(self):
        if (self.provider == 'gemini' and self.base_url == PROVIDERS['gemini'][1]
                and self.temperature is None and self.max_tokens == 16000):
            return None  # Compatibilidad con los análisis Gemini guardados antes del launcher.
        return {'proveedor':self.provider,'url':self.base_url,'temperatura':self.temperature,
                'salida':self.max_tokens,'modo_json':self.json_mode,'campo_tokens':self.token_field,'adaptador':1}

    @property
    def credential_service(self):
        return f'robotix-review:{self.provider}:{self.base_url}'


@contextmanager
def using(profile, key):
    token = ACTIVE.set((profile,key))
    try:
        yield
    finally:
        ACTIVE.reset(token)


def native_vault():
    if os.name=='nt':
        from .windows_credentials import WindowsVault
        try:
            return WindowsVault()
        except OSError:
            return None
    try:
        import keyring
        backend = keyring.get_keyring()
    except (ImportError,RuntimeError):
        return None
    if type(backend).__module__ in {'keyring.backends.macOS','keyring.backends.SecretService','keyring.backends.kwallet'}:
        return backend
    return None


def resolve_key(profile):
    from . import client
    if not profile.key_env:
        return ''
    if profile.key_env in os.environ:
        return os.environ[profile.key_env].strip()
    legacy_gemini = (profile.provider == 'gemini' and profile.base_url == PROVIDERS['gemini'][1]
                     and profile.key_env == 'GEMINI_API_KEY')
    vault = native_vault()
    if vault:
        try:
            key = vault.get_password(profile.credential_service,profile.key_env)
        except Exception:
            if legacy_gemini:
                return client._configured_value(profile.key_env)
            raise ValueError('No se pudo consultar el almacén de credenciales. Usa la variable de entorno configurada.') from None
        if key:
            return key
    if legacy_gemini:
        return client._configured_value(profile.key_env)
    return ''


def _request(profile, key, context, instructions, schema, limit):
    from . import client
    headers = {'Content-Type':'application/json','Accept':'application/json'}
    if profile.provider == 'gemini':
        headers['x-goog-api-key'] = key
        body = client._generation_body(context,instructions,schema,limit)
        if profile.temperature is not None:
            body['generationConfig']['temperature'] = profile.temperature
        return f'/models/{quote(profile.model,safe="-")}:generateContent', headers, body

    payload = json.dumps(context,ensure_ascii=False,allow_nan=False,separators=(',',':'))
    if len(payload)>client.MAX_INPUT_CHARACTERS:
        raise client.AIError('El contexto supera el límite local y no se envió.')
    system = instructions + '\nDevuelve exclusivamente JSON con este esquema: ' + json.dumps(schema,ensure_ascii=False,separators=(',',':'))
    body = {'model':profile.model,'messages':[{'role':'user','content':payload}]}
    if profile.temperature is not None:
        body['temperature'] = profile.temperature
    if profile.provider == 'anthropic':
        headers.update({'x-api-key':key,'anthropic-version':'2023-06-01'})
        body.update(system=system,max_tokens=limit)
        return '/messages',headers,body
    if key:
        headers['Authorization'] = f'Bearer {key}'
    body['messages'].insert(0,{'role':'system','content':system})
    field = 'max_completion_tokens' if profile.provider == 'openai' else profile.token_field if profile.provider == 'compatible' else 'max_tokens'
    body[field] = limit
    if profile.json_mode:
        body['response_format'] = {'type':'json_object'}
    return '/chat/completions',headers,body


def account(profile, raw):
    from . import client
    if not isinstance(raw,dict):
        raw = {}
    if profile.provider == 'gemini':
        usage = raw
    elif profile.provider == 'anthropic':
        reads = client._token_count(raw.get('cache_read_input_tokens',0))
        writes = client._token_count(raw.get('cache_creation_input_tokens',0))
        base = client._token_count(raw.get('input_tokens'))
        usage = {'promptTokenCount':base+reads+writes if None not in (base,reads,writes) else None,
                 'cachedContentTokenCount':reads,'candidatesTokenCount':raw.get('output_tokens')}
    else:
        details = raw.get('prompt_tokens_details')
        usage = {'promptTokenCount':raw.get('prompt_tokens'),'candidatesTokenCount':raw.get('completion_tokens'),
                 'totalTokenCount':raw.get('total_tokens'),
                 'cachedContentTokenCount':details.get('cached_tokens',0) if isinstance(details,dict) else 0}
    verified_gemini = profile.provider == 'gemini' and profile.base_url == PROVIDERS['gemini'][1]
    result = client.account_usage(usage,profile.model if verified_gemini else '')
    if profile.input_rate is None and profile.output_rate is None:
        return result

    tokens = result['tokens']
    cache, prompt, output = tokens['entrada_cache'],tokens['entrada'],tokens['salida_facturable']
    tools = tokens['entrada_herramientas']
    valid_cache = cache is not None and (cache == 0 or profile.cache_rate is not None)
    input_cost = output_cost = None
    if (profile.input_rate is not None and valid_cache and None not in (prompt,tools) and cache<=prompt
            and not (profile.provider == 'anthropic' and raw.get('cache_creation_input_tokens'))):
        input_cost = (Decimal(profile.input_rate)*(prompt-cache+tools) + Decimal(profile.cache_rate or 0)*cache)/1_000_000
    if profile.output_rate is not None and output is not None:
        output_cost = Decimal(profile.output_rate)*output/1_000_000
    total = input_cost+output_cost if None not in (input_cost,output_cost) else None
    result['costo_estimado'] = {'moneda':'USD','entrada':str(input_cost) if input_cost is not None else None,
        'salida':str(output_cost) if output_cost is not None else None,'total':str(total) if total is not None else None,
        'tarifa':{'plan':'Configurada por el usuario','entrada_por_millon':profile.input_rate,
                  'salida_por_millon':profile.output_rate,'cache_por_millon':profile.cache_rate}}
    result['observaciones'] = [] if total is not None else ['Faltan tokens o tarifas para estimar todo el consumo.']
    return result


def preview(profile, context, instructions, schema, limit):
    from . import client
    path, _, body = _request(profile,'',context,instructions,schema,limit)
    tokens = math.ceil(len(json.dumps(body,ensure_ascii=False,separators=(',',':')))/4)
    usage = {'promptTokenCount':tokens,'candidatesTokenCount':limit} if profile.provider == 'gemini' else (
        {'input_tokens':tokens,'output_tokens':limit} if profile.provider == 'anthropic' else
        {'prompt_tokens':tokens,'completion_tokens':limit})
    costs = account(profile,usage)['costo_estimado']
    return {'tokens_entrada':tokens,'metodo':'aproximación local por caracteres','limite_tokens_salida':limit,
            'costo_entrada':costs['entrada'],'costo_salida_al_limite':costs['salida'],
            'costo_escenario_al_limite':costs['total'],'tarifa':costs['tarifa'],
            'huella_solicitud':client._request_fingerprint(body,profile.base_url+path)}


def generate(profile, key, context, instructions, schema, limit):
    from . import client
    if profile.key_env and not key:
        raise client.AIError(f'Configura la credencial {profile.key_env}.')
    if not isinstance(key,str) or any(not 33 <= ord(c) <= 126 for c in key):
        raise client.AIError('La credencial contiene caracteres no válidos para una cabecera HTTP.')
    path, headers, body = _request(profile,key,context,instructions,schema,limit)
    request = Request(profile.base_url+path,data=json.dumps(body,ensure_ascii=False,allow_nan=False).encode('utf-8'),
                      headers=headers,method='POST')
    control = client._REQUEST_LOCAL.control
    retry_codes = {429,529} if profile.provider == 'anthropic' else {429}
    for attempt in range(profile.retries+1):
        try:
            remaining = control.deadline-monotonic()
            control.check()
            data = client.read_json_response(request,max(0.001,remaining),managed=True)
            break
        except HTTPError as error:
            code = error.code
            retry_after = error.headers.get('Retry-After','') if error.headers else ''
            error.close()
            delay = max(2**attempt,int(retry_after)) if retry_after.isascii() and retry_after.isdecimal() and len(retry_after)<10 else 2**attempt
            if code not in retry_codes or attempt>=profile.retries or monotonic()+delay>=control.deadline:
                raise client.AIError(f'{PROVIDERS[profile.provider][0]} devolvió HTTP {code}.',
                    {'intentos_http':attempt+1,'transporte':{'categoria':'http','http_status':code}}) from None
            control.stage('esperando_reintento')
            control.cancelled.wait(delay)
        except (URLError,OSError,HTTPException):
            raise client.AIError('Se interrumpió la conexión con el proveedor. El consumo remoto puede ser desconocido.',
                {'intentos_http':attempt+1,'transporte':{'categoria':'conexion'}}) from None
        except (ValueError,UnicodeError) as error:
            if isinstance(error,client.AIError):
                raise
            raise client.AIError('El proveedor devolvió una respuesta HTTP sin un objeto JSON válido.',
                {'intentos_http':attempt+1}) from None

    usage = data.get('usageMetadata' if profile.provider == 'gemini' else 'usage') or {}
    metadata = {'proveedor':profile.provider,'modelo_devuelto':data.get('modelVersion',data.get('model')),
        'response_id':data.get('responseId',data.get('id')),'uso':usage,'contabilidad':account(profile,usage),
        'perfil_ia':profile.signature,'intentos_http':attempt+1}
    # El trabajo existente decide si el JSON cumple el contrato de su fase.
    if profile.provider == 'gemini':
        return client.parse_gemini_output(data,metadata)
    if profile.provider == 'anthropic':
        parts = data.get('content')
        output = ''.join(p['text'] for p in parts if isinstance(p,dict) and p.get('type')=='text'
                         and isinstance(p.get('text'),str)) if isinstance(parts,list) else ''
        complete = data.get('stop_reason') == 'end_turn'
    else:
        choices = data.get('choices')
        choice = choices[0] if isinstance(choices,list) and len(choices)==1 and isinstance(choices[0],dict) else {}
        message = choice.get('message')
        output = message.get('content') if isinstance(message,dict) else None
        if profile.provider == 'mistral' and isinstance(output, list):
            # Los modelos con razonamiento devuelven el texto final en bloques type=text.
            output = ''.join(part['text'] for part in output if isinstance(part, dict)
                             and part.get('type') == 'text' and isinstance(part.get('text'), str))
        complete = choice.get('finish_reason')=='stop' and isinstance(message,dict) and not message.get('refusal')
    if not complete or not isinstance(output,str) or not output:
        raise client.AIError('El proveedor no devolvió una generación completa de texto JSON.',metadata)
    try:
        return json.loads(output,object_pairs_hook=client._unique_json_object,parse_constant=client._invalid_json_constant),metadata
    except ValueError:
        metadata['respuesta_texto_no_valida'] = output
        raise client.AIError('El proveedor no devolvió el JSON esperado.',metadata) from None
