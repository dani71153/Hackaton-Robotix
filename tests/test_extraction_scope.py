"""Alcance combinable, solicitudes por bloque y consolidación con procedencias."""

from contextlib import closing,redirect_stdout
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import initialize
from ia_integration import analysis,client
from services.project_service import delete_project
from services.structure_service import generate_for_paper
from storage.repository import open_database
from test_structure import source_payload
from verification_fixtures import with_logic


class ExtractionScopeTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name); self.database=self.root/'database.db'
        self.output=io.StringIO(); output=redirect_stdout(self.output)
        output.__enter__(); self.addCleanup(output.__exit__,None,None,None)
        env=patch.dict(os.environ,{'GEMINI_API_KEY':'test-not-real','GEMINI_MODEL':client.DEFAULT_MODEL,'GEMINI_TIMEOUT_SECONDS':'300'})
        env.start(); self.addCleanup(env.stop)
        with patch.object(initialize,'DATABASE_PATH',self.database):
            initialize.initialize_database()
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("INSERT INTO Proyectos(nombre,ruta) VALUES ('Project',?)",(str(self.root),))
            connection.execute("INSERT INTO Papers(project_id,archivo,ruta,contenido) VALUES (1,'paper.pdf',?,?)",
                               (str(self.root/'paper.pdf'),json.dumps(source_payload())))
        generate_for_paper(self.database,1)
        self.blocks=self.rows("SELECT * FROM Bloques WHERE pagina=2 AND tipo='parrafo' ORDER BY orden")[-2:]
        self.config={'selecciones':['manual'],'bloques_manuales':[b['bloque_id'] for b in self.blocks]}
        self.context=analysis.prepare_extraction_context(self.database,1,self.config)

    def rows(self,sql,parameters=()):
        with closing(open_database(self.database)) as connection:
            return [dict(row) for row in connection.execute(sql,parameters)]

    def response(self,context,text='Resultado 001 ± 2.7 en la muestra.'):
        return {'afirmaciones':[{'id':'A1','afirmacion':text,'fragmento_original':context['bloques'][0]['texto'],
                                'bloques_relacionados':[context['bloques'][0]['bloque_id']]}]}

    def run_fake(self,respond=None,**options):
        def send(context,*args):
            result=respond(context) if respond else self.response(context)
            return result,{'uso':{'promptTokenCount':1000,'candidatesTokenCount':100,'totalTokenCount':1100}}
        with patch.object(client,'request_claims',side_effect=send) as network:
            result=analysis.run_analysis(self.database,1,configuration=self.config,progress=lambda message:None,**options)
        return result,network

    def test_default_first_page_and_overlapping_scopes_deduplicate_blocks_in_document_order(self):
        default=analysis.prepare_extraction_context(self.database,1)
        self.assertEqual(default['configuracion']['selecciones'],['primera_pagina'])
        self.assertTrue(all(b['pagina']==1 for b in default['bloques_seleccionados']))
        combined=analysis.prepare_extraction_context(self.database,1,{'selecciones':['abstract','primera_pagina','abstract','manual'],
            'bloques_manuales':[default['bloques_seleccionados'][0]['bloque_id']]*2})
        ids=[b['bloque_id'] for b in combined['bloques_seleccionados']]
        self.assertEqual(len(ids),len(set(ids)))
        self.assertEqual(ids,[b['bloque_id'] for b in default['bloques_seleccionados']])
        self.assertEqual([b['orden'] for b in combined['bloques_seleccionados']],sorted(b['orden'] for b in combined['bloques_seleccionados']))

    def test_results_discussion_conclusions_full_document_and_subsections(self):
        for key in ('abstract','resultados','discusion','conclusiones','documento_completo'):
            with self.subTest(scope=key):
                context=analysis.prepare_extraction_context(self.database,1,{'selecciones':[key],'bloques_manuales':[]})
                self.assertTrue(context['bloques_seleccionados'])
        with closing(open_database(self.database)) as connection,connection:
            result=connection.execute("SELECT seccion_id FROM Secciones WHERE categoria='resultados' ORDER BY orden DESC LIMIT 1").fetchone()[0]
            child=connection.execute("SELECT seccion_id FROM Secciones WHERE titulo_original='Study Sample'").fetchone()[0]
            connection.execute('UPDATE Secciones SET padre_id=? WHERE seccion_id=?',(result,child))
            expected={r[0] for r in connection.execute('SELECT bloque_id FROM Bloques WHERE seccion_id=?',(child,))}
        context=analysis.prepare_extraction_context(self.database,1,{'selecciones':['resultados'],'bloques_manuales':[]})
        self.assertTrue(expected <= {b['bloque_id'] for b in context['bloques_seleccionados']})

    def test_unknown_missing_manual_or_foreign_block_configuration_is_rejected_before_requests(self):
        configurations=[{'selecciones':['unknown'],'bloques_manuales':[]},{'selecciones':['manual'],'bloques_manuales':[999999]},
            {'selecciones':['manual'],'bloques_manuales':[]},{'selecciones':[],'bloques_manuales':[]},
            {'selecciones':['primera_pagina'],'bloques_manuales':[self.blocks[0]['bloque_id']]},
            {'selecciones':['manual'],'bloques_manuales':[True]}]
        for config in configurations:
            with self.subTest(config=config),patch.object(client,'request_claims') as send,self.assertRaises(ValueError):
                analysis.run_analysis(self.database,1,configuration=config)
            send.assert_not_called()
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("UPDATE Secciones SET categoria='otra'")
        with self.assertRaisesRegex(ValueError,'no está identificado'):
            analysis.prepare_extraction_context(self.database,1,{'selecciones':['resultados'],'bloques_manuales':[]})

    def test_empty_blocks_remain_in_index_but_are_not_sent(self):
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("UPDATE Bloques SET texto='' WHERE bloque_id=?",(self.blocks[0]['bloque_id'],))
        context=analysis.prepare_extraction_context(self.database,1,self.config)
        self.assertEqual(context['bloques_sin_texto'],[self.blocks[0]['bloque_id']])
        self.assertEqual(len(context['bloques_seleccionados']),1)
        self.assertIn(self.blocks[0]['bloque_id'],[b['bloque_id'] for b in context['indice_bloques']])

    def test_selected_content_is_sent_together_with_one_index_and_no_pdf_is_opened(self):
        with closing(open_database(self.database)) as connection,connection:
            connection.execute('UPDATE Bloques SET texto=? WHERE bloque_id=?',('SECOND_BLOCK_SECRET',self.blocks[1]['bloque_id']))
        with patch('pymupdf.open',side_effect=AssertionError('No PDF')):
            (identifier,created),send=self.run_fake()
        self.assertTrue(created); send.assert_called_once()
        sent=send.call_args.args[0]
        self.assertIn('SECOND_BLOCK_SECRET',json.dumps(sent))
        self.assertEqual([block['bloque_id'] for block in sent['bloques']],[b['bloque_id'] for b in self.blocks])
        self.assertNotIn('bloques_seleccionados',sent)
        self.assertEqual(len(sent['indice_bloques']),len(self.rows('SELECT bloque_id FROM Bloques')))
        self.assertEqual(send.call_args.args[2],analysis.CLAIMS_SCHEMA)
        self.assertEqual(send.call_args.args[1],analysis.EXTRACTION_INSTRUCTIONS)
        self.assertEqual(len(self.rows('SELECT * FROM SolicitudesExtraccionIA')),1)

    def test_duplicate_claims_are_grouped_and_every_raw_source_and_candidate_is_preserved(self):
        def duplicate(context):
            result=self.response(context)
            other=deepcopy(result['afirmaciones'][0]); other['id']='A2'
            other['afirmacion']=' RESULTADO 001 ± 2.7 EN LA MUESTRA. '
            other['bloques_relacionados']=[context['bloques'][1]['bloque_id']]
            result['afirmaciones'].append(other)
            return result
        (identifier,_),send=self.run_fake(duplicate)
        send.assert_called_once()
        self.assertEqual(len(self.rows('SELECT * FROM Afirmaciones')),1)
        self.assertEqual(len(self.rows('SELECT * FROM OrigenesAfirmacion')),4)
        self.assertEqual(len(self.rows('SELECT * FROM BloquesCandidatosAfirmacion')),2)
        for source in self.rows('SELECT * FROM OrigenesAfirmacion'):
            text=self.rows('SELECT texto FROM Bloques WHERE bloque_id=?',(source['bloque_id'],))[0]['texto']
            self.assertEqual(text[source['inicio_caracter']:source['fin_caracter']],source['fragmento_original'])
        parent=self.rows('SELECT * FROM AnalisisSemanticos')[0]
        self.assertEqual(parent['estado'],'completado')
        self.assertEqual(len(json.loads(parent['respuesta_json'])['afirmaciones']),1)
        request=self.rows('SELECT * FROM SolicitudesExtraccionIA')[0]
        self.assertEqual([r['id'] for r in json.loads(request['respuesta_json'])['afirmaciones']],['A1','A2'])
        self.assertEqual(json.loads(request['metadatos_json'])['consolidacion']['duplicadas'],1)
        self.assertTrue(all(r['respuesta_json']=='{}' for r in self.rows('SELECT * FROM ExtraccionesBloqueIA')))
        self.assertIn('CONSOLIDADAS',analysis._analysis_text(self.database,identifier))

    def test_different_numbers_negation_and_wording_are_kept_separate(self):
        def distinct(context):
            result=self.response(context,'No se observó efecto 001.')
            other=deepcopy(result['afirmaciones'][0]); other.update(id='A2',afirmacion='Se observó efecto 1.')
            result['afirmaciones'].append(other)
            return result
        self.run_fake(distinct)
        self.assertEqual(len(self.rows('SELECT * FROM Afirmaciones')),2)

    def test_extraction_and_verification_coverage_are_independent_and_origins_can_be_on_page_two(self):
        (identifier,_),_=self.run_fake()
        coverage=analysis.extraction_coverage(self.database,identifier)
        self.assertEqual(coverage['cobertura_seleccion'],100)
        self.assertEqual(analysis.verification_coverage(self.database,identifier)['evaluadas'],0)
        claim=self.rows('SELECT * FROM Afirmaciones')[0]
        context=analysis.prepare_verification_context(self.database,claim['afirmacion_id'])
        self.assertEqual(context['origen_fragmento']['pagina'],2)
        self.assertEqual(len(context['fuentes_originales']),2)
        response={'afirmacion_id':claim['afirmacion_id'],'veredicto':'Cannot be assessed','justificacion':'Solo se dispone del enunciado original.',
            'bloques_consultados':[self.blocks[0]['bloque_id']],
            'evidencias':[{'bloque_id':self.blocks[0]['bloque_id'],'fragmento_original':self.blocks[0]['texto']}],
            'limitaciones':['Texto seleccionado.'],'informacion_faltante':[]}
        response=with_logic(response)
        response['evidencias'][0]['clasificacion']='Restatement'
        with patch.object(client,'request_claims',return_value=(response,{})):
            result,_=analysis.run_verification(self.database,claim['afirmacion_id'],progress=lambda message:None)
        self.assertEqual(analysis.extraction_coverage(self.database,identifier)['completados'],2)
        self.assertEqual(analysis.verification_coverage(self.database,identifier)['revisados'],1)
        self.assertEqual(analysis.verification_coverage(self.database,identifier)['resueltas'],0)
        self.assertIn('página 2',analysis._verification_text(self.database,result,claim['afirmacion_id']))

    def test_cache_is_free_and_new_configuration_or_force_keep_old_claims_and_sources(self):
        (identifier,_),_=self.run_fake()
        claim=self.rows('SELECT * FROM Afirmaciones')[0]
        analysis.review_initial_claim(self.database,identifier,'A1',usefulness='util')
        with patch.dict(os.environ,{'GEMINI_API_KEY':''}),patch.object(client,'request_claims') as send:
            self.assertEqual(analysis.run_analysis(self.database,1,configuration=self.config,progress=lambda m:None),(identifier,False))
        send.assert_not_called()
        self.run_fake(force=True)
        self.assertEqual(len(self.rows('SELECT * FROM AnalisisSemanticos')),2)
        self.assertEqual(self.rows('SELECT utilidad FROM Afirmaciones WHERE afirmacion_id=?',(claim['afirmacion_id'],))[0]['utilidad'],'util')
        self.assertEqual(len(self.rows('SELECT * FROM OrigenesAfirmacion WHERE afirmacion_id=?',(claim['afirmacion_id'],))),2)

    def test_independent_results_sharing_one_literal_passage_keep_distinct_claims_and_provenance(self):
        passage=('Model 1: effect 1.12 (95% CI 1.07-1.17; P=0.01). '
                 'Model 2: effect 1.12 (95% CI 1.07-1.17; P=0.01). '
                 'Endpoint B showed no significant difference (P=0.49).')
        with closing(open_database(self.database)) as connection,connection:
            connection.execute('UPDATE Bloques SET texto=? WHERE bloque_id=?',(passage,self.blocks[0]['bloque_id']))
        statements=['En el modelo 1, el efecto fue 1.12 (IC 95% 1.07-1.17; P=0.01).',
                    'En el modelo 2, el efecto fue 1.12 (IC 95% 1.07-1.17; P=0.01).',
                    'El desenlace B no presentó diferencia significativa (P=0.49).']
        def response(context):
            return {'afirmaciones':[{'id':f'A{i}','afirmacion':text,'fragmento_original':passage,
                'bloques_relacionados':[]} for i,text in enumerate(statements,1)]}
        (identifier,_),send=self.run_fake(response)
        send.assert_called_once()
        claims=self.rows('SELECT * FROM Afirmaciones WHERE analisis_id=? ORDER BY numero',(identifier,))
        self.assertEqual([c['afirmacion'] for c in claims],statements)
        self.assertEqual(len({c['afirmacion_id'] for c in claims}),3)
        sources=self.rows('SELECT * FROM OrigenesAfirmacion ORDER BY origen_id')
        self.assertEqual(len(sources),3)
        self.assertTrue(all(s['bloque_id']==self.blocks[0]['bloque_id'] and s['fragmento_original']==passage for s in sources))
        for claim in claims:
            context=analysis.prepare_verification_context(self.database,claim['afirmacion_id'])
            self.assertEqual(context['fragmento_original'],passage)
            self.assertEqual(len(context['fuentes_originales']),1)
        run=self.rows('SELECT * FROM AnalisisSemanticos WHERE analisis_id=?',(identifier,))[0]
        self.assertEqual(json.loads(run['incidencias_json']),[])
        self.assertIn('Model 2',analysis._analysis_text(self.database,identifier))

    def test_new_extraction_criterion_keeps_old_analysis_and_its_verification_current(self):
        with patch.object(analysis,'EXTRACTION_PROMPT_VERSION','fase1.lotes.1'),patch.object(
                analysis,'EXTRACTION_INSTRUCTIONS','Previous main-claim selection instructions.'):
            (old_id,_),_=self.run_fake()
        old_run=self.rows('SELECT * FROM AnalisisSemanticos WHERE analisis_id=?',(old_id,))[0]
        claim=self.rows('SELECT * FROM Afirmaciones WHERE analisis_id=?',(old_id,))[0]
        context=analysis.prepare_verification_context(self.database,claim['afirmacion_id'])
        verdict=with_logic({'afirmacion_id':claim['afirmacion_id'],'veredicto':'Cannot be assessed',
            'justificacion':'No se dispone de evidencia independiente.','bloques_consultados':[],
            'evidencias':[],'limitaciones':['Evidencia pendiente.'],'informacion_faltante':[]})
        with patch.object(client,'request_claims',return_value=(verdict,{})):
            verification_id,_=analysis.run_verification(self.database,claim['afirmacion_id'],progress=lambda m:None)
        before=self.rows('SELECT * FROM VerificacionesAfirmacion WHERE verificacion_id=?',(verification_id,))[0]
        current=analysis.prepare_extraction_context(self.database,1,self.config)
        with closing(open_database(self.database)) as connection:
            self.assertIsNone(analysis._find_extraction(connection,current,client.DEFAULT_MODEL))
        (new_id,created),send=self.run_fake()
        self.assertTrue(created); self.assertNotEqual(new_id,old_id); send.assert_called_once()
        self.assertEqual(self.rows('SELECT * FROM AnalisisSemanticos WHERE analisis_id=?',(old_id,))[0],old_run)
        self.assertEqual(self.rows('SELECT * FROM VerificacionesAfirmacion WHERE verificacion_id=?',(verification_id,))[0],before)
        self.assertEqual(analysis.prepare_verification_context(self.database,claim['afirmacion_id']),context)
        self.assertIn(claim['afirmacion_id'],analysis.verification_coverage(self.database,old_id)['ultimas'])
        self.assertIn(claim['afirmacion'],analysis._analysis_text(self.database,old_id))

    def test_new_criterion_reuses_its_own_cache_without_losing_multiple_results(self):
        def response(context):
            quote=context['bloques'][0]['texto']
            return {'afirmaciones':[{'id':'A1','afirmacion':'El modelo A mostró asociación.',
                'fragmento_original':quote,'bloques_relacionados':[]},
                {'id':'A2','afirmacion':'El modelo B no mostró asociación significativa.',
                 'fragmento_original':quote,'bloques_relacionados':[]}]}
        (identifier,_),_=self.run_fake(response)
        previous=self.rows('SELECT * FROM Afirmaciones WHERE analisis_id=? ORDER BY numero',(identifier,))
        with patch.dict(os.environ,{'GEMINI_API_KEY':''}),patch.object(client,'request_claims') as send:
            result=analysis.run_analysis(self.database,1,configuration=self.config,progress=lambda m:None)
        send.assert_not_called()
        self.assertEqual(result,(identifier,False))
        self.assertEqual(self.rows('SELECT * FROM Afirmaciones WHERE analisis_id=? ORDER BY numero',(identifier,)),previous)

    def test_sequence_stops_at_error_and_resumes_only_unfinished_batches_without_double_counting_usage(self):
        full=analysis._extraction_batch_context(self.context,self.context['bloques_seleccionados'])
        limit=len(analysis._json(full))-1
        calls=[]
        def fail_second(context,*args):
            calls.append(context['bloques'][0]['bloque_id'])
            if len(calls)==2:
                raise client.AIError('Simulated timeout')
            return self.response(context),{'uso':{'totalTokenCount':100}}
        with patch.object(client,'MAX_INPUT_CHARACTERS',limit):
            with patch.object(client,'request_claims',side_effect=fail_second),self.assertRaises(client.AIError):
                analysis.run_analysis(self.database,1,configuration=self.config,progress=lambda message:None)
            identifier=self.rows('SELECT analisis_id FROM AnalisisSemanticos')[0]['analisis_id']
            self.assertEqual(analysis.extraction_coverage(self.database,identifier)['completados'],1)
            (resumed,_),send=self.run_fake()
            self.assertEqual(resumed,identifier); send.assert_called_once()
            self.assertEqual(send.call_args.args[0]['bloques'][0]['bloque_id'],self.blocks[1]['bloque_id'])
        self.assertEqual(analysis.extraction_coverage(self.database,identifier)['completados'],2)
        self.assertEqual(len(self.rows('SELECT * FROM SolicitudesExtraccionIA')),3)
        with closing(open_database(self.database)) as connection:
            self.assertEqual(len(analysis._usage_entries(connection)),3)
        self.assertEqual(len(self.rows('SELECT * FROM Afirmaciones')),1)

    def test_partial_json_keeps_rejected_proposals_and_does_not_claim_full_extraction_coverage(self):
        def partial(context):
            response=self.response(context)
            response['afirmaciones'].append({'id':'A2','afirmacion':'Invalid citation','fragmento_original':'Invented quote','bloques_relacionados':[]})
            return response
        (identifier,_),_=self.run_fake(partial)
        self.assertEqual(analysis.extraction_coverage(self.database,identifier)['completados'],0)
        self.assertEqual(analysis.extraction_coverage(self.database,identifier)['parciales'],2)
        self.assertEqual(len(self.rows('SELECT * FROM Afirmaciones')),1)
        self.run_fake()
        self.assertEqual(analysis.extraction_coverage(self.database,identifier)['completados'],2)
        self.assertEqual(len(self.rows('SELECT * FROM OrigenesAfirmacion')),4)

    def test_source_change_during_call_rejects_import_and_blocks_further_calls(self):
        def change(context,*args):
            with closing(open_database(self.database)) as connection,connection:
                connection.execute('UPDATE Bloques SET texto=? WHERE bloque_id=?',('Changed.',context['bloques'][0]['bloque_id']))
            return self.response(context),{}
        with patch.object(client,'request_claims',side_effect=change) as send,self.assertRaisesRegex(ValueError,'cambiaron'):
            analysis.run_analysis(self.database,1,configuration=self.config,progress=lambda message:None)
        send.assert_called_once()
        self.assertFalse(self.rows('SELECT * FROM Afirmaciones'))
        self.assertFalse(self.rows('SELECT * FROM OrigenesAfirmacion'))

    def test_no_key_or_oversized_block_never_creates_paid_attempt(self):
        with patch.dict(os.environ,{'GEMINI_API_KEY':''}),patch.object(client,'request_claims') as send,self.assertRaises(ValueError):
            analysis.run_analysis(self.database,1,configuration=self.config)
        send.assert_not_called()
        with patch.object(client,'MAX_INPUT_CHARACTERS',10),patch.object(client,'request_claims') as send,self.assertRaises(ValueError):
            analysis.run_analysis(self.database,1,configuration=self.config)
        send.assert_not_called()
        self.assertFalse(self.rows('SELECT * FROM AnalisisSemanticos'))

    def test_active_lock_prevents_duplicate_generation_and_recovery(self):
        def pending(context,*args):
            self.assertFalse(analysis.recover_interrupted_analyses(self.database,1))
            with self.assertRaises(ValueError):
                analysis.run_analysis(self.database,1,configuration=self.config,force=True,progress=lambda message:None)
            return self.response(context),{}
        with patch.object(client,'request_claims',side_effect=pending) as send:
            analysis.run_analysis(self.database,1,configuration=self.config,progress=lambda message:None)
        send.assert_called_once()

    def test_hard_exit_is_recovered_and_preserves_unknown_cost_before_manual_resume(self):
        script='''import json,os,sys
from ia_integration import analysis,client
client.request_claims=lambda *args: os._exit(0)
analysis.run_analysis(sys.argv[1],1,configuration=json.loads(sys.argv[2]),progress=lambda message:None)
'''
        subprocess.run([sys.executable,'-B','-X','utf8','-c',script,str(self.database),json.dumps(self.config)],
            cwd=Path(__file__).resolve().parents[1],capture_output=True,check=True,timeout=15)
        self.assertEqual(self.rows('SELECT estado FROM AnalisisSemanticos')[0]['estado'],'en_proceso')
        with patch.object(client,'request_claims') as send:
            self.assertEqual(len(analysis.recover_interrupted_analyses(self.database,1)),1)
        send.assert_not_called()
        steps=self.rows('SELECT * FROM ExtraccionesBloqueIA ORDER BY extraccion_ia_id')
        self.assertEqual(steps[0]['estado'],'error')
        self.assertIsNone(analysis._account_for_run(steps[0])['costo_estimado']['total'])
        self.run_fake()
        self.assertEqual(self.rows('SELECT estado FROM AnalisisSemanticos')[0]['estado'],'completado')

    def test_analysis_deletion_and_project_deletion_preserve_all_origins_and_attempts_in_backup(self):
        (identifier,_),_=self.run_fake()
        summary=analysis.analysis_deletion_summary(self.database,1,identifier)
        self.assertEqual(summary['registros']['OrigenesAfirmacion'],2)
        result=analysis.delete_analyses(self.database,1,identifier,expected=summary)
        with closing(sqlite3.connect(Path(result['respaldo'])/'database.db')) as connection:
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM OrigenesAfirmacion').fetchone()[0],2)
        self.assertFalse(self.rows('SELECT * FROM ExtraccionesBloqueIA'))
        self.run_fake()
        delete_project(self.database,1)
        self.assertFalse(self.rows('SELECT * FROM OrigenesAfirmacion'))
        self.assertFalse(self.rows('PRAGMA foreign_key_check'))

    def test_foreign_block_cannot_be_attached_to_another_request_origin(self):
        self.run_fake()
        with closing(open_database(self.database)) as connection,self.assertRaises(sqlite3.IntegrityError):
            connection.execute('UPDATE OrigenesAfirmacion SET bloque_id=? WHERE bloque_id=?',
                (self.blocks[1]['bloque_id'],self.blocks[0]['bloque_id']))

    def test_menu_configuration_manual_ids_and_default_cancellation_do_not_generate(self):
        with patch('builtins.input',side_effect=['l','b',str(self.blocks[0]['bloque_id']),'g']):
            config=analysis._configure_extraction_scope(self.database,1,{'selecciones':['primera_pagina'],'bloques_manuales':[]})
        self.assertEqual(config,{'selecciones':['manual'],'bloques_manuales':[self.blocks[0]['bloque_id']]})
        with patch('builtins.input',side_effect=['1','a','l','b',str(self.blocks[0]['bloque_id']),'g','n','n','0']),patch.object(client,'request_claims') as send:
            analysis.show_ai_menu(self.database)
        send.assert_not_called()
        self.assertIn('1 solicitudes pendientes',self.output.getvalue())

    def test_menu_executes_configured_block_preserves_json_tracking_and_manual_reviews(self):
        block=self.blocks[0]['bloque_id']
        choices=['1','a','l','b',str(block),'g','n','s','j','','x','1','','0','v','A1','1','b','A1',str(block),'1','0','0']
        with patch('builtins.input',side_effect=choices),patch('ui.database_viewer._print_paginated',return_value=True) as display,patch.object(
                client,'request_claims',side_effect=lambda ctx,*args:(self.response(ctx),{})) as send:
            analysis.show_ai_menu(self.database)
        send.assert_called_once()
        self.assertEqual(send.call_args.args[0]['bloques'][0]['bloque_id'],block)
        self.assertEqual(self.rows('SELECT utilidad FROM Afirmaciones')[0]['utilidad'],'util')
        self.assertEqual(self.rows('SELECT pertinencia FROM BloquesCandidatosAfirmacion')[0]['pertinencia'],'pertinente')
        self.assertTrue(any('JSON consolidado' in call.kwargs.get('heading','') for call in display.call_args_list))
        self.assertTrue(any('intento 1' in call.kwargs.get('heading','') for call in display.call_args_list))

    def test_menu_can_configure_results_when_first_page_has_no_readable_blocks(self):
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("UPDATE Bloques SET texto='' WHERE pagina=1")
        with patch('builtins.input',side_effect=['1','a','l','3','g','n','n','0']),patch.object(client,'request_claims') as send:
            analysis.show_ai_menu(self.database)
        send.assert_not_called()
        self.assertIn('Resultados',self.output.getvalue())

    def test_parts_can_be_marked_individually_without_choosing_block_ids(self):
        current={'selecciones':['primera_pagina'],'bloques_manuales':[]}
        with patch('builtins.input',side_effect=['2','3','4','5','g']),patch.object(analysis,'_show_scope_index') as index,patch.object(client,'urlopen') as network:
            chosen=analysis._configure_extraction_scope(self.database,1,current)
        self.assertEqual(chosen['selecciones'],['primera_pagina','abstract','resultados','discusion','conclusiones'])
        self.assertEqual(chosen['bloques_manuales'],[])
        index.assert_not_called(); network.assert_not_called()
        self.assertIn('[x]',self.output.getvalue())
        self.assertIn('SELECCIÓN ACTUAL',self.output.getvalue())

    def test_all_main_parts_shortcut_keeps_full_document_as_separate_option(self):
        with patch('builtins.input',side_effect=['t','g']):
            chosen=analysis._configure_extraction_scope(self.database,1,{'selecciones':['primera_pagina'],'bloques_manuales':[]})
        self.assertEqual(chosen['selecciones'],list(analysis.SCOPE_OPTIONS)[:5])
        self.assertNotIn('documento_completo',chosen['selecciones'])
        context=analysis.prepare_extraction_context(self.database,1,chosen)
        identifiers=[b['bloque_id'] for b in context['bloques_seleccionados']]
        self.assertEqual(len(identifiers),len(set(identifiers)))

    def test_comma_list_marks_parts_and_single_number_unmarks_an_existing_part(self):
        with patch('builtins.input',side_effect=['1,2,3,4,5','2','g']):
            chosen=analysis._configure_extraction_scope(self.database,1,{'selecciones':['primera_pagina'],'bloques_manuales':[]})
        self.assertEqual(chosen['selecciones'],['primera_pagina','resultados','discusion','conclusiones'])

    def test_cancel_keeps_prior_configuration_and_empty_selection_can_be_corrected(self):
        before=deepcopy(self.config)
        with patch('builtins.input',side_effect=['t','0']):
            chosen=analysis._configure_extraction_scope(self.database,1,self.config)
        self.assertEqual(chosen,before); self.assertEqual(self.config,before)
        with patch('builtins.input',side_effect=['l','g','2','g']):
            chosen=analysis._configure_extraction_scope(self.database,1,{'selecciones':['primera_pagina'],'bloques_manuales':[]})
        self.assertEqual(chosen,{'selecciones':['abstract'],'bloques_manuales':[]})
        self.assertIn('Marca al menos una parte',self.output.getvalue())

    def test_unavailable_parts_are_not_added_and_shortcut_only_marks_available_parts(self):
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("UPDATE Secciones SET categoria='otra' WHERE categoria='conclusiones'")
        with patch('builtins.input',side_effect=['5','t','g']):
            chosen=analysis._configure_extraction_scope(self.database,1,{'selecciones':['primera_pagina'],'bloques_manuales':[]})
        self.assertEqual(chosen['selecciones'],['primera_pagina','abstract','resultados','discusion'])
        self.assertIn('No disponible en este documento',self.output.getvalue())

    def test_clear_then_choose_named_parts_and_enter_saves_without_blocks(self):
        with patch('builtins.input',side_effect=['l','3,4','']):
            chosen=analysis._configure_extraction_scope(self.database,1,{'selecciones':['primera_pagina'],'bloques_manuales':[]})
        self.assertEqual(chosen,{'selecciones':['resultados','discusion'],'bloques_manuales':[]})

    def test_context_changed_after_confirmation_does_not_start_or_send(self):
        with closing(open_database(self.database)) as connection,connection:
            connection.execute('UPDATE Bloques SET texto=texto||? WHERE bloque_id=?',(' changed',self.blocks[0]['bloque_id']))
        with patch.object(client,'request_claims') as send,self.assertRaisesRegex(ValueError,'confirmación'):
            analysis.run_analysis(self.database,1,configuration=self.config,expected_context=self.context)
        send.assert_not_called()
        self.assertFalse(self.rows('SELECT * FROM AnalisisSemanticos'))

    def test_invalid_root_preserves_paid_response_and_usage_without_claim_or_coverage(self):
        with patch.object(client,'request_claims',return_value=({'invalid':True},{'uso':{'totalTokenCount':1100}})),self.assertRaises(ValueError):
            analysis.run_analysis(self.database,1,configuration=self.config,progress=lambda message:None)
        step=self.rows("SELECT * FROM SolicitudesExtraccionIA WHERE estado='error'")[0]
        self.assertEqual(json.loads(step['respuesta_json']),{'invalid':True})
        self.assertEqual(analysis._account_for_run(step)['tokens']['total'],1100)
        self.assertEqual(analysis.extraction_coverage(self.database,step['analisis_id'])['completados'],0)
        self.assertFalse(self.rows('SELECT * FROM OrigenesAfirmacion'))

    def test_interrupt_after_response_keeps_usage_and_closes_both_locks(self):
        def interrupt(message):
            if message.startswith('Respuesta recibida'):
                raise KeyboardInterrupt()
        with patch.object(client,'request_claims',side_effect=lambda ctx,*args:(self.response(ctx),{'uso':{'totalTokenCount':1000}})),self.assertRaises(KeyboardInterrupt):
            analysis.run_analysis(self.database,1,configuration=self.config,progress=interrupt)
        step=self.rows("SELECT * FROM SolicitudesExtraccionIA WHERE estado='error'")[0]
        self.assertEqual(analysis._account_for_run(step)['tokens']['total'],1000)
        self.assertFalse(list(self.root.glob('runtime/ia/*.lock')))
        self.assertEqual(self.rows('SELECT estado FROM AnalisisSemanticos')[0]['estado'],'error')

    def test_deleting_analysis_during_response_does_not_recreate_parent_or_children(self):
        def deleted(ctx,*args):
            identifier=self.rows('SELECT analisis_id FROM AnalisisSemanticos')[0]['analisis_id']
            analysis.delete_analyses(self.database,1,identifier)
            return self.response(ctx),{}
        with patch.object(client,'request_claims',side_effect=deleted),self.assertRaisesRegex(ValueError,'ya no está disponible'):
            analysis.run_analysis(self.database,1,configuration=self.config,progress=lambda message:None)
        for table in ('AnalisisSemanticos','Afirmaciones','OrigenesAfirmacion','ExtraccionesBloqueIA'):
            self.assertFalse(self.rows(f'SELECT * FROM {table}'))

    def test_failed_origin_insert_rolls_back_claims_candidates_and_origins(self):
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("CREATE TRIGGER reject_origin BEFORE INSERT ON OrigenesAfirmacion BEGIN SELECT RAISE(ABORT,'Test'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.run_fake()
        for table in ('Afirmaciones','BloquesCandidatosAfirmacion','OrigenesAfirmacion'):
            self.assertFalse(self.rows(f'SELECT * FROM {table}'))
        self.assertEqual(self.rows("SELECT COUNT(*) AS n FROM SolicitudesExtraccionIA WHERE estado='error'")[0]['n'],1)

    def test_new_origin_invalidates_prior_verification_context_without_changing_the_old_response(self):
        def partial(context):
            result=self.response(context)
            result['afirmaciones'].append({'id':'A2','afirmacion':'Otra propuesta','fragmento_original':'No existe','bloques_relacionados':[]})
            return result
        (identifier,_),_=self.run_fake(partial)
        claim=self.rows('SELECT * FROM Afirmaciones')[0]
        before=analysis.prepare_verification_context(self.database,claim['afirmacion_id'])
        previous=self.rows('SELECT solicitud_extraccion_id,respuesta_json FROM SolicitudesExtraccionIA')
        self.run_fake()
        after=analysis.prepare_verification_context(self.database,claim['afirmacion_id'])
        self.assertNotEqual(analysis.verification_fingerprint(before),analysis.verification_fingerprint(after))
        self.assertEqual(len(after['fuentes_originales']),4)
        for row in previous:
            self.assertEqual(self.rows('SELECT respuesta_json FROM SolicitudesExtraccionIA WHERE solicitud_extraccion_id=?',
                (row['solicitud_extraccion_id'],))[0]['respuesta_json'],row['respuesta_json'])

    def test_source_from_another_analysis_of_same_structure_cannot_be_used_for_verification(self):
        self.run_fake(); self.run_fake(force=True)
        claims=self.rows('SELECT * FROM Afirmaciones ORDER BY analisis_id')
        source=self.rows('SELECT * FROM OrigenesAfirmacion WHERE afirmacion_id=?',(claims[0]['afirmacion_id'],))[0]
        with closing(open_database(self.database)) as connection,connection:
            connection.execute('UPDATE OrigenesAfirmacion SET afirmacion_id=? WHERE origen_id=?',
                               (claims[1]['afirmacion_id'],source['origen_id']))
        with self.assertRaisesRegex(ValueError,'análisis distintos'):
            analysis.prepare_verification_context(self.database,claims[1]['afirmacion_id'])

    def test_late_response_does_not_modify_a_new_analysis_that_reuses_the_deleted_integer_id(self):
        replacement=[]
        def replaced(ctx,*args):
            old=self.rows('SELECT * FROM AnalisisSemanticos')[0]
            analysis.delete_analyses(self.database,1,old['analisis_id'])
            with closing(open_database(self.database)) as connection,connection:
                connection.execute('''INSERT INTO AnalisisSemanticos
                    (analisis_id,solicitud_id,estructura_id,proveedor,modelo,version_prompt,huella_entrada,estado,entrada_json)
                    VALUES (?,'replacement-request',?,'gemini',?,'replacement','replacement','completado','{}')''',
                    (old['analisis_id'],ctx['estructura_id'],client.DEFAULT_MODEL))
            replacement.extend(self.rows('SELECT * FROM AnalisisSemanticos'))
            return self.response(ctx),{}
        with patch.object(client,'request_claims',side_effect=replaced),self.assertRaisesRegex(ValueError,'ya no está disponible'):
            analysis.run_analysis(self.database,1,configuration=self.config,progress=lambda message:None)
        self.assertEqual(self.rows('SELECT * FROM AnalisisSemanticos'),replacement)
        self.assertFalse(self.rows('SELECT * FROM ExtraccionesBloqueIA'))

    def test_959_blocks_are_sent_in_one_generation_with_one_usage_record(self):
        existing=self.rows('SELECT COUNT(*) AS n,MAX(orden) AS last FROM Bloques')[0]
        with closing(open_database(self.database)) as connection,connection:
            connection.executemany('''INSERT INTO Bloques
                (estructura_id,seccion_id,clave,tipo,texto,pagina,orden,origen,metadatos)
                VALUES (?,NULL,?,'parrafo',?,2,?,'fixture','{}')''',[
                    (self.context['estructura_id'],f'volume-{n}',f'Evidence sentence {n:04d}.',existing['last']+n+1)
                    for n in range(959-existing['n'])])
        config={'selecciones':['documento_completo'],'bloques_manuales':[]}
        context=analysis.prepare_extraction_context(self.database,1,config)
        self.assertEqual(len(context['bloques_seleccionados']),959)
        self.assertEqual(len(context['lotes']),1)
        body=analysis._extraction_batch_context(context,context['bloques_seleccionados'])
        estimate=client.preview_usage(body,analysis.EXTRACTION_INSTRUCTIONS,analysis.CLAIMS_SCHEMA,client.DEFAULT_MODEL)
        self.assertLess(estimate['tokens_entrada'],100000)
        def respond(ctx,*args):
            selected=ctx['bloques'][-1]
            return {'afirmaciones':[{'id':'A1','afirmacion':'Una afirmación principal de prueba.',
                'fragmento_original':selected['texto'],'bloques_relacionados':[selected['bloque_id']]}]}, {'uso':{'totalTokenCount':1100}}
        with patch.object(client,'request_claims',side_effect=respond) as send:
            identifier,_=analysis.run_analysis(self.database,1,configuration=config,progress=lambda message:None)
        send.assert_called_once()
        self.assertEqual(len(send.call_args.args[0]['bloques']),959)
        self.assertEqual(len(self.rows('SELECT * FROM SolicitudesExtraccionIA')),1)
        self.assertEqual(len(self.rows('SELECT * FROM ExtraccionesBloqueIA')),959)
        self.assertEqual(analysis.extraction_coverage(self.database,identifier)['completados'],959)
        with closing(open_database(self.database)) as connection:
            usage=analysis._usage_entries(connection)
        self.assertEqual(len(usage),1)
        self.assertEqual(analysis._account_for_run(usage[0])['tokens']['total'],1100)

    def test_batch_boundaries_measure_exact_json_and_only_split_above_limit(self):
        body=analysis._extraction_batch_context(self.context,self.context['bloques_seleccionados'])
        size=len(json.dumps(body,ensure_ascii=False,separators=(',',':')))
        with patch.object(client,'MAX_INPUT_CHARACTERS',size):
            context=analysis.prepare_extraction_context(self.database,1,self.config)
            self.assertEqual(len(context['lotes']),1)
            self.assertEqual(context['lotes'][0]['caracteres'],size)
        with patch.object(client,'MAX_INPUT_CHARACTERS',size-1):
            context=analysis.prepare_extraction_context(self.database,1,self.config)
            self.assertEqual(len(context['lotes']),2)
            ids=[]
            for batch in context['lotes']:
                payload=analysis._extraction_batch_context(context,analysis._batch_blocks(context,batch))
                actual=len(json.dumps(payload,ensure_ascii=False,separators=(',',':')))
                self.assertEqual(actual,batch['caracteres']); self.assertLessEqual(actual,size-1)
                self.assertEqual(payload['indice_bloques'],context['indice_bloques'])
                client._generation_body(payload,analysis.EXTRACTION_INSTRUCTIONS,analysis.CLAIMS_SCHEMA)
                ids.extend(batch['bloque_ids'])
            self.assertEqual(ids,[block['bloque_id'] for block in context['bloques_seleccionados']])

    def test_batch_quotes_must_belong_to_one_sent_block_and_not_to_index_or_joined_boundaries(self):
        body=analysis._extraction_batch_context(self.context,self.context['bloques_seleccionados'])
        for quote in ('Invented evidence',body['bloques'][0]['texto']+body['bloques'][1]['texto']):
            response=self.response(body); response['afirmaciones'][0]['fragmento_original']=quote
            accepted,issues=analysis.validate_claims(response,body)
            self.assertFalse(accepted); self.assertEqual(len(issues),1)
        response=self.response(body)
        accepted,issues=analysis.validate_claims(response,body)
        self.assertFalse(issues)
        self.assertEqual({source['bloque_id'] for source in accepted[0]['origenes']},set(self.config['bloques_manuales']))

    def test_request_deletion_failure_rolls_back_sources_tracking_and_response(self):
        (identifier,_),_=self.run_fake()
        tables=('AnalisisSemanticos','Afirmaciones','OrigenesAfirmacion','ExtraccionesBloqueIA','SolicitudesExtraccionIA')
        before={table:self.rows(f'SELECT * FROM {table}') for table in tables}
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("CREATE TRIGGER keep_request BEFORE DELETE ON SolicitudesExtraccionIA BEGIN SELECT RAISE(ABORT,'Test'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            analysis.delete_analyses(self.database,1,identifier)
        for table in tables:
            self.assertEqual(self.rows(f'SELECT * FROM {table}'),before[table])

    def test_source_tracking_cannot_point_to_a_request_from_another_analysis(self):
        self.run_fake(); self.run_fake(force=True)
        claim=self.rows('SELECT * FROM Afirmaciones ORDER BY analisis_id')[0]
        other=self.rows('SELECT * FROM SolicitudesExtraccionIA ORDER BY solicitud_extraccion_id DESC')[0]
        with closing(open_database(self.database)) as connection,connection:
            connection.execute('UPDATE ExtraccionesBloqueIA SET solicitud_extraccion_id=? WHERE analisis_id=?',
                               (other['solicitud_extraccion_id'],claim['analisis_id']))
        with self.assertRaisesRegex(ValueError,'solicitud original'):
            analysis.prepare_verification_context(self.database,claim['afirmacion_id'])

    def test_historical_per_block_responses_keep_reader_provenance_and_accounting(self):
        block=self.context['bloques_seleccionados'][0]
        context=deepcopy(self.context)
        context.update(modalidad='por_bloques',bloques_seleccionados=[block])
        context['configuracion']['bloques_manuales']=[block['bloque_id']]
        context.pop('lotes')
        context['contrato']['version']='fase1.bloques.1'
        response={'afirmaciones':[{'id':'A1','afirmacion':'Historical claim',
            'fragmento_original':block['texto'],'bloques_relacionados':[block['bloque_id']]}]}
        with closing(open_database(self.database)) as connection,connection:
            connection.execute('''INSERT INTO AnalisisSemanticos
                (analisis_id,solicitud_id,estructura_id,proveedor,modelo,version_prompt,huella_entrada,estado,entrada_json,respuesta_json)
                VALUES (1,?,?, 'gemini',?,'fase1.bloques.1','historical','completado',?,?)''',
                ('a'*32,context['estructura_id'],client.DEFAULT_MODEL,json.dumps(context),json.dumps(response)))
            connection.execute('''INSERT INTO ExtraccionesBloqueIA
                (extraccion_ia_id,analisis_id,estructura_id,bloque_id,pasada,solicitud_id,modelo,huella_entrada,estado,respuesta_json,metadatos_json)
                VALUES (1,1,?,?,1,?,?,'historical','completado',?,?)''',
                (context['estructura_id'],block['bloque_id'],'b'*32,client.DEFAULT_MODEL,json.dumps(response),json.dumps({'uso':{'totalTokenCount':100}})))
            connection.execute('''INSERT INTO Afirmaciones
                (afirmacion_id,analisis_id,estructura_id,id_respuesta,numero,afirmacion,fragmento_original,inicio_caracter,fin_caracter)
                VALUES (?,1,?,'A1',1,'Historical claim',?,0,?)''',('c'*32,context['estructura_id'],block['texto'],len(block['texto'])))
            connection.execute('''INSERT INTO OrigenesAfirmacion
                (afirmacion_id,extraccion_ia_id,estructura_id,bloque_id,id_respuesta,fragmento_original,inicio_caracter,fin_caracter)
                VALUES (?,1,?,?,'A1',?,0,?)''',('c'*32,context['estructura_id'],block['bloque_id'],block['texto'],len(block['texto'])))
            connection.execute('INSERT INTO BloquesCandidatosAfirmacion(afirmacion_id,estructura_id,bloque_id) VALUES (?,?,?)',
                               ('c'*32,context['estructura_id'],block['bloque_id']))
        # Reproduce el esquema anterior real, con una respuesta pagada en la fila del bloque.
        with closing(sqlite3.connect(self.database)) as connection,connection:
            connection.execute('PRAGMA foreign_keys=ON')
            connection.execute('ALTER TABLE ExtraccionesBloqueIA DROP COLUMN solicitud_extraccion_id')
            connection.execute('DROP TABLE SolicitudesExtraccionIA')
            for table in ('RelacionesComplementarias','HallazgosComplementarios','RevisionesComplementarias','SolicitudesRevisionComplementaria'):
                connection.execute(f'DROP TABLE {table}')
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0],17)
        with patch.object(client,'request_claims') as send,closing(open_database(self.database)) as connection:
            usage=analysis._usage_entries(connection)
            source=analysis.prepare_verification_context(self.database,'c'*32)
            self.assertIn('Historical claim',analysis._analysis_text(self.database,1))
        send.assert_not_called()
        self.assertEqual(len(usage),1)
        self.assertEqual(analysis._account_for_run(usage[0])['tokens']['total'],100)
        self.assertEqual(source['fuentes_originales'][0]['fragmento_original'],block['texto'])
        self.assertIsNone(self.rows('SELECT solicitud_extraccion_id FROM ExtraccionesBloqueIA')[0]['solicitud_extraccion_id'])


if __name__=='__main__':
    unittest.main()
