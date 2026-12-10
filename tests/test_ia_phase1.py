"""Contrato de primera página, candidatos y revisión, sin solicitudes reales."""

from contextlib import closing, redirect_stdout
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID

import initialize
from ia_integration import analysis, client
from services.project_service import delete_project, get_project_summary
from services.structure_service import generate_for_paper
from storage.repository import open_database
from test_structure import source_payload, block


class FirstPhaseTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = self.root / 'database.db'
        output = redirect_stdout(io.StringIO())
        output.__enter__(); self.addCleanup(output.__exit__, None, None, None)
        with patch.object(initialize, 'DATABASE_PATH', self.database):
            initialize.initialize_database()
        self.payload = source_payload()
        self.fragment = 'The β marker was associated with risk.\nUncertainty remains.'
        self.payload['datos']['paginas'][0]['texto'] = 'Title\nABSTRACT\n' + self.fragment + '\nEnd.'
        self.payload['datos']['paginas'][1]['texto'] = 'LATER_BODY_SECRET is not first-page evidence.'
        self.payload['datos']['paginas'][1]['bloques'].append(block(['LATER_BODY_SECRET'], y=500))
        self.payload['datos']['paginas'][1]['tablas'] = [{'tabla':1,'bbox':[30,540,200,580],
            'filas':[['ID','Value'],['MATRIX_SECRET','001']]}]
        with closing(open_database(self.database)) as connection, connection:
            connection.execute("INSERT INTO Proyectos(nombre,ruta) VALUES ('Project',?)", (str(self.root),))
            connection.execute("INSERT INTO Papers(project_id,archivo,ruta,contenido) VALUES (1,'paper.pdf',?,?)",
                               (str(self.root/'paper.pdf'),json.dumps(self.payload)))
        generate_for_paper(self.database,1)
        self.context = analysis.prepare_context(self.database,1)
        self.candidate = next(b['bloque_id'] for b in self.context['indice_bloques'] if b['pagina']==2)
        self.response = {'afirmaciones':[{'id':'A1','afirmacion':'El marcador se asocia con el riesgo; persiste incertidumbre.',
            'fragmento_original':self.fragment,'bloques_relacionados':[self.candidate]}]}
        environment = patch.dict(os.environ,{'GEMINI_API_KEY':'test-not-real','GEMINI_MODEL':client.DEFAULT_MODEL,
                                             'GEMINI_TIMEOUT_SECONDS':'300'})
        environment.start(); self.addCleanup(environment.stop)

    def rows(self,sql,args=()):
        with closing(open_database(self.database)) as connection:
            return [dict(row) for row in connection.execute(sql,args)]

    def run_fake(self,response=None,**kwargs):
        with patch.object(client,'request_claims',return_value=(response if response is not None else self.response,
                {'uso':{'promptTokenCount':1000,'candidatesTokenCount':200,'totalTokenCount':1200}})) as send:
            result=analysis.run_analysis(self.database,1,progress=lambda message:None,**kwargs)
        return result,send

    def test_only_first_page_and_complete_metadata_index_are_sent_without_extracting_tables(self):
        with patch('pymupdf.open',side_effect=AssertionError('No PDF')):
            context=analysis.prepare_context(self.database,1)
        sent=json.loads(client._generation_body(context,analysis.INSTRUCTIONS,analysis.CLAIMS_SCHEMA)['contents'][0]['parts'][0]['text'])
        serialized=json.dumps(sent,ensure_ascii=False)
        self.assertEqual(sent['primera_pagina']['texto'],self.payload['datos']['paginas'][0]['texto'])
        self.assertNotIn('LATER_BODY_SECRET',serialized)
        self.assertNotIn('MATRIX_SECRET',serialized)
        self.assertNotIn('tablas',sent)
        self.assertEqual([b['bloque_id'] for b in sent['indice_bloques']],
                         [r['bloque_id'] for r in self.rows('SELECT bloque_id FROM Bloques ORDER BY orden')])
        self.assertTrue(any(b['tipo']=='tabla' for b in sent['indice_bloques']))

    def test_an_existing_structure_is_required_and_missing_first_page_is_not_replaced(self):
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("INSERT INTO Papers(project_id,archivo,ruta,contenido) VALUES (1,'other.pdf',?,?)",
                               (str(self.root/'other.pdf'),json.dumps(self.payload)))
        with self.assertRaisesRegex(ValueError,'estructura'):
            analysis.prepare_context(self.database,2)
        source=deepcopy(self.payload)
        source['datos']['paginas'][0]['texto']=''
        with closing(open_database(self.database)) as connection,connection:
            connection.execute('UPDATE EstructurasPaper SET fuente_json=?',(json.dumps(source),))
        with self.assertRaisesRegex(ValueError,'primera página'):
            analysis.prepare_context(self.database,1)

    def test_roundtrip_keeps_literal_offsets_original_json_and_candidate_relations_separate(self):
        (identifier,created),send=self.run_fake()
        self.assertTrue(created); send.assert_called_once()
        run=analysis.list_analyses(self.database,1)[0]
        claim=self.rows('SELECT * FROM Afirmaciones')[0]
        candidate=self.rows('SELECT * FROM BloquesCandidatosAfirmacion')[0]
        self.assertEqual(UUID(claim['afirmacion_id']).version,4)
        self.assertEqual(claim['id_respuesta'],'A1')
        self.assertEqual(claim['fragmento_original'],self.fragment)
        self.assertEqual(self.context['primera_pagina']['texto'][claim['inicio_caracter']:claim['fin_caracter']],self.fragment)
        self.assertEqual(claim['utilidad'],'pendiente')
        self.assertEqual(candidate['pertinencia'],'pendiente')
        self.assertEqual(candidate['bloque_id'],self.candidate)
        self.assertEqual(json.loads(run['respuesta_json']),self.response)
        self.assertEqual(run['afirmaciones'],1)
        self.assertFalse(self.rows("SELECT name FROM sqlite_master WHERE name IN ('FuentesAfirmacion','AfirmacionesIniciales')"))
        view=analysis._analysis_text(self.database,identifier)
        self.assertIn('FRAGMENTO ORIGINAL',view)
        self.assertIn('Verificación científica pendiente',view)

    def test_empty_candidates_and_empty_claims_are_valid_not_evidence_failures(self):
        response=deepcopy(self.response)
        response['afirmaciones'][0]['bloques_relacionados']=[]
        (identifier,_),_=self.run_fake(response)
        self.assertEqual(analysis.list_analyses(self.database,1)[0]['estado'],'completado')
        self.assertFalse(self.rows('SELECT * FROM BloquesCandidatosAfirmacion'))
        self.assertIn('lista vacía es válida',analysis._analysis_text(self.database,identifier))
        self.run_fake({'afirmaciones':[]},force=True)
        run=analysis.list_analyses(self.database,1)[0]
        self.assertEqual(run['estado'],'completado')
        self.assertEqual(run['afirmaciones'],0)

    def test_nonliteral_first_page_quotes_and_later_page_fragments_are_rejected(self):
        for fragment in (self.fragment.replace('\n',' '),self.fragment.replace('β','13'),
                         self.payload['datos']['paginas'][1]['texto'],''):
            response=deepcopy(self.response)
            response['afirmaciones'][0]['fragmento_original']=fragment
            accepted,issues=analysis.validate_claims(response,self.context)
            self.assertFalse(accepted)
            self.assertEqual(len(issues),1)
        context=deepcopy(self.context)
        context['primera_pagina']['texto']+='\n'+self.fragment
        accepted,issues=analysis.validate_claims(self.response,context)
        self.assertFalse(accepted)
        self.assertIn('varias veces',issues[0]['motivo'])

    def test_candidate_ids_must_be_unique_integers_in_the_exact_sent_structure(self):
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("INSERT INTO Papers(project_id,archivo,ruta,contenido) VALUES (1,'other.pdf',?,?)",
                               (str(self.root/'other.pdf'),json.dumps(self.payload)))
        generate_for_paper(self.database,2)
        foreign=analysis.prepare_context(self.database,2)['indice_bloques'][0]['bloque_id']
        for values in ([999999],[foreign],[True],['1'],[self.candidate,self.candidate],None):
            response=deepcopy(self.response)
            response['afirmaciones'][0]['bloques_relacionados']=values
            with self.subTest(values=values):
                accepted,issues=analysis.validate_claims(response,self.context)
                self.assertFalse(accepted)
                self.assertEqual(len(issues),1)

    def test_duplicate_claim_identifiers_are_all_rejected_and_invalid_fields_do_not_import(self):
        response={'afirmaciones':[deepcopy(self.response['afirmaciones'][0]) for _ in range(2)]}
        accepted,issues=analysis.validate_claims(response,self.context)
        self.assertFalse(accepted)
        self.assertEqual(len(issues),2)
        for change in ({'id':True},{'id':'A0'},{'afirmacion':''},{'veredicto':'Verified'}):
            response=deepcopy(self.response)
            response['afirmaciones'][0].update(change)
            accepted,issues=analysis.validate_claims(response,self.context)
            self.assertFalse(accepted)
            self.assertEqual(len(issues),1)

    def test_partial_json_keeps_rejected_proposals_and_their_diagnostics(self):
        response=deepcopy(self.response)
        invalid=deepcopy(response['afirmaciones'][0]); invalid.update({'id':'A2','bloques_relacionados':[999999]})
        response['afirmaciones'].append(invalid)
        self.run_fake(response)
        run=analysis.list_analyses(self.database,1)[0]
        self.assertEqual(run['estado'],'parcial')
        self.assertEqual(run['afirmaciones'],1)
        self.assertEqual(json.loads(run['respuesta_json']),response)
        self.assertEqual(json.loads(run['incidencias_json'])[0]['afirmacion_respuesta'],2)

    def test_invalid_top_level_json_is_preserved_without_importing_claims(self):
        for response in ({'wrong':[]},None,[],'invalid root'):
            with self.subTest(response=response),patch.object(client,'request_claims',return_value=(response,{})):
                with self.assertRaises(ValueError):
                    analysis.run_analysis(self.database,1,force=True,progress=lambda message:None)
            run=analysis.list_analyses(self.database,1)[0]
            self.assertEqual(run['estado'],'error')
            self.assertEqual(json.loads(run['respuesta_json']),response)
            self.assertFalse(self.rows('SELECT * FROM Afirmaciones'))

    def test_decoder_rejects_duplicate_object_keys_and_non_json_constants(self):
        for text in ('{"afirmaciones":[],"afirmaciones":[]}','{"afirmaciones":NaN}',
                     '{"afirmaciones":[{"id":"A1","id":"A2"}]}'):
            envelope={'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':text}]}}]}
            with self.subTest(text=text),patch.object(client,'urlopen',return_value=io.BytesIO(json.dumps(envelope).encode())):
                with self.assertRaises(client.AIError) as caught:
                    client.request_claims(self.context,analysis.INSTRUCTIONS,analysis.CLAIMS_SCHEMA,client.DEFAULT_MODEL)
            self.assertEqual(caught.exception.metadata['respuesta_texto_no_valida'],text)

    def test_snapshot_change_cancels_import_and_preserves_usage(self):
        def changed_response(*args):
            with closing(open_database(self.database)) as connection,connection:
                connection.execute('UPDATE Bloques SET pagina=pagina+1 WHERE bloque_id=?',(self.candidate,))
            return self.response,{'uso':{'promptTokenCount':1000,'candidatesTokenCount':200,'totalTokenCount':1200}}
        with patch.object(client,'request_claims',side_effect=changed_response),self.assertRaisesRegex(ValueError,'cambiaron'):
            analysis.run_analysis(self.database,1,progress=lambda message:None)
        run=analysis.list_analyses(self.database,1)[0]
        self.assertEqual(run['estado'],'error')
        self.assertFalse(self.rows('SELECT * FROM Afirmaciones'))
        self.assertEqual(analysis._account_for_run(run)['tokens']['total'],1200)

    def test_usefulness_and_relevance_reviews_do_not_change_original_output_or_verify_claims(self):
        (identifier,_),_=self.run_fake()
        original=analysis.list_analyses(self.database,1)[0]
        analysis.review_initial_claim(self.database,identifier,'A1',usefulness='util',block_id=self.candidate,relevance='pertinente')
        self.assertEqual(self.rows('SELECT utilidad FROM Afirmaciones')[0]['utilidad'],'util')
        self.assertEqual(self.rows('SELECT pertinencia FROM BloquesCandidatosAfirmacion')[0]['pertinencia'],'pertinente')

        identifier=analysis.list_analyses(self.database,1)[0]['analisis_id']
        for choice in (str(identifier),f'ID{identifier}',f'ID {identifier}'):
            with self.subTest(choice=choice),patch.object(client,'request_claims') as send,patch(
                    'ui.database_viewer._print_paginated',return_value=True) as display,patch(
                    'builtins.input',side_effect=['1',choice,'0','0']):
                analysis.show_ai_menu(self.database)
            send.assert_not_called()
            display.assert_called_once()
            self.assertIn(self.response['afirmaciones'][0]['afirmacion'],display.call_args.args[0])
        self.assertEqual(analysis.list_analyses(self.database,1)[0]['respuesta_json'],original['respuesta_json'])
        with self.assertRaises(ValueError):
            analysis.review_initial_claim(self.database,identifier,'A1',usefulness='no_util',block_id=999999,relevance='pertinente')
        self.assertEqual(self.rows('SELECT utilidad FROM Afirmaciones')[0]['utilidad'],'util')

    def test_candidate_foreign_keys_prevent_linking_other_structures(self):
        self.run_fake()
        claim=self.rows('SELECT * FROM Afirmaciones')[0]
        with closing(open_database(self.database)) as connection:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute('INSERT INTO BloquesCandidatosAfirmacion VALUES (?,?,?,?)',
                                   (claim['afirmacion_id'],claim['estructura_id']+100,self.candidate,'pendiente'))

    def test_cached_phase1_ids_and_reviews_are_stable_but_new_attempts_have_global_unique_ids(self):
        (identifier,_),_=self.run_fake()
        first=self.rows('SELECT * FROM Afirmaciones')[0]
        analysis.review_initial_claim(self.database,identifier,'A1',usefulness='util')
        with patch.dict(os.environ,{'GEMINI_API_KEY':''}),patch.object(client,'request_claims') as send:
            self.assertEqual(analysis.run_analysis(self.database,1,progress=lambda message:None),(identifier,False))
        send.assert_not_called()
        self.assertEqual(self.rows('SELECT * FROM Afirmaciones')[0]['afirmacion_id'],first['afirmacion_id'])
        self.run_fake(force=True)
        self.assertEqual(len({c['afirmacion_id'] for c in self.rows('SELECT * FROM Afirmaciones')}),2)

    def test_deleting_initial_analysis_and_project_removes_candidates_with_backups(self):
        (identifier,_),_=self.run_fake()
        summary=analysis.analysis_deletion_summary(self.database,1,identifier)
        self.assertEqual(summary['registros']['Afirmaciones'],1)
        result=analysis.delete_analyses(self.database,1,identifier,expected=summary)
        self.assertFalse(self.rows('SELECT * FROM BloquesCandidatosAfirmacion'))
        with closing(sqlite3.connect(Path(result['respaldo'])/'database.db')) as backup:
            self.assertEqual(backup.execute('SELECT COUNT(*) FROM Afirmaciones').fetchone()[0],1)
        self.run_fake()
        self.assertEqual(get_project_summary(self.database,1)['registros']['BloquesCandidatosAfirmacion'],1)
        delete_project(self.database,1)
        self.assertFalse(self.rows('SELECT * FROM Afirmaciones'))
        self.assertFalse(self.rows('PRAGMA foreign_key_check'))

    def test_phase1_menu_can_show_original_json_and_record_both_reviews_without_more_calls(self):
        self.run_fake()
        choices=['1','n','j','','v','A1','1','b','A1',str(self.candidate),'1','0','0']
        with patch.object(client,'request_claims',return_value=(self.response,{})) as send,patch(
                'ui.database_viewer._print_paginated',return_value=True) as display,patch('builtins.input',side_effect=choices):
            analysis.show_ai_menu(self.database)
        send.assert_not_called()
        self.assertTrue(any('"fragmento_original"' in call.args[0] for call in display.call_args_list))
        self.assertEqual(self.rows('SELECT utilidad FROM Afirmaciones')[0]['utilidad'],'util')
        self.assertEqual(self.rows('SELECT pertinencia FROM BloquesCandidatosAfirmacion')[0]['pertinencia'],'pertinente')

    def test_phase1_interrupt_closes_the_attempt_without_claims_or_zero_cost_assumption(self):
        with patch.object(client,'request_claims',side_effect=KeyboardInterrupt()),self.assertRaises(KeyboardInterrupt):
            analysis.run_analysis(self.database,1,progress=lambda message:None)
        run=analysis.list_analyses(self.database,1)[0]
        self.assertEqual(run['estado'],'error')
        self.assertIsNone(analysis._account_for_run(run)['costo_estimado']['total'])


if __name__=='__main__':
    unittest.main()
