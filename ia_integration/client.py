"""Una solicitud JSON a Gemini mediante HTTPS y la biblioteca estándar."""

import hashlib
import json
import math
import os
import re
import shlex
import socket
import ssl
import threading
from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from http.client import HTTPConnection, HTTPSConnection
from pathlib import Path
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.request import HTTPHandler, HTTPRedirectHandler, ProxyHandler, Request, HTTPSHandler, build_opener, urlopen as _stdlib_urlopen
from . import providers


PROVIDER = 'gemini'
DEFAULT_MODEL = 'gemini-3.8-flash'
MAX_INPUT_CHARACTERS = 250_000
MAX_OUTPUT_TOKENS = 16_000
DEFAULT_TIMEOUT_SECONDS = 300
REQUEST_VERSION = '1.0'
PRICING_SOURCE = 'https://ai.google.dev/gemini-api/docs/pricing#gemini-3.8-flash'
PRICING_CHECKED_ON = '2026-12-09'
ENV_PATH = Path(__file__).resolve().parents[1] / '.env'


class AIError(ValueError):
    """Mensaje controlado que puede mostrarse y guardarse sin credenciales."""

    def __init__(self, message, metadata=None):
        super().__init__(message)
        self.metadata = metadata or {}


_REQUEST_LOCAL = threading.local()


def provider_id():
    active = providers.ACTIVE.get()
    return active[0].provider if active else PROVIDER


def provider_label():
    return providers.PROVIDERS[provider_id()][0] if providers.ACTIVE.get() else 'Gemini'


def profile_signature():
    active = providers.ACTIVE.get()
    return active[0].signature if active else None


def output_limit(requested=None):
    active = providers.ACTIVE.get()
    maximum = active[0].max_tokens if active else MAX_OUTPUT_TOKENS
    if requested is None:
        return maximum
    if type(requested) is not int or requested < 1 or (not active and requested > maximum):
        raise AIError('El límite de salida solicitado no es válido.')
    return min(maximum,requested)


class RequestControl:
    """Control local de una única petición; nunca escribe SQLite ni reenvía solicitudes."""

    def __init__(self, timeout):
        self.timeout = timeout
        self.started = monotonic()
        self.deadline = self.started + timeout
        self.cancelled = threading.Event()
        self._lock = threading.Lock()
        self._sockets = []
        self._stage = 'iniciando_solicitud'
        self._headers_at = None
        self._read_finished_at = None
        self._bytes = 0
        self._status = None

    def stage(self, value):
        with self._lock:
            self._stage = value

    def headers(self, status=None):
        with self._lock:
            self._headers_at = monotonic()
            self._stage = 'leyendo_respuesta'
            self._status = status if type(status) is int else None

    def received(self, count):
        with self._lock:
            self._bytes += count

    def read_finished(self):
        with self._lock:
            self._read_finished_at = monotonic()
            self._stage = 'procesando_json'

    def snapshot(self):
        now = monotonic()
        with self._lock:
            return {'etapa':self._stage,'duracion_segundos':round(now-self.started,3),
                    'espera_total_segundos':self.timeout,'cabeceras_recibidas':self._headers_at is not None,
                    'tiempo_hasta_cabeceras_segundos':round(self._headers_at-self.started,3) if self._headers_at is not None else None,
                    'tiempo_lectura_segundos':round((self._read_finished_at or now)-self._headers_at,3) if self._headers_at is not None else None,
                    'bytes_recibidos':self._bytes,'http_status':self._status}

    @staticmethod
    def _abort(sock):
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            sock.close()
        except OSError:
            pass

    def bind(self, sock):
        with self._lock:
            self._sockets.append(sock)
        if self.cancelled.is_set():
            self._abort(sock)
        self.check()

    def cancel(self):
        self.cancelled.set()
        with self._lock:
            sockets = list(self._sockets)
        for sock in sockets:
            self._abort(sock)

    def timeout_error(self):
        return AIError(f'Se agotó el límite total de {self.timeout:g} s sin completar la respuesta. '
                       'La espera local se detuvo; no se reintentó automáticamente. El consumo remoto puede ser desconocido.',
                       {'transporte':{**self.snapshot(),'categoria':'timeout_total'}})

    def check(self):
        if self.cancelled.is_set():
            raise AIError('Solicitud cancelada localmente; no se reintentó.',{'transporte':self.snapshot()})
        if monotonic() >= self.deadline:
            raise self.timeout_error()


@contextmanager
def controlled_request(control):
    previous = getattr(_REQUEST_LOCAL,'control',None)
    _REQUEST_LOCAL.control = control
    try:
        yield
    finally:
        _REQUEST_LOCAL.control = previous


