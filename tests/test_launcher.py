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

    def test_mistral_large_reads_json_from_text_chunks(self):
        _, url, key_env = providers.PROVIDERS['mistral']
        chosen = providers.Profile('mistral', 'mistral-large-4-0', url, key_env)
        data = response('mistral', {'ok': True})
        data['choices'][0]['message']['content'] = [
            {'type': 'thinking', 'thinking': [{'type': 'text', 'text': 'Razonamiento'}]},
            {'type': 'text', 'text': '{"ok":'},
            {'type': 'text', 'text': 'true}'},
        ]
        with providers.using(chosen, 'secret'), patch.object(client, 'read_json_response', return_value=data):
            result, _ = client.request_claims({}, 'JSON', auto.CONNECTION_SCHEMA, chosen.model)
        self.assertEqual(result, {'ok': True})


class ModelSelectionTests(unittest.TestCase):
    def test_enter_selects_the_recommended_model_for_each_provider(self):
        expected = {
            '1': ('gemini', client.DEFAULT_MODEL),
            '2': ('openai', 'gpt-6.2-sol'),
            '3': ('anthropic', 'claude-sonnet-5-5'),
            '4': ('mistral', 'mistral-small-4-0-26-03'),
        }
        for choice, (kind, model) in expected.items():
            with self.subTest(provider=kind), redirect_stdout(io.StringIO()) as output, patch(
                'builtins.input', side_effect=[choice, '']
            ), patch.object(client, 'configured_model', return_value=client.DEFAULT_MODEL):
                selected = launcher._choose_provider(profile())
                self.assertEqual((selected.provider, selected.model), (kind, model))
                self.assertEqual(selected.key_env, providers.PROVIDERS[kind][2])
                self.assertIn(f'1. {model} · Recomendado', output.getvalue())

    def test_saved_models_remain_preselected_and_can_be_changed(self):
        saved = profile('openai', timeout=42, retries=1)
        with redirect_stdout(io.StringIO()), patch('builtins.input', side_effect=['', '']) as ask:
            self.assertEqual(launcher._choose_provider(saved), saved)
            self.assertIn(saved.model, ask.call_args.args[0])
        with redirect_stdout(io.StringIO()), patch('builtins.input', side_effect=['', '99', '2']):
            alternate = launcher._choose_provider(saved)
        self.assertEqual(alternate.model, 'gpt-6-luna')
        self.assertEqual((alternate.timeout, alternate.retries), (42, 1))

    def test_manual_model_and_cancellation(self):
        saved = profile('gemini')
        with redirect_stdout(io.StringIO()), patch('builtins.input', side_effect=['2', 'm', 'custom-model']):
            self.assertEqual(launcher._choose_provider(saved).model, 'custom-model')
        for selections in (['2', '0'], ['2', 'm', '0'], ['5', '0']):
            with self.subTest(selections=selections), redirect_stdout(io.StringIO()), patch(
                'builtins.input', side_effect=selections
            ):
                self.assertIs(launcher._choose_provider(saved), saved)
        with redirect_stdout(io.StringIO()) as output, patch(
            'builtins.input', side_effect=['5', 'local/model', 'http://localhost:1234/v1', '-']
        ):
            selected = launcher._choose_provider(saved)
        self.assertEqual((selected.provider, selected.model, selected.key_env), ('compatible', 'local/model', ''))
        self.assertNotIn('Modelos sugeridos', output.getvalue())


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

    def test_numeric_menu_selects_a_paper_and_runs_without_a_configuration_wizard(self):
        prefs=launcher.Preferences(str(self.dataset),str(self.db),str(self.output),[],['primera_pagina'],{},False,self.ai)
        path=self.root/'prefs.json'
        launcher.save_preferences(path,prefs)
        output=io.StringIO()
        with redirect_stdout(output),patch('builtins.input',side_effect=['2','2','4','s','s','','0']),patch.object(
                launcher,'pause_screen'),patch.object(providers,'resolve_key',return_value='fake-secret'),patch.object(
                client,'read_json_response',side_effect=self.fake_provider) as transport:
            self.assertEqual(launcher.main(['--config',str(path)]),0)
        self.assertEqual(transport.call_count,3)
        self.assertEqual(launcher.load_preferences(path).papers,['Selected/paper.pdf'])
        self.assertTrue(list(self.output.glob('revision_*/index.html')))
        self.assertIn('Opción 2: elige los papers',output.getvalue())
        self.assertIn('RESUMEN DE EJECUCIÓN',output.getvalue())

    def test_cancelled_review_returns_to_menu_without_reading_a_key_or_sending_documents(self):
        prefs=launcher.Preferences(str(self.dataset),str(self.db),str(self.output),'all',['primera_pagina'],{},False,self.ai)
        path=self.root/'prefs.json'
        launcher.save_preferences(path,prefs)
        with redirect_stdout(io.StringIO()),patch('builtins.input',side_effect=['4','','0']),patch.object(
                providers,'resolve_key') as get_key,patch.object(launcher,'_run') as run:
            self.assertEqual(launcher.main(['--config',str(path)]),0)
        get_key.assert_not_called()
        run.assert_not_called()
        self.assertEqual(launcher.load_preferences(path),prefs)

    def test_initial_setup_saves_dataset_scope_and_review_without_calling_a_provider(self):
        prefs=launcher.Preferences(str(self.dataset),str(self.db),str(self.output),[],['primera_pagina'],{},False,self.ai)
        path=self.root/'prefs.json'
        with redirect_stdout(io.StringIO()),patch.object(launcher,'_default_preferences',return_value=prefs),patch.object(
                launcher,'initialize_workspace'),patch('builtins.input',
                side_effect=['8','','2','2 3','s','p','2','','','0']),patch.object(providers,'resolve_key') as key_lookup:
            self.assertEqual(launcher.main(['--config',str(path)]),0)
        key_lookup.assert_not_called()
        saved=launcher.load_preferences(path)
        self.assertEqual(saved.papers,['Selected/paper.pdf'])
        self.assertEqual(saved.scopes,['abstract','resultados'])
        self.assertTrue(saved.complementary)
        self.assertEqual((saved.ai.provider, saved.ai.model), ('openai', 'gpt-6.2-sol'))

    def test_guided_review_resumes_tables_and_only_calls_ai_after_approval(self):
        name='Selected/paper.pdf'
        with pymupdf.open() as doc:
            for number in (1,2):
                page=doc.new_page()
                page.insert_text((50,50),f'Table {number}. Observed outcomes')
                for x in (50,150,250):
                    page.draw_line((x,100),(x,190))
                for y in (100,130,160,190):
                    page.draw_line((50,y),(250,y))
                for row,values in enumerate((('Group','Count'),('A','12'),('B','24'))):
                    for column,value in enumerate(values):
                        page.insert_text((60+column*100,120+row*30),value)
            doc.save(self.dataset/name)
        prefs=launcher.Preferences(str(self.dataset),str(self.db),str(self.output),[name],['primera_pagina'],{},False,self.ai)

        def reviewed_pages():
            with closing(open_database(self.db,readonly=True)) as connection:
                return [r[0] for r in connection.execute('''SELECT b.pagina FROM TablasArchivadas t
                    JOIN Bloques b ON b.bloque_id=t.bloque_id WHERE t.estado_revision='revisado' ORDER BY b.pagina''')]

        with redirect_stdout(io.StringIO()),patch('ui.table_viewer._print_paginated'),patch(
                'builtins.input',side_effect=['4','Comprobada','0']),patch.object(client,'read_json_response') as send:
            launcher._run(prefs,'fake-secret',guided=True)
        send.assert_not_called()
        self.assertEqual(reviewed_pages(),[1])

        def check_approval(request,timeout,*,managed):
            self.assertEqual(reviewed_pages(),[1,2])
            return self.fake_provider(request,timeout,managed=managed)

        output=io.StringIO()
        with redirect_stdout(output),patch('ui.table_viewer._print_paginated'),patch(
                'builtins.input',side_effect=['4','','s','']),patch.object(
                client,'read_json_response',side_effect=check_approval) as send:
            self.assertEqual(launcher._run(prefs,'fake-secret',guided=True),0,output.getvalue())
        self.assertEqual(send.call_count,3)
        self.assertTrue(list(self.output.glob('revision_*/index.html')))


if __name__ == '__main__':
    unittest.main()
