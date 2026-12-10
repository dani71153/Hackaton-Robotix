"""Cobertura, procedencia, reanudación y fase 2 con Gemini simulado."""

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

import initialize
from ia_integration import analysis, client, complementary as review
from services.project_service import delete_project
from services.structure_service import generate_for_paper
from storage.project_repository import project_related_tables
from storage.repository import open_database
from test_structure import source_payload
from verification_fixtures import with_logic


class ComplementaryReviewTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name); self.database=self.root/'database.db'
        self.output=io.StringIO(); capture=redirect_stdout(self.output)
        capture.__enter__(); self.addCleanup(capture.__exit__,None,None,None)
        env=patch.dict(os.environ,{'GEMINI_API_KEY':'test-not-real','GEMINI_MODEL':client.DEFAULT_MODEL,'GEMINI_TIMEOUT_SECONDS':'300'})
        env.start(); self.addCleanup(env.stop)
        with patch.object(initialize,'DATABASE_PATH',self.database):
            initialize.initialize_database()
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("INSERT INTO Proyectos(nombre,ruta) VALUES ('Project',?)",(str(self.root),))
            connection.execute("INSERT INTO Papers(project_id,archivo,ruta,contenido) VALUES (1,'paper.pdf',?,?)",(str(self.root/'paper.pdf'),json.dumps(source_payload())))
        generate_for_paper(self.database,1)
        self.structure_id=self.rows('SELECT estructura_id FROM EstructurasPaper')[0]['estructura_id']
        blocks=self.rows("SELECT * FROM Bloques WHERE pagina=2 AND tipo='parrafo' ORDER BY orden")[-3:]
        self.ids=[b['bloque_id'] for b in blocks]
        self.texts=['The biomarker predicted diabetes risk in 200 participants.',
                    'The biomarker predicted diabetes risk in 200 participants. Validation was limited to this cohort.',
                    'Unrelated geology minerals and sediment layers were described.']
        with closing(open_database(self.database)) as connection,connection:
            connection.executemany('UPDATE Bloques SET texto=? WHERE bloque_id=?',zip(self.texts,self.ids))
        self.statement='El biomarcador predice el riesgo de diabetes en 200 participantes.'
        initial={'afirmaciones':[{'id':'A1','afirmacion':self.statement,'fragmento_original':self.texts[0],'bloques_relacionados':[]}]}
        with patch.object(client,'request_claims',return_value=(initial,{})):
            self.analysis_id,_=analysis.run_analysis(self.database,1,configuration={'selecciones':['manual'],'bloques_manuales':[self.ids[0]]},progress=lambda m:None)
        self.claim_id=self.rows('SELECT afirmacion_id FROM Afirmaciones')[0]['afirmacion_id']

    def rows(self,sql,parameters=()):
        with closing(open_database(self.database)) as connection:
            return [dict(r) for r in connection.execute(sql,parameters)]

    def result(self,block_id=None,kinds=('afirmacion',),statement=None):
        block_id=block_id or self.ids[1]
        text=self.rows('SELECT texto FROM Bloques WHERE bloque_id=?',(block_id,))[0]['texto']
        return {'bloque_id':block_id,'hallazgos':[{'id':f'H{i}','tipo':kind,'contenido':statement or self.statement,
                    'fragmento_original':text} for i,kind in enumerate(kinds,1)]}

    def run_fake(self,block_id=None,result=None,**options):
        block_id=block_id or self.ids[1]
        with patch.object(client,'request_claims',return_value=(result if result is not None else self.result(block_id),
                {'uso':{'promptTokenCount':100,'candidatesTokenCount':50,'totalTokenCount':150}})) as send:
            value=review.run_block(self.database,self.analysis_id,block_id,progress=lambda m:None,**options)
        return value,send

    def test_independent_review_needs_no_page_one_key_or_model_request(self):
        with patch.object(client,'request_claims') as send, patch.dict(os.environ,{'GEMINI_API_KEY':''}):
            identifier=review.ensure_review(self.database,1)
            self.assertEqual(review.ensure_review(self.database,1),identifier)
        send.assert_not_called()
        self.assertEqual(review.coverage(self.database,identifier)['fase1'],0)
        with closing(open_database(self.database)) as connection:
            self.assertEqual(len(analysis._usage_entries(connection,1)),1) # solo la fase 1 de la preparación
        self.assertIn('REVISIÓN COMPLEMENTARIA',analysis._analysis_text(self.database,identifier))

    def test_plan_uses_extraction_coverage_and_excludes_initial_blocks_even_if_unverified(self):
        state=review.coverage(self.database,self.analysis_id)
        self.assertEqual(state['fase1'],1)
        self.assertNotIn(self.ids[0],state['pendientes'])
        self.assertIn(self.ids[1],state['pendientes'])
        self.assertEqual(analysis.verification_coverage(self.database,self.analysis_id)['revisados'],0)
        plan=review.plan_review(self.database,self.analysis_id,block_ids=self.ids[:2])
        self.assertEqual([s['snapshot']['bloque']['bloque_id'] for s in plan['pasos']],[self.ids[1]])

    def test_one_small_request_sends_only_id_and_text_with_a_dedicated_output_limit(self):
        (_,created),send=self.run_fake()
        self.assertTrue(created); send.assert_called_once()
        body=send.call_args.args[0]
        self.assertEqual(body,{'bloque_id':self.ids[1],'texto':self.texts[1]})
        self.assertEqual(send.call_args.kwargs['max_output_tokens'],4096)
        self.assertNotIn('indice_bloques',json.dumps(body))
        row=self.rows('SELECT * FROM RevisionesComplementarias')[0]
        metadata=json.loads(row['metadatos_json'])
        self.assertEqual(metadata['contabilidad']['tokens']['total'],150)
        with closing(open_database(self.database)) as connection:
            self.assertEqual(len(analysis._usage_entries(connection,1)),2)

    def test_all_types_roundtrip_quotes_offsets_and_original_json(self):
        response=self.result(kinds=review.KINDS)
        self.run_fake(result=response)
        findings=self.rows('SELECT * FROM HallazgosComplementarios')
        self.assertEqual({h['tipo'] for h in findings},set(review.KINDS))
        for item in findings:
            self.assertEqual(self.texts[1][item['inicio_caracter']:item['fin_caracter']],item['fragmento_original'])
        run=self.rows('SELECT * FROM RevisionesComplementarias')[0]
        self.assertEqual(json.loads(run['respuesta_json']),response)
        self.assertIn('RESULTADO_CUANTITATIVO',review.block_text(self.database,self.analysis_id,self.ids[1]))
        self.assertFalse(self.rows('PRAGMA foreign_key_check'))

    def test_exact_duplicate_claim_keeps_both_provenances_without_duplicating_canonical_claim(self):
        self.run_fake()
        self.assertEqual(len(self.rows('SELECT * FROM Afirmaciones')),1)
        finding=self.rows('SELECT * FROM HallazgosComplementarios')[0]
        self.assertEqual(finding['afirmacion_id'],self.claim_id)
        self.assertEqual(finding['nueva_afirmacion'],0)
        self.assertEqual(len(self.rows('SELECT * FROM OrigenesAfirmacion')),1)

    def test_changed_quantities_are_separate_claims_with_valid_complementary_sources(self):
        self.run_fake(result=self.result(statement=self.statement.replace('200','201')))
        self.assertEqual(len(self.rows('SELECT * FROM Afirmaciones')),2)
        new=self.rows('SELECT * FROM Afirmaciones WHERE afirmacion_id!=?',(self.claim_id,))[0]
        context=analysis.prepare_verification_context(self.database,new['afirmacion_id'])
        self.assertEqual(context['origen_fragmento']['bloque_id'],self.ids[1])
        self.assertEqual(context['fuentes_originales'][0]['revision_id'],1)
        self.assertIn(self.ids[1],{b['bloque_id'] for b in context['bloques']})
        self.assertIn('ORIGEN COMPLEMENTARIO',analysis._analysis_text(self.database,self.analysis_id))

    def test_empty_valid_response_counts_as_extracted_and_is_reused_without_a_key(self):
        (identifier,_),_=self.run_fake(result=self.result(kinds=()))
        with patch.dict(os.environ,{'GEMINI_API_KEY':''}),patch.object(client,'request_claims') as send:
            self.assertEqual(review.run_block(self.database,self.analysis_id,self.ids[1]),(identifier,False))
            self.assertEqual(review.run_pending(self.database,self.analysis_id,block_ids=[self.ids[1]]),[])
        send.assert_not_called()
        self.assertEqual(review.coverage(self.database,self.analysis_id)['complementarios'],1)

    def test_contract_rejects_wrong_ids_invented_or_ambiguous_quotes_and_invalid_fields(self):
        response=self.result()
        mutations=[lambda r:r.update(bloque_id=True),lambda r:r.update(bloque_id=self.ids[2]),
            lambda r:r.update(extra=1),lambda r:r['hallazgos'][0].update(tipo='unknown'),
            lambda r:r['hallazgos'][0].update(id='H0'),lambda r:r['hallazgos'][0].update(contenido=' '),
            lambda r:r['hallazgos'][0].update(fragmento_original='not in this block'),
            lambda r:r['hallazgos'].append(deepcopy(r['hallazgos'][0]))]
        for change in mutations:
            bad=deepcopy(response); change(bad)
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                review.validate_response(bad,{'bloque_id':self.ids[1],'texto':self.texts[1]})
        ambiguous={'bloque_id':1,'hallazgos':[{'id':'H1','tipo':'afirmacion','contenido':'Texto','fragmento_original':'same'}]}
        with self.assertRaises(ValueError):
            review.validate_response(ambiguous,{'bloque_id':1,'texto':'same same'})

    def test_invalid_json_stays_in_history_with_usage_and_no_partial_findings(self):
        bad=self.result(); bad['hallazgos'][0]['fragmento_original']='invented'
        with self.assertRaises(ValueError):
            self.run_fake(result=bad)
        row=self.rows('SELECT * FROM RevisionesComplementarias')[0]
        self.assertEqual(row['estado'],'error')
        self.assertEqual(json.loads(row['respuesta_json']),bad)
        self.assertEqual(analysis._account_for_run(row)['tokens']['total'],150)
        self.assertFalse(self.rows('SELECT * FROM HallazgosComplementarios'))
        self.assertIn(self.ids[1],review.coverage(self.database,self.analysis_id)['pendientes'])

    def test_resume_skips_successful_block_after_later_request_fails(self):
        selected=self.ids[1:]
        with patch.object(review,'MAX_BATCH_BLOCKS',1):
            self._check_resume(selected)

    def _check_resume(self,selected):
        def respond(body,*args,**kwargs):
            identifier=body['bloques'][0]['bloque_id']
            if identifier==selected[1]:
                raise client.AIError('Simulated failure')
            return {'bloques':[self.result(identifier,kinds=())]},{}
        with patch.object(client,'request_claims',side_effect=respond) as send:
            with self.assertRaises(client.AIError):
                review.run_pending(self.database,self.analysis_id,block_ids=selected,progress=lambda m:None)
        self.assertEqual(send.call_count,2)
        with patch.object(client,'request_claims',return_value=({'bloques':[self.result(selected[1],kinds=())]},{})) as resumed:
            review.run_pending(self.database,self.analysis_id,block_ids=selected,progress=lambda m:None)
        resumed.assert_called_once()
        self.assertEqual(resumed.call_args.args[0]['bloques'][0]['bloque_id'],selected[1])
        self.assertEqual([r['pasada'] for r in self.rows('SELECT * FROM RevisionesComplementarias WHERE bloque_id=?',(selected[1],))],[1,2])

    def test_source_changed_during_request_rejects_import_and_preserves_response(self):
        response=self.result()
        def respond(*args,**kwargs):
            with closing(open_database(self.database)) as connection,connection:
                connection.execute("UPDATE Bloques SET texto='changed' WHERE bloque_id=?",(self.ids[1],))
            return response,{}
        with patch.object(client,'request_claims',side_effect=respond),self.assertRaisesRegex(ValueError,'cambió'):
            review.run_block(self.database,self.analysis_id,self.ids[1],progress=lambda m:None)
        self.assertFalse(self.rows('SELECT * FROM HallazgosComplementarios'))
        self.assertEqual(self.rows('SELECT estado FROM RevisionesComplementarias')[0]['estado'],'error')

    def test_empty_or_foreign_blocks_are_not_sent(self):
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("UPDATE Bloques SET texto='' WHERE bloque_id=?",(self.ids[2],))
        for identifier in (self.ids[2],999999,True):
            with self.subTest(identifier=identifier),patch.object(client,'request_claims') as send,self.assertRaises(ValueError):
                review.run_block(self.database,self.analysis_id,identifier)
            send.assert_not_called()
        state=review.coverage(self.database,self.analysis_id)
        self.assertNotIn(self.ids[2],state['pendientes'])
        self.assertEqual(state['sin_texto'],1)

    def test_local_links_add_only_related_blocks_and_preserve_manual_rejections(self):
        self.run_fake(result=self.result(kinds=('evidencia',)))
        context=analysis.prepare_verification_context(self.database,self.claim_id)
        self.assertEqual([b['bloque_id'] for b in context['bloques']],[self.ids[1]])
        self.assertIn('revision_complementaria',context)
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("INSERT INTO BloquesCandidatosAfirmacion VALUES (?,?,?,'no_pertinente')",(self.claim_id,self.structure_id,self.ids[1]))
        self.assertEqual(analysis.prepare_verification_context(self.database,self.claim_id)['bloques'],[])

    def test_new_evidence_invalidates_only_affected_verdict_and_keeps_history(self):
        cannot={'afirmacion_id':self.claim_id,'veredicto':'Cannot be assessed','justificacion':'Falta evidencia.',
            'bloques_consultados':[],'evidencias':[],'limitaciones':['Sin bloques.'],'informacion_faltante':[]}
        cannot=with_logic(cannot)
        with patch.object(client,'request_claims',return_value=(cannot,{})):
            analysis.run_verification(self.database,self.claim_id,progress=lambda m:None)
        self.assertEqual(analysis.verification_coverage(self.database,self.analysis_id)['evaluadas'],1)
        before=self.rows('SELECT * FROM VerificacionesAfirmacion')
        with patch.object(client,'request_claims') as no_request:
            notice=review.verification_notice(self.database,self.analysis_id)
        no_request.assert_not_called()
        self.assertIn('No hace falta repetir la fase 2.',notice)
        self.assertIn('Evaluaciones vigentes reutilizadas: 1.',notice)
        self.assertEqual(self.rows('SELECT * FROM VerificacionesAfirmacion'),before)
        self.run_fake(result=self.result(kinds=('evidencia',)))
        state=analysis.verification_coverage(self.database,self.analysis_id)
        self.assertEqual(state['evaluadas'],0)
        self.assertEqual(state['intentos_desactualizados'],1)
        notice=review.verification_notice(self.database,self.analysis_id,verified=state)
        self.assertIn('Nuevas afirmaciones sin evaluar: 0.',notice)
        self.assertIn('Evaluaciones anteriores por actualizar: 1.',notice)
        contradicted={'afirmacion_id':self.claim_id,'veredicto':'Contradicted','justificacion':'Existe evidencia incompatible.',
            'bloques_consultados':[self.ids[1]],'evidencias':[{'bloque_id':self.ids[1],'fragmento_original':self.texts[1]}],
            'limitaciones':[],'informacion_faltante':[]}
        contradicted=with_logic(contradicted)
        contradicted['evidencias'][0]['fundamento_adicional']='Validation was limited to this cohort.'
        with patch.object(client,'request_claims',return_value=(contradicted,{})) as send:
            review.verify_pending(self.database,self.analysis_id,progress=lambda m:None)
            review.verify_pending(self.database,self.analysis_id,progress=lambda m:None)
        send.assert_called_once()
        history=analysis.verification_history(self.database,self.claim_id)
        self.assertEqual([r['veredicto'] for r in history],['Contradicted','Cannot be assessed'])
        state=analysis.verification_coverage(self.database,self.analysis_id)
        self.assertEqual(state['resolucion'],100)
        self.assertEqual(state['revisados'],1)
        self.assertIn('No hace falta repetir la fase 2.',review.verification_notice(self.database,self.analysis_id,verified=state))

    def test_unrelated_findings_preserve_current_verification_fingerprint(self):
        before=analysis.prepare_verification_context(self.database,self.claim_id)
        self.run_fake(self.ids[2],result=self.result(self.ids[2],kinds=('resultado_cualitativo',)))
        self.assertEqual(analysis.prepare_verification_context(self.database,self.claim_id),before)

    def test_changed_complementary_origin_cannot_be_verified_from_stale_text(self):
        self.run_fake(result=self.result(statement='Una afirmación complementaria nueva.'))
        claim=self.rows('SELECT * FROM Afirmaciones WHERE afirmacion_id!=?',(self.claim_id,))[0]
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("UPDATE Bloques SET texto='changed' WHERE bloque_id=?",(self.ids[1],))
        with self.assertRaises(ValueError):
            analysis.prepare_verification_context(self.database,claim['afirmacion_id'])
        self.assertIn(self.ids[1],review.coverage(self.database,self.analysis_id)['pendientes'])

    def test_live_lock_prevents_recovery_and_duplicate_request(self):
        def respond(*args,**kwargs):
            self.assertEqual(review.recover_interrupted(self.database,self.analysis_id),[])
            with self.assertRaisesRegex(ValueError,'activa'):
                review.run_block(self.database,self.analysis_id,self.ids[1],force=True)
            return self.result(),{}
        with patch.object(client,'request_claims',side_effect=respond) as send:
            review.run_block(self.database,self.analysis_id,self.ids[1],progress=lambda m:None)
        send.assert_called_once()

    def test_interrupt_closes_request_releases_lock_and_keeps_consumption_unknown(self):
        with patch.object(client,'request_claims',side_effect=KeyboardInterrupt),self.assertRaises(KeyboardInterrupt):
            review.run_block(self.database,self.analysis_id,self.ids[1],progress=lambda m:None)
        run=self.rows('SELECT * FROM RevisionesComplementarias')[0]
        self.assertEqual(run['estado'],'error')
        self.assertIsNotNone(run['finalizado_en'])
        self.assertIsNone(analysis._account_for_run(run)['costo_estimado']['total'])
        self.assertFalse(list((self.root/'runtime'/'ia').glob('*.lock')))

    def test_sql_failure_rolls_back_claims_findings_and_relations(self):
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("CREATE TRIGGER reject_finding BEFORE INSERT ON HallazgosComplementarios BEGIN SELECT RAISE(ABORT,'Test'); END")
        with self.assertRaises(sqlite3.Error):
            self.run_fake(result=self.result(statement='Una afirmación nueva.'))
        self.assertEqual(len(self.rows('SELECT * FROM Afirmaciones')),1)
        self.assertFalse(self.rows('SELECT * FROM HallazgosComplementarios'))
        self.assertFalse(self.rows('SELECT * FROM RelacionesComplementarias'))
        self.assertEqual(self.rows('SELECT estado FROM RevisionesComplementarias')[0]['estado'],'error')

    def test_analysis_deletion_backs_up_all_new_tables_and_keeps_document(self):
        self.run_fake()
        summary=analysis.analysis_deletion_summary(self.database,1,self.analysis_id)
        self.assertEqual(summary['registros']['HallazgosComplementarios'],1)
        result=analysis.delete_analyses(self.database,1,self.analysis_id,expected=summary)
        with closing(sqlite3.connect(Path(result['respaldo'])/'database.db')) as connection:
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM HallazgosComplementarios').fetchone()[0],1)
        self.assertFalse(self.rows('SELECT * FROM RevisionesComplementarias'))
        self.assertEqual(len(self.rows('SELECT * FROM Papers')),1)
        self.assertFalse(self.rows('PRAGMA foreign_key_check'))

    def test_project_catalog_and_deletion_include_all_new_data(self):
        self.run_fake()
        with closing(open_database(self.database)) as connection:
            counts={r['tabla']:r['cantidad'] for r in project_related_tables(connection,1)}
        self.assertEqual(counts['HallazgosComplementarios'],1)
        self.assertEqual(len(counts),22)
        delete_project(self.database,1)
        self.assertFalse(self.rows('SELECT * FROM HallazgosComplementarios'))
        self.assertFalse(self.rows('PRAGMA foreign_key_check'))

    def test_menu_displays_progress_and_opens_phase_two_without_extra_extraction(self):
        with patch('ui.console_formatting.clear_screen'),patch('builtins.input',side_effect=['v','0']),patch.object(
                analysis,'show_verification_menu') as verify,patch.object(client,'request_claims') as send:
            review.show_menu(self.database,self.analysis_id)
        verify.assert_called_once_with(self.database,self.analysis_id)
        send.assert_not_called()
        self.assertIn('FASE 3',self.output.getvalue())
        self.assertIn('SIGUIENTE PASO',self.output.getvalue())

    def test_recovery_closes_abandoned_attempt_without_request_or_zero_cost(self):
        with patch.object(client,'request_claims',side_effect=SystemExit),self.assertRaises(SystemExit):
            review.run_block(self.database,self.analysis_id,self.ids[1],progress=lambda m:None)
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("UPDATE RevisionesComplementarias SET estado='en_proceso',finalizado_en=NULL")
        with patch.object(client,'request_claims') as send:
            self.assertEqual(review.recover_interrupted(self.database,self.analysis_id),[1])
        send.assert_not_called()
        run=self.rows('SELECT * FROM RevisionesComplementarias')[0]
        self.assertEqual(run['estado'],'error')
        self.assertIsNone(analysis._account_for_run(run)['costo_estimado']['total'])

    def test_independent_new_claim_is_verifiable_without_initial_extraction(self):
        identifier=review.ensure_review(self.database,1)
        with patch.object(client,'request_claims',return_value=(self.result(),{})):
            review.run_block(self.database,identifier,self.ids[1],progress=lambda m:None)
        claim=self.rows('SELECT * FROM Afirmaciones WHERE analisis_id=?',(identifier,))[0]
        context=analysis.prepare_verification_context(self.database,claim['afirmacion_id'])
        self.assertEqual(context['origen_fragmento']['bloque_id'],self.ids[1])
        self.assertEqual(analysis.verification_coverage(self.database,identifier)['identificadas'],1)

    def test_confirmation_changed_source_rejects_all_requests_before_sending(self):
        plan=review.plan_review(self.database,self.analysis_id,block_ids=[self.ids[1]])
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("UPDATE Bloques SET texto=texto||' Modified.' WHERE bloque_id=?",(self.ids[1],))
        with patch.object(client,'request_claims') as send,self.assertRaisesRegex(ValueError,'confirmación'):
            review.run_pending(self.database,self.analysis_id,block_ids=[self.ids[1]],expected_plan=plan)
        send.assert_not_called()

    def test_previous_complete_review_survives_failed_forced_retry(self):
        self.run_fake(result=self.result(kinds=()))
        with patch.object(client,'request_claims',side_effect=client.AIError('Simulated failure')),self.assertRaises(client.AIError):
            review.run_block(self.database,self.analysis_id,self.ids[1],force=True,progress=lambda m:None)
        state=review.coverage(self.database,self.analysis_id)
        self.assertNotIn(self.ids[1],state['pendientes'])
        self.assertEqual(state['vigentes'][self.ids[1]]['pasada'],1)

    def test_additive_upgrade_backs_up_and_preserves_existing_rows_and_usage(self):
        with closing(sqlite3.connect(self.database)) as connection,connection:
            for table in ('RelacionesComplementarias','HallazgosComplementarios','RevisionesComplementarias','SolicitudesRevisionComplementaria'):
                connection.execute(f'DROP TABLE {table}')
            tables=[r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            before={t:connection.execute(f'SELECT * FROM {t} ORDER BY rowid').fetchall() for t in tables}
        self.assertEqual(len(tables),18)
        with patch.object(client,'request_claims') as send, closing(open_database(self.database)) as connection:
            for table,records in before.items():
                self.assertEqual([tuple(r) for r in connection.execute(f'SELECT * FROM {table} ORDER BY rowid')],records)
            self.assertFalse(connection.execute('PRAGMA foreign_key_check').fetchall())
        send.assert_not_called()
        backups=list(self.root.glob('backups/revision_complementaria_schema_*/database.db'))
        self.assertEqual(len(backups),1)
        with closing(sqlite3.connect(backups[0])) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0],18)

    def test_invalid_initial_source_blocks_extraction_but_keeps_verification_history_readable(self):
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("UPDATE EstructurasPaper SET sha256='changed' WHERE estructura_id=?",(self.structure_id,))
        with patch.object(client,'request_claims') as send,self.assertRaises(ValueError):
            review.run_pending(self.database,self.analysis_id)
        send.assert_not_called()
        state=analysis.verification_coverage(self.database,self.analysis_id)
        self.assertEqual(state['fuentes_invalidas'],['A1'])
        self.assertIsNone(state['complementaria'])
        self.assertIn('Afirmaciones con fuentes por revisar antes de verificar: 1.',review.verification_notice(self.database,self.analysis_id,verified=state))


if __name__=='__main__':
    unittest.main()