class _TrackedHTTPSConnection(HTTPSConnection):
    def __init__(self, host, *, control, **kwargs):
        self._request_control = control
        super().__init__(host,**kwargs)

    def connect(self):
        self._request_control.check()
        self._request_control.stage('conectando_https')
        super().connect()
        self._request_control.bind(self.sock)
        self._request_control.stage('enviando_solicitud')

    def getresponse(self):
        self._request_control.check()
        self._request_control.stage('esperando_cabeceras')
        return super().getresponse()


class _TrackedHTTPSHandler(HTTPSHandler):
    def __init__(self, control):
        super().__init__()
        self._request_control = control

    def https_open(self, request):
        def connection(host, **kwargs):
            return _TrackedHTTPSConnection(host,control=self._request_control,**kwargs)
        return self.do_open(connection,request)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _TrackedHTTPHandler(HTTPHandler):
    def __init__(self, control):
        super().__init__()
        self.control = control

    def http_open(self, request):
        control = self.control

        class Connection(HTTPConnection):
            def connect(self):
                control.check()
                super().connect()
                control.bind(self.sock)

            def getresponse(self):
                control.check()
                control.stage('esperando_cabeceras')
                return super().getresponse()

        return self.do_open(Connection,request)


def urlopen(request, *, timeout):
    """Conserva certificados/proxies estándar y permite cerrar el socket de esta petición."""
    control = getattr(_REQUEST_LOCAL,'control',None)
    if control is None:
        return _stdlib_urlopen(request,timeout=timeout)
    control.check()
    return build_opener(_TrackedHTTPSHandler(control)).open(request,timeout=timeout)


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Objeto JSON con claves repetidas.')
        result[key] = value
    return result


def _invalid_json_constant(value):
    raise ValueError('Constante no permitida en JSON.')


def pricing_for_model(model, on_date=None):
    """Tarifa de referencia Standard de pago, nunca la factura de la cuenta."""
    day = on_date or datetime.now(timezone.utc).date()
    if model != 'gemini-3.8-flash' or day < date.fromisoformat(PRICING_CHECKED_ON):
        return None
    future = day >= date(2027, 1, 1)
    return {'modelo': model, 'moneda': 'USD', 'plan': 'Standard de pago',
            'entrada_por_millon': '1.50' if future else '0.75',
            'salida_por_millon': '7.50' if future else '3.75',
            'cache_por_millon': '0.15' if future else '0.075',
            'fecha_utc': day.isoformat(), 'verificado_en': PRICING_CHECKED_ON, 'fuente': PRICING_SOURCE}


def _token_count(value):
    return value if type(value) is int and value >= 0 else None


def account_usage(usage, model, on_date=None):
    usage = usage if isinstance(usage, dict) else {}
    prompt = _token_count(usage.get('promptTokenCount'))
    visible = _token_count(usage.get('candidatesTokenCount'))
    thoughts = _token_count(usage.get('thoughtsTokenCount', 0 if usage else None))
    cached = _token_count(usage.get('cachedContentTokenCount', 0 if usage else None))
    tools = _token_count(usage.get('toolUsePromptTokenCount', 0 if usage else None))
    reported_total = _token_count(usage.get('totalTokenCount'))
    output = visible + thoughts if visible is not None and thoughts is not None else None
    calculated_total = prompt + tools + output if None not in (prompt, tools, output) else None
    notes = []
    if cached is not None and prompt is not None and cached > prompt:
        notes.append('Los tokens en caché exceden la entrada informada.')
    if reported_total is not None and calculated_total is not None and reported_total != calculated_total:
        notes.append('El total informado no coincide con el desglose de tokens.')
    tier = str(usage.get('serviceTier') or '').lower()
    if tier not in ('', 'standard', 'unspecified', 'service_tier_standard', 'service_tier_unspecified'):
        notes.append('La respuesta no corresponde a la tarifa Standard de referencia.')
    prices = pricing_for_model(model, on_date)
    input_cost = output_cost = None
    if prices and not notes:
        if None not in (prompt, cached, tools):
            input_cost = (Decimal(prompt - cached + tools) * Decimal(prices['entrada_por_millon'])
                          + Decimal(cached) * Decimal(prices['cache_por_millon'])) / Decimal(1_000_000)
        if output is not None:
            output_cost = Decimal(output) * Decimal(prices['salida_por_millon']) / Decimal(1_000_000)
    if not prices:
        notes.append('No hay una tarifa verificada para este modelo y fecha.')
    if input_cost is None or output_cost is None:
        notes.append('Costo total no disponible; no se interpreta como consumo cero.')
    total_cost = input_cost + output_cost if input_cost is not None and output_cost is not None else None
    return {
        'tokens': {'entrada': prompt, 'entrada_cache': cached, 'entrada_herramientas': tools,
                   'salida_visible': visible, 'razonamiento': thoughts, 'salida_facturable': output,
                   'total': reported_total if reported_total is not None else calculated_total},
        'costo_estimado': {'moneda': 'USD', 'entrada': str(input_cost) if input_cost is not None else None,
                          'salida': str(output_cost) if output_cost is not None else None,
                          'total': str(total_cost) if total_cost is not None else None, 'tarifa': prices},
        'observaciones': notes,
    }


