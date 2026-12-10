"""Recorrido automático y adaptadores sin credenciales ni llamadas reales."""

from contextlib import closing, redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import pymupdf

import launcher
from ia_integration import analysis, client, providers
from services import automatic_review as auto
from storage.repository import open_database
from verification_fixtures import logic


def profile(kind='compatible', **options):
    url = providers.PROVIDERS[kind][1] or 'http://127.0.0.1:1234/v1'
    model = client.DEFAULT_MODEL if kind=='gemini' else 'model-test'
    return providers.Profile(kind,model,url,'TEST_API_KEY',**options)


def response(kind, value, *, complete=True):
    content = json.dumps(value)
    if kind=='gemini':
        return {'candidates':[{'finishReason':'STOP' if complete else 'MAX_TOKENS',
                               'content':{'parts':[{'text':content}]}}],
                'usageMetadata':{'promptTokenCount':100,'candidatesTokenCount':20,'totalTokenCount':120}}
    if kind=='anthropic':
        return {'stop_reason':'end_turn' if complete else 'max_tokens','content':[{'type':'text','text':content}],
                'usage':{'input_tokens':100,'output_tokens':20}}
    return {'choices':[{'finish_reason':'stop' if complete else 'length','message':{'content':content}}],
            'usage':{'prompt_tokens':100,'completion_tokens':20,'total_tokens':120}}


class AdapterTests(unittest.TestCase):
    def test_environment_takes_priority_and_existing_gemini_key_survives_unavailable_vault(self):
        chosen=providers.Profile('gemini',client.DEFAULT_MODEL,providers.PROVIDERS['gemini'][1],'GEMINI_API_KEY')
        with patch.dict(os.environ,{'GEMINI_API_KEY':'environment'}),patch.object(providers,'native_vault') as vault:
            self.assertEqual(providers.resolve_key(chosen),'environment')
            vault.assert_not_called()
        with patch.dict(os.environ,{},clear=True),patch.object(providers,'native_vault') as vault,patch.object(
                client,'_configured_value',return_value='file-credential'):
            vault.return_value.get_password.side_effect=OSError('Vault unavailable')
            self.assertEqual(providers.resolve_key(chosen),'file-credential')

    def test_all_adapters_send_expected_shape_and_keep_usage_out_of_secrets(self):
        suffixes = {'gemini':':generateContent','anthropic':'/messages','openai':'/chat/completions',
                    'mistral':'/chat/completions','compatible':'/chat/completions'}
        for kind,suffix in suffixes.items():
            chosen = profile(kind,temperature=0.2,max_tokens=512,input_rate='1',output_rate='2')
            with self.subTest(kind=kind),providers.using(chosen,'private-test-token'),patch.object(
                    client,'read_json_response',return_value=response(kind,{'ok':True})) as send:
                result,meta = analysis._wait_for_claims({'question':'ok'},chosen.model,lambda msg:None,
                    instructions='devuelve JSON',schema=auto.CONNECTION_SCHEMA)
                request = send.call_args.args[0]
                body = json.loads(request.data)
                headers = {key.lower():value for key,value in request.header_items()}
                self.assertEqual(result,{'ok':True})
                self.assertTrue(request.full_url.endswith(suffix))
                self.assertNotIn('private-test-token',json.dumps([request.full_url,body,meta]))
                if kind=='gemini':
                    self.assertEqual(headers['x-goog-api-key'],'private-test-token')
                    config = body['generationConfig']
                    self.assertEqual(config['maxOutputTokens'],512)
                    self.assertEqual(config['temperature'],0.2)
                else:
                    key = 'x-api-key' if kind=='anthropic' else 'authorization'
                    self.assertTrue(headers[key].endswith('private-test-token'))
                    self.assertEqual(body['max_completion_tokens' if kind=='openai' else 'max_tokens'],512)
                    self.assertEqual(body['temperature'],0.2)
                self.assertEqual(meta['contabilidad']['tokens']['total'],120)
                self.assertEqual(meta['contabilidad']['costo_estimado']['total'],'0.00014')
                self.assertIn('0.000140',analysis._account_text(meta['contabilidad']))

    def test_rate_limit_retries_but_ambiguous_transport_failures_do_not(self):
        chosen = profile('openai',retries=2)
        throttled = HTTPError(chosen.base_url,429,'test',{},None)
        control = client.RequestControl(30)
        with providers.using(chosen,'secret'),client.controlled_request(control),patch.object(
                control.cancelled,'wait',return_value=False),patch.object(client,'read_json_response',
                side_effect=[throttled,response('openai',{'ok':True})]) as send:
            result,meta=client.request_claims({},'JSON',auto.CONNECTION_SCHEMA,chosen.model)
            self.assertEqual(result,{'ok':True})
            self.assertEqual(meta['intentos_http'],2)
            self.assertEqual(send.call_count,2)
        with providers.using(chosen,'secret'),patch.object(client,'read_json_response',
                side_effect=ConnectionResetError('external private message')) as send:
            with self.assertRaises(client.AIError) as failed:
                client.request_claims({},'JSON',auto.CONNECTION_SCHEMA,chosen.model)
            send.assert_called_once()
            self.assertNotIn('external private message',str(failed.exception))

    def test_incomplete_generation_keeps_reported_usage(self):
        chosen = profile('anthropic')
        with providers.using(chosen,'secret'),patch.object(client,'read_json_response',
                return_value=response('anthropic',{'ok':True},complete=False)):
            with self.assertRaises(client.AIError) as failed:
                client.request_claims({},'JSON',auto.CONNECTION_SCHEMA,chosen.model)
        self.assertEqual(failed.exception.metadata['contabilidad']['tokens']['total'],120)


class LauncherTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.dataset=self.root/'dataset'
        for name in ('Selected','Other'):
            project=self.dataset/name
            project.mkdir(parents=True)
            with pymupdf.open() as doc:
                doc.new_page().insert_text((65,90),'The first outcome was higher in the trial group.')
                doc.new_page().insert_text((65,90),'The second outcome was measured after the intervention.')
                doc.save(project/'paper.pdf')
        self.db=self.root/'state'/'review.db'
        self.output=self.root/'published'
        self.ai=profile(input_rate='1',output_rate='2')

    def fake_provider(self,request,timeout,*,managed):
        body=json.loads(request.data)
        context=json.loads(body['messages'][-1]['content'])
        if context.get('prueba'):
            return response('compatible',{'ok':True})
        if context.get('fase')==1:
            fragment=context['bloques'][0]['texto']
            return response('compatible',{'afirmaciones':[{'id':'A1','afirmacion':'El primer desenlace fue mayor.',
                'fragmento_original':fragment,'bloques_relacionados':[]}]})
        if context.get('fase')==2:
            return response('compatible',{'afirmacion_id':context['afirmacion_id'],'veredicto':'Cannot be assessed',
                'justificacion':'No hay evidencia independiente suficiente.','bloques_consultados':[],'evidencias':[],
                'limitaciones':['Evidencia insuficiente.'],'informacion_faltante':[],
                'evaluacion_logica':logic('Cannot be assessed')})
        return response('compatible',{'bloques':[{'bloque_id':b['bloque_id'],'hallazgos':[
            {'id':'H1','tipo':'afirmacion','contenido':'Se midió un segundo desenlace tras el tratamiento.',
             'fragmento_original':b['texto']}]} for b in context['bloques']]})

    def run_selected(self,review=True):
        with redirect_stdout(io.StringIO()):
            return auto.run_review(self.dataset,self.db,self.output,['Selected/paper.pdf'],['primera_pagina'],{},
                review,self.ai,'fake-secret',progress=lambda msg:None)

    def test_selected_pdf_runs_all_phases_and_resume_reuses_sqlite_with_no_new_requests(self):
        with patch.object(client,'read_json_response',side_effect=self.fake_provider) as transport:
            result=self.run_selected()
        self.assertEqual(result['estado'],'completado',result['errores'])
        self.assertEqual(result['papers'][0]['verificacion']['evaluadas'],2)
        self.assertEqual(transport.call_count,5)
        self.assertEqual(result['consumo_revision']['tokens_conocidos'],480)
        self.assertEqual(result['prueba_conexion']['tokens_conocidos'],120)
        self.assertTrue(Path(result['expedientes']['indice']).is_relative_to(self.output))
        report=Path(result['expedientes']['expedientes'][0]['json'])
        self.assertEqual(len(json.loads(report.read_text(encoding='utf-8'))['afirmaciones']),2)
        self.assertNotIn('fake-secret',Path(result['registro']).read_text(encoding='utf-8'))
        with closing(open_database(self.db,readonly=True)) as conn:
            self.assertEqual([r[0] for r in conn.execute('SELECT nombre FROM Proyectos')],['Selected'])
            self.assertEqual([r[0] for r in conn.execute('SELECT DISTINCT proveedor FROM VerificacionesAfirmacion')],['compatible'])
        with patch.object(client,'read_json_response',side_effect=AssertionError('Cache must not call API')) as send:
            resumed=self.run_selected()
        send.assert_not_called()
        self.assertEqual(resumed['estado'],'completado')
        self.assertEqual(resumed['consumo_revision']['solicitudes'],0)
        self.assertEqual(resumed['papers'][0]['analisis_id'],result['papers'][0]['analisis_id'])

    def test_failed_verification_keeps_dossier_and_retries_only_pending_on_resume(self):
        def fail_verification(request,timeout,*,managed):
            body=json.loads(request.data)
            content=json.loads(body['messages'][-1]['content'])
            if content.get('fase')==2:
                return response('compatible',{},complete=False)
            return self.fake_provider(request,timeout,managed=managed)
        with patch.object(client,'read_json_response',side_effect=fail_verification):
            partial=self.run_selected(review=False)
        self.assertEqual(partial['estado'],'parcial')
        self.assertTrue(partial['errores'])
        self.assertTrue(Path(partial['expedientes']['indice']).is_file())
        with patch.object(client,'read_json_response',side_effect=self.fake_provider) as send:
            result=self.run_selected(review=False)
        self.assertEqual(send.call_count,2)  # Prueba de conexión y verificación pendiente.
        self.assertEqual(result['estado'],'completado')
        self.assertEqual(result['papers'][0]['analisis_id'],partial['papers'][0]['analisis_id'])

    def test_preferences_roundtrip_stores_reference_to_credential_only(self):
        prefs=launcher.Preferences(str(self.dataset),str(self.db),str(self.output),'all',['abstract'],{},True,self.ai)
        path=self.root/'prefs.json'
        with providers.using(self.ai,'fake-secret'):
            launcher.save_preferences(path,prefs)
        self.assertEqual(launcher.load_preferences(path),prefs)
        self.assertNotIn('fake-secret',path.read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
