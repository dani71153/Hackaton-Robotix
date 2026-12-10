"""Lotes económicos, contabilidad por solicitud y reanudación por bloque sin API real."""

from contextlib import closing
from copy import deepcopy
import json
import os
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

from ia_integration import analysis, client, complementary as review
from services.project_service import delete_project
from storage.repository import open_database
import test_complementary_review as review_tests


class ComplementaryBatchTests(unittest.TestCase):
    setUp=review_tests.ComplementaryReviewTests.setUp
    rows=review_tests.ComplementaryReviewTests.rows
    result=review_tests.ComplementaryReviewTests.result

    def respond(self,body,*args,**kwargs):
        return {'bloques':[self.result(b['bloque_id'],kinds=('evidencia',)) for b in body['bloques']]}, {
            'uso':{'promptTokenCount':1000,'candidatesTokenCount':100,'totalTokenCount':1100}}

    def run_fake(self,response=None,**options):
        with patch.object(client,'request_claims',side_effect=response or self.respond) as send:
            result=review.run_pending(self.database,self.analysis_id,block_ids=self.ids[1:],progress=lambda m:None,**options)
        return result,send

    def test_two_blocks_share_one_request_with_no_index_or_other_paper_context(self):
        results,send=self.run_fake()
        send.assert_called_once()
        self.assertEqual(len(results),2)
        body=send.call_args.args[0]
        self.assertEqual(set(body),{'bloques'})
        self.assertEqual([b['bloque_id'] for b in body['bloques']],self.ids[1:])
        self.assertTrue(all(set(b)=={'bloque_id','texto'} for b in body['bloques']))
        self.assertNotIn('indice_bloques',json.dumps(body))
        self.assertNotIn('afirmaciones',body)

    def test_costs_and_usage_are_recorded_once_for_a_shared_request(self):
        self.run_fake()
        parent=self.rows('SELECT * FROM SolicitudesRevisionComplementaria')[0]
        children=self.rows('SELECT * FROM RevisionesComplementarias')
        self.assertEqual(len(children),2)
        self.assertTrue(all(c['solicitud_revision_id']==parent['solicitud_revision_id'] for c in children))
        self.assertTrue(all('uso' not in json.loads(c['metadatos_json']) for c in children))
        state=review.coverage(self.database,self.analysis_id)
        self.assertEqual(len(state['solicitudes']),1)
        self.assertEqual(analysis._account_for_run(state['solicitudes'][0])['tokens']['total'],1100)
        with closing(open_database(self.database)) as connection:
            self.assertEqual(len(analysis._usage_entries(connection,1)),2) # fase 1 y un lote

    def test_batch_original_json_is_preserved_and_empty_blocks_count_as_complete(self):
        response={'bloques':[self.result(i,kinds=()) for i in self.ids[1:]]}
        self.run_fake(response=lambda *a,**k:(response,{}))
        parent=self.rows('SELECT * FROM SolicitudesRevisionComplementaria')[0]
        self.assertEqual(json.loads(parent['respuesta_json']),response)
        self.assertEqual(review.coverage(self.database,self.analysis_id)['complementarios'],2)
        self.assertFalse(self.rows('SELECT * FROM HallazgosComplementarios'))

    def test_completed_batches_are_not_resent_even_without_a_key(self):
        self.run_fake()
        with patch.dict(os.environ,{'GEMINI_API_KEY':''}),patch.object(client,'request_claims') as send:
            self.assertEqual(review.run_pending(self.database,self.analysis_id,block_ids=self.ids[1:]),[])
            child=self.rows('SELECT * FROM RevisionesComplementarias ORDER BY revision_id')[0]
            self.assertEqual(review.run_block(self.database,self.analysis_id,child['bloque_id']), (child['revision_id'],False))
        send.assert_not_called()

    def test_planner_groups_908_short_blocks_into_19_requests_and_reduces_repeated_input(self):
        with closing(open_database(self.database)) as connection,connection:
            template=dict(connection.execute('SELECT * FROM Bloques WHERE bloque_id=?',(self.ids[2],)).fetchone())
            start=connection.execute('SELECT max(orden) FROM Bloques').fetchone()[0]+1
            identifiers=[]
            for index in range(908):
                identifiers.append(connection.execute('''INSERT INTO Bloques
                    (estructura_id,clave,tipo,texto,pagina,orden,origen,metadatos) VALUES (?,?,?,?,?,?,?,?)''',
                    (template['estructura_id'],f'batched-{index}','parrafo',f'Unique cohort result {index}: biomarker risk 0.52.',
                     2,start+index,'test','{}')).lastrowid)
        with patch.object(client,'request_claims') as send:
            plan=review.plan_review(self.database,self.analysis_id,block_ids=identifiers)
        send.assert_not_called()
        self.assertEqual(len(plan['pasos']),908)
        self.assertEqual(len(plan['lotes']),19)
        self.assertEqual([s['snapshot']['bloque']['bloque_id'] for s in plan['pasos']],identifiers)
        standalone=sum(client.preview_usage(review._body(s['snapshot']),review.INSTRUCTIONS,review.SCHEMA,plan['modelo'],
            max_output_tokens=4096)['tokens_entrada'] for s in plan['pasos'])
        batched=sum(b['prevision']['tokens_entrada'] for b in plan['lotes'])
        self.assertLess(batched,standalone/4)
        self.assertLess(sum(b['prevision']['limite_tokens_salida'] for b in plan['lotes']),908*4096/4)
        self.assertIn('908 bloques pendientes · 19 solicitudes',review.preview_text(plan))

    def test_grouping_also_limits_text_size_and_keeps_every_character(self):
        with closing(open_database(self.database)) as connection,connection:
            connection.execute('UPDATE Bloques SET texto=? WHERE bloque_id=?',('Long original β 001 '*700,self.ids[1]))
        plan=review.plan_review(self.database,self.analysis_id,block_ids=self.ids[1:])
        self.assertEqual(len(plan['lotes']),2)
        sent=[b for batch in plan['lotes'] for b in review._batch_body(batch['snapshots'])['bloques']]
        self.assertEqual(sent[0]['texto'],'Long original β 001 '*700)
        self.assertEqual([b['bloque_id'] for b in sent],self.ids[1:])
        self.assertGreater(plan['lotes'][0]['prevision']['limite_tokens_salida'],plan['lotes'][1]['prevision']['limite_tokens_salida'])

    def test_bad_quote_preserves_valid_blocks_and_resume_sends_only_failed_block(self):
        def partial(body,*args,**kwargs):
            response,_=self.respond(body)
            response['bloques'][1]['hallazgos'][0]['fragmento_original']='Invented quote.'
            return response,{'uso':{'totalTokenCount':100}}
        with self.assertRaisesRegex(client.AIError,'válidos se conservaron'):
            self.run_fake(response=partial)
        rows=self.rows('SELECT * FROM RevisionesComplementarias ORDER BY revision_id')
        self.assertEqual([r['estado'] for r in rows],['completado','error'])
        self.assertEqual(self.rows('SELECT estado FROM SolicitudesRevisionComplementaria')[0]['estado'],'parcial')
        self.assertEqual(len(self.rows('SELECT * FROM HallazgosComplementarios')),1)
        with patch.object(client,'request_claims',side_effect=self.respond) as send:
            review.run_pending(self.database,self.analysis_id,block_ids=self.ids[1:],progress=lambda m:None)
        send.assert_called_once()
        self.assertEqual([b['bloque_id'] for b in send.call_args.args[0]['bloques']],[self.ids[2]])

    def test_missing_duplicate_foreign_or_boolean_ids_reject_the_envelope(self):
        plan=review.plan_review(self.database,self.analysis_id,block_ids=self.ids[1:])
        good={'bloques':[self.result(i,kinds=()) for i in self.ids[1:]]}
        mutations=[lambda r:r['bloques'].pop(),lambda r:r['bloques'].append(deepcopy(r['bloques'][0])),
            lambda r:r['bloques'][0].update(bloque_id=999999),lambda r:r['bloques'][0].update(bloque_id=True),
            lambda r:r.update(extra=1)]
        for mutate in mutations:
            bad=deepcopy(good); mutate(bad)
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                review._batch_entries(bad,plan['lotes'][0]['snapshots'])

    def test_cross_block_quote_is_rejected_while_other_block_is_kept(self):
        def switched(body,*args,**kwargs):
            response,_=self.respond(body)
            response['bloques'][1]['hallazgos'][0]['fragmento_original']=self.texts[1]
            return response,{}
        with self.assertRaises(client.AIError):
            self.run_fake(response=switched)
        self.assertEqual(len(self.rows('SELECT * FROM HallazgosComplementarios')),1)
        self.assertIn(self.ids[2],review.coverage(self.database,self.analysis_id)['pendientes'])

    def test_new_claims_deduplicate_across_batch_blocks_and_verify_with_all_origins(self):
        statement='Una afirmación nueva compartida entre ambos bloques.'
        def claims(body,*args,**kwargs):
            return {'bloques':[self.result(b['bloque_id'],statement=statement) for b in body['bloques']]},{}
        self.run_fake(response=claims)
        claim=self.rows('SELECT * FROM Afirmaciones WHERE afirmacion_id!=?',(self.claim_id,))[0]
        self.assertEqual(len(self.rows('SELECT * FROM Afirmaciones')),2)
        context=analysis.prepare_verification_context(self.database,claim['afirmacion_id'])
        self.assertEqual(len(context['fuentes_originales']),2)
        self.assertEqual({o['bloque_id'] for o in context['fuentes_originales']},set(self.ids[1:]))
        with patch.object(client,'request_claims') as no_request:
            notice=review.verification_notice(self.database,self.analysis_id)
        no_request.assert_not_called()
        self.assertIn('Nuevas afirmaciones sin evaluar: 1.',notice)
        self.assertIn('Otras afirmaciones sin evaluación previa: 1.',notice)
        self.assertIn('Pulsa v para abrir la fase 2 y luego t',notice)
        parent=self.rows('SELECT * FROM SolicitudesRevisionComplementaria')[0]
        raw=json.loads(parent['respuesta_json']); raw['bloques'][0]['hallazgos'][0]['contenido']='Altered'
        with closing(open_database(self.database)) as connection,connection:
            connection.execute('UPDATE SolicitudesRevisionComplementaria SET respuesta_json=?',(json.dumps(raw),))
        with self.assertRaises(ValueError):
            analysis.prepare_verification_context(self.database,claim['afirmacion_id'])

    def test_active_batch_lock_prevents_recovery_and_duplicate_generation(self):
        def active(body,*args,**kwargs):
            self.assertEqual(review.recover_interrupted(self.database,self.analysis_id),[])
            with self.assertRaisesRegex(ValueError,'activa'):
                review.run_pending(self.database,self.analysis_id,block_ids=self.ids[1:],progress=lambda m:None)
            return self.respond(body)
        _,send=self.run_fake(response=active)
        send.assert_called_once()

    def test_interruption_closes_batch_and_all_children_without_assuming_free_usage(self):
        with patch.object(client,'request_claims',side_effect=KeyboardInterrupt),self.assertRaises(KeyboardInterrupt):
            review.run_pending(self.database,self.analysis_id,block_ids=self.ids[1:],progress=lambda m:None)
        parent=self.rows('SELECT * FROM SolicitudesRevisionComplementaria')[0]
        self.assertEqual(parent['estado'],'error')
        self.assertIsNotNone(parent['finalizado_en'])
        self.assertIsNone(analysis._account_for_run(parent)['costo_estimado']['total'])
        self.assertTrue(all(r['estado']=='error' for r in self.rows('SELECT * FROM RevisionesComplementarias')))
        self.assertFalse(list((self.root/'runtime'/'ia').glob('*.lock')))

    def test_abandoned_batch_recovers_all_children_without_sending_again(self):
        with patch.object(client,'request_claims',side_effect=SystemExit),self.assertRaises(SystemExit):
            review.run_pending(self.database,self.analysis_id,block_ids=self.ids[1:],progress=lambda m:None)
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("UPDATE SolicitudesRevisionComplementaria SET estado='en_proceso',finalizado_en=NULL")
            connection.execute("UPDATE RevisionesComplementarias SET estado='en_proceso',finalizado_en=NULL")
        with patch.object(client,'request_claims') as send:
            self.assertEqual(review.recover_interrupted(self.database,self.analysis_id),[1,2])
        send.assert_not_called()
        self.assertTrue(all(r['estado']=='error' for r in self.rows('SELECT * FROM RevisionesComplementarias')))

    def test_source_changed_in_flight_preserves_raw_response_and_usage_without_importing(self):
        def changed(body,*args,**kwargs):
            response,metadata=self.respond(body)
            with closing(open_database(self.database)) as connection,connection:
                connection.execute("UPDATE Bloques SET texto='Modified source' WHERE bloque_id=?",(self.ids[1],))
            return response,metadata
        with self.assertRaisesRegex(ValueError,'cambió'):
            self.run_fake(response=changed)
        parent=self.rows('SELECT * FROM SolicitudesRevisionComplementaria')[0]
        self.assertEqual(parent['estado'],'error')
        self.assertEqual(len(json.loads(parent['respuesta_json'])['bloques']),2)
        self.assertEqual(analysis._account_for_run(parent)['tokens']['total'],1100)
        self.assertFalse(self.rows('SELECT * FROM HallazgosComplementarios'))

    def test_sql_failure_rolls_back_the_entire_batch_but_keeps_response_and_costs(self):
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("CREATE TRIGGER reject_second BEFORE INSERT ON HallazgosComplementarios WHEN NEW.id_respuesta='H2' BEGIN SELECT RAISE(ABORT,'Test'); END")
        def second(body,*args,**kwargs):
            response,metadata=self.respond(body)
            response['bloques'][1]['hallazgos'][0]['id']='H2'
            return response,metadata
        with self.assertRaises(sqlite3.Error):
            self.run_fake(response=second)
        self.assertFalse(self.rows('SELECT * FROM HallazgosComplementarios'))
        parent=self.rows('SELECT * FROM SolicitudesRevisionComplementaria')[0]
        self.assertEqual(parent['estado'],'error')
        self.assertEqual(analysis._account_for_run(parent)['tokens']['total'],1100)

    def test_deleting_analysis_backs_up_batch_and_removes_children_before_parent(self):
        self.run_fake()
        summary=analysis.analysis_deletion_summary(self.database,1,self.analysis_id)
        self.assertEqual(summary['registros']['SolicitudesRevisionComplementaria'],1)
        removed=analysis.delete_analyses(self.database,1,self.analysis_id,expected=summary)
        with closing(sqlite3.connect(Path(removed['respaldo'])/'database.db')) as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM SolicitudesRevisionComplementaria').fetchone()[0],1)
        self.assertFalse(self.rows('SELECT * FROM SolicitudesRevisionComplementaria'))
        self.assertFalse(self.rows('PRAGMA foreign_key_check'))

    def test_project_deletion_includes_batch_requests(self):
        self.run_fake()
        delete_project(self.database,1)
        self.assertFalse(self.rows('SELECT * FROM SolicitudesRevisionComplementaria'))
        self.assertFalse(self.rows('PRAGMA foreign_key_check'))

    def test_upgrade_preserves_legacy_block_replies_usage_cache_and_verification_context(self):
        with patch.object(client,'request_claims',return_value=(self.result(),{'uso':{'totalTokenCount':100}})):
            identifier,_=review.run_block(self.database,self.analysis_id,self.ids[1],progress=lambda m:None)
        before=self.rows('SELECT * FROM RevisionesComplementarias')[0]
        context=analysis.prepare_verification_context(self.database,self.claim_id)
        with closing(sqlite3.connect(self.database)) as connection,connection:
            connection.execute('DROP INDEX ix_revision_solicitud')
            connection.execute('ALTER TABLE RevisionesComplementarias DROP COLUMN solicitud_revision_id')
            connection.execute('DROP TABLE SolicitudesRevisionComplementaria')
        with patch.object(client,'request_claims') as send,closing(open_database(self.database)) as connection:
            after=dict(connection.execute('SELECT * FROM RevisionesComplementarias').fetchone())
            self.assertEqual(after,before)
        with patch.dict(os.environ,{'GEMINI_API_KEY':''}),patch.object(client,'request_claims') as cached:
            self.assertEqual(review.run_block(self.database,self.analysis_id,self.ids[1]),(identifier,False))
        send.assert_not_called(); cached.assert_not_called()
        self.assertEqual(analysis.prepare_verification_context(self.database,self.claim_id),context)
        backups=list(self.root.glob('backups/revision_complementaria_lotes_schema_*/database.db'))
        self.assertEqual(len(backups),1)


if __name__=='__main__':
    unittest.main()