def enrich_metadata(metadata, model, on_date=None):
    result = dict(metadata)
    if 'contabilidad' not in result:
        result['contabilidad'] = account_usage(result.get('uso'), model, on_date)
    return result


def _configured_value(name):
    """Lee solo la configuración Gemini local, sin ejecutar ni expandir valores."""
    if name in os.environ:
        return os.environ[name].strip()
    try:
        content = ENV_PATH.read_text(encoding='utf-8-sig')
    except FileNotFoundError:
        return ''
    except (OSError, UnicodeError):
        raise AIError('No se pudo leer .env. Revisa sus permisos y guárdalo como UTF-8.') from None
    value = ''
    for number, line in enumerate(content.splitlines(), 1):
        key, separator, raw = line.partition('=')
        if key.strip() != name:
            continue
        try:
            parts = shlex.split(raw, comments=True, posix=True)
        except ValueError:
            raise AIError(f'Revisa el formato de {name} en .env, línea {number}.') from None
        if not separator or len(parts) > 1:
            raise AIError(f'Revisa el formato de {name} en .env, línea {number}.')
        value = parts[0] if parts else ''
    return value.strip()


def configured_model():
    active = providers.ACTIVE.get()
    if active:
        return active[0].model
    return _configured_value('GEMINI_MODEL') or DEFAULT_MODEL


def configured_timeout():
    active = providers.ACTIVE.get()
    if active:
        return active[0].timeout
    value = _configured_value('GEMINI_TIMEOUT_SECONDS')
    if not value:
        return DEFAULT_TIMEOUT_SECONDS
    if not value.isascii() or not value.isdigit() or not 30 <= int(value) <= 1800:
        raise AIError('GEMINI_TIMEOUT_SECONDS debe ser un número entero entre 30 y 1800 en .env o el entorno.')
    return int(value)


def check_configuration():
    active = providers.ACTIVE.get()
    if active:
        profile,key = active
        if profile.key_env and not key:
            raise AIError(f'Configura la credencial {profile.key_env}.')
        return key
    key = _configured_value('GEMINI_API_KEY')
    if not key:
        raise AIError('Pega tu clave en GEMINI_API_KEY dentro de .env, junto a initialize.py, y guarda el archivo. '
                      'Si todavía no existe, copia .env.example como .env.')
    return key


def _connection_failure(error, timeout, started):
    """Clasifica sin conservar mensajes externos, URLs o credenciales."""
    reason = error.reason if isinstance(error, URLError) else error
    code = getattr(reason, 'winerror', None) or getattr(reason, 'errno', None)
    if isinstance(reason, TimeoutError):
        category = 'timeout'
        message = (f'Se agotó la espera de red configurada ({timeout} s) al comunicar con Gemini. '
                   'Puedes ampliar GEMINI_TIMEOUT_SECONDS en .env.')
    elif isinstance(reason, PermissionError) or code in (13, 10013):
        category = 'permisos_red'
        message = 'El entorno bloqueó el acceso HTTPS a Gemini. Revisa los permisos de red de la terminal o del programa.'
    elif isinstance(reason, ssl.SSLCertVerificationError):
        category = 'certificado_tls'
        message = 'No se pudo verificar el certificado HTTPS de Gemini. Revisa los certificados del sistema o del proxy.'
    elif isinstance(reason, ssl.SSLError):
        category = 'tls'
        message = 'No se pudo establecer la conexión segura HTTPS con Gemini.'
    elif isinstance(reason, socket.gaierror):
        category = 'dns'
        message = 'No se pudo resolver el servidor de Gemini. Revisa la conexión y la configuración DNS.'
    elif isinstance(reason, ConnectionResetError) or code == 10054:
        category = 'conexion_reiniciada'
        message = 'La conexión con Gemini se reinició antes de recibir la respuesta. Revisa la red, VPN o proxy.'
    elif isinstance(reason, ConnectionRefusedError):
        category = 'conexion_rechazada'
        message = 'La conexión HTTPS con Gemini fue rechazada. Revisa la red o el proxy.'
    else:
        category = 'conexion'
        message = 'No se pudo completar el transporte HTTPS con Gemini.'
    if type(code) is int:
        message += f' Código de red: {code}.'
    return AIError(message + ' No se reintentó automáticamente.', {
        'transporte': {'categoria': category, 'espera_segundos': timeout,
                      'duracion_segundos': round(monotonic() - started, 3),
                      'codigo_red': code if type(code) is int else None}})


def _generation_body(context, instructions, schema, max_output_tokens=None):
    text = json.dumps(context, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    if len(text) > MAX_INPUT_CHARACTERS:
        raise AIError('El paper supera el límite de esta versión; no se envió ni se truncó su contenido.')
    limit = output_limit(max_output_tokens)
    return {
        'systemInstruction': {'parts': [{'text': instructions}]},
        'contents': [{'role': 'user', 'parts': [{'text': text}]}],
        'generationConfig': {'responseMimeType': 'application/json', 'responseJsonSchema': schema,
                             'maxOutputTokens': limit, 'candidateCount': 1},
    }


def _request_fingerprint(body, model):
    text = json.dumps({'modelo': model, 'solicitud': body}, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def preview_usage(context, instructions, schema, model, counted=None, on_date=None, *, max_output_tokens=None):
    active = providers.ACTIVE.get()
    if active:
        from dataclasses import replace
        return providers.preview(replace(active[0],model=model),context,instructions,schema,output_limit(max_output_tokens))
    body = _generation_body(context, instructions, schema, max_output_tokens)
    limit = body['generationConfig']['maxOutputTokens']
    fingerprint = _request_fingerprint(body, model)
    if (isinstance(counted, dict) and counted.get('huella_solicitud') == fingerprint
            and _token_count(counted.get('tokens_entrada')) is not None):
        tokens, method = counted['tokens_entrada'], 'countTokens (contenido e instrucciones; previsión)'
    else:
        tokens = math.ceil(len(json.dumps(body, ensure_ascii=False, separators=(',', ':'))) / 4)
        method = 'aproximación local por caracteres; no es un conteo facturado'
    estimate = account_usage({'promptTokenCount': tokens, 'candidatesTokenCount': limit,
                              'thoughtsTokenCount': 0}, model, on_date)
    return {'tokens_entrada': tokens, 'metodo': method, 'limite_tokens_salida': limit,
            'costo_entrada': estimate['costo_estimado']['entrada'],
            'costo_salida_al_limite': estimate['costo_estimado']['salida'],
            'costo_escenario_al_limite': estimate['costo_estimado']['total'],
            'tarifa': estimate['costo_estimado']['tarifa'], 'huella_solicitud': fingerprint}


def read_json_response(request, timeout, *, managed=False):
    control = getattr(_REQUEST_LOCAL,'control',None)
    if control is not None:
        control.check()
        control.stage('abriendo_https')
    if managed:
        handlers = [_NoRedirect(),_TrackedHTTPSHandler(control)]
        if request.type == 'http':
            handlers.extend([ProxyHandler({}),_TrackedHTTPHandler(control)])
        response = build_opener(*handlers).open(request,timeout=timeout)
    else:
        response = urlopen(request,timeout=timeout)
    with response:
        if control is not None:
            control.headers(getattr(response,'status',None))
            if hasattr(response,'read1'):
                chunks = []
                while True:
                    control.check()
                    chunk = response.read1(65536)
                    if not chunk:
                        break
                    control.received(len(chunk))
                    chunks.append(chunk)
                raw = b''.join(chunks)
            else:
                control.check()
                raw = response.read()
                control.received(len(raw))
            control.check()
            control.read_finished()
        else:
            raw = response.read()
        data = json.loads(raw.decode('utf-8'),object_pairs_hook=_unique_json_object,parse_constant=_invalid_json_constant)
    if not isinstance(data,dict):
        raise ValueError('La respuesta HTTP no contiene un objeto JSON.')
    return data


def _post(model, method, body):
    """La clave solo viaja en la cabecera. No reintenta peticiones."""
    if not re.fullmatch(r'gemini-[A-Za-z0-9._-]+', model):
        raise AIError('GEMINI_MODEL debe contener un identificador de modelo Gemini válido.')
    key = check_configuration()
    timeout = configured_timeout()
    request = Request(f'https://generativelanguage.googleapis.com/v1beta/models/{model}:{method}',
                      data=json.dumps(body, ensure_ascii=False, allow_nan=False).encode('utf-8'),
                      headers={'Content-Type': 'application/json',
                               'x-goog-api-key': key}, method='POST')
    started = monotonic()
    control = getattr(_REQUEST_LOCAL,'control',None)
    try:
        data = read_json_response(request,timeout)
    except HTTPError as error:
        if control is not None:
            control.headers(error.code)
            control.stage('error_http')
        messages = {400: 'Gemini rechazó la solicitud. Comprueba el modelo, la clave y sus límites.',
                    401: 'Gemini rechazó las credenciales. Revisa GEMINI_API_KEY.',
                    403: 'Gemini denegó el acceso. Revisa la clave y los permisos de tu cuenta.',
                    404: 'El modelo Gemini no existe o no está disponible para esta cuenta.',
                    408: 'Gemini agotó el tiempo de la solicitud.',
                    429: 'Gemini indicó un límite de uso o cuota. Revisa tu cuenta antes de reintentar.',
                    500: 'Gemini tuvo un error interno al procesar la solicitud.',
                    502: 'La pasarela de Gemini no devolvió una respuesta válida.',
                    503: 'Gemini está temporalmente no disponible.',
                    504: 'La pasarela de Gemini agotó el tiempo de respuesta.'}
        code = error.code
        error.close()
        message = messages.get(code, f'Gemini devolvió un error HTTP {code}.')
        raise AIError(message + ' No se reintentó automáticamente.', {'transporte': {
            'categoria': 'http', 'http_status': code, 'espera_segundos': timeout,
            'duracion_segundos': round(monotonic() - started, 3)}}) from None
    except (URLError, OSError, TimeoutError) as error:
        raise _connection_failure(error, timeout, started) from None
    except AIError:
        raise
    except (UnicodeError, ValueError):
        raise AIError('Gemini devolvió una respuesta sin JSON válido; no se importaron afirmaciones.') from None
    return data


def count_tokens(context, instructions, schema, model):
    """Consulta explícita de tokenización, sin generar afirmaciones."""
    if providers.ACTIVE.get():
        return preview_usage(context,instructions,schema,model)
    body = _generation_body(context, instructions, schema)
    data = _post(model, 'countTokens', {'generateContentRequest': {'model': f'models/{model}', **body}})
    count = _token_count(data.get('totalTokens'))
    if count is None:
        raise AIError('Gemini no devolvió un conteo previo de tokens válido.')
    return {'tokens_entrada': count, 'huella_solicitud': _request_fingerprint(body, model)}


def request_claims(context, instructions, schema, model, *, max_output_tokens=None):
    """Una generación; conserva el consumo incluso si la salida no se acepta."""
    active = providers.ACTIVE.get()
    if active:
        from dataclasses import replace
        profile,key = active
        profile = replace(profile,model=model)
        limit = output_limit(max_output_tokens)
        if getattr(_REQUEST_LOCAL,'control',None) is not None:
            return providers.generate(profile,key,context,instructions,schema,limit)
        with controlled_request(RequestControl(profile.timeout)):
            return providers.generate(profile,key,context,instructions,schema,limit)
    request_day = datetime.now(timezone.utc).date()
    data = _post(model, 'generateContent', _generation_body(context, instructions, schema, max_output_tokens))
    metadata = enrich_metadata({'response_id': data.get('responseId'), 'modelo_devuelto': data.get('modelVersion'),
                                'uso': data.get('usageMetadata') or {}}, model, request_day)
    return parse_gemini_output(data,metadata)


def parse_gemini_output(data, metadata):
    candidates = data.get('candidates') or []
    if not isinstance(candidates, list) or len(candidates) != 1 or not isinstance(candidates[0], dict):
        raise AIError('Gemini no devolvió una respuesta utilizable; puede haber bloqueado el contenido.', metadata)
    candidate = candidates[0]
    if candidate.get('finishReason') != 'STOP':
        raise AIError('La respuesta de Gemini fue bloqueada o quedó incompleta; no se importaron afirmaciones.', metadata)
    content = candidate.get('content') or {}
    if not isinstance(content, dict):
        raise AIError('La respuesta de Gemini no contiene un mensaje válido.', metadata)
    parts = content.get('parts') or []
    if not isinstance(parts, list):
        raise AIError('La respuesta de Gemini no contiene partes de texto válidas.', metadata)
    output = ''.join(part['text'] for part in parts if isinstance(part, dict)
                     and isinstance(part.get('text'), str) and not part.get('thought'))
    try:
        result = json.loads(output, object_pairs_hook=_unique_json_object, parse_constant=_invalid_json_constant)
    except (TypeError, ValueError):
        metadata['respuesta_texto_no_valida'] = output
        raise AIError('Gemini no devolvió el JSON de afirmaciones esperado.', metadata) from None
    return result, metadata
