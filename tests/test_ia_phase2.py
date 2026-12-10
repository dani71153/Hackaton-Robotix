"""Veredictos provisionales, citas literales y cobertura sin solicitudes reales."""

from contextlib import closing, redirect_stdout
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
from time import monotonic
import unittest
from unittest.mock import patch

import initialize
from ia_integration import analysis, client
from services.project_service import delete_project
from services.structure_service import generate_for_paper
from storage.repository import open_database
from test_structure import source_payload
from verification_fixtures import with_logic, logic


class VerificationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = self.root/'database.db'
        self.output = io.StringIO()
        output = redirect_stdout(self.output)
        output.__enter__(); self.addCleanup(output.__exit__,None,None,None)
        environment = patch.dict(os.environ,{'GEMINI_API_KEY':'test-not-real','GEMINI_MODEL':client.DEFAULT_MODEL,
                                             'GEMINI_TIMEOUT_SECONDS':'300'})
        environment.start(); self.addCleanup(environment.stop)
        with patch.object(initialize,'DATABASE_PATH',self.database):
            initialize.initialize_database()
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("INSERT INTO Proyectos(nombre,ruta) VALUES ('Project',?)",(str(self.root),))
            connection.execute("INSERT INTO Papers(project_id,archivo,ruta,contenido) VALUES (1,'paper.pdf',?,?)",
                               (str(self.root/'paper.pdf'),json.dumps(source_payload())))
        generate_for_paper(self.database,1)
        initial = analysis.prepare_context(self.database,1)
        rows = self.rows("SELECT * FROM Bloques WHERE texto<>'' ORDER BY orden")
        self.block = next(row for row in rows if row['texto'].startswith('This paragraph'))
        self.other = next(row for row in rows if row['bloque_id']!=self.block['bloque_id'])
        response = {'afirmaciones':[{'id':identifier,'afirmacion':f'Afirmación {identifier} de prueba.',
            'fragmento_original':initial['primera_pagina']['texto'],
            'bloques_relacionados':[self.block['bloque_id'],self.other['bloque_id']]} for identifier in ('A1','A2')]}
        with patch.object(client,'request_claims',return_value=(response,{})):
            self.analysis_id,_ = analysis.run_analysis(self.database,1,progress=lambda message:None)
        self.ids = {row['id_respuesta']:row['afirmacion_id'] for row in self.rows('SELECT * FROM Afirmaciones')}
        self.context = analysis.prepare_verification_context(self.database,self.ids['A1'])
        self.response = {'afirmacion_id':self.ids['A1'],'veredicto':'Verified','justificacion':'La evidencia sustenta el enunciado con alcance limitado.',
            'bloques_consultados':[self.block['bloque_id']],
            'evidencias':[{'bloque_id':self.block['bloque_id'],'fragmento_original':self.block['texto']}],
            'limitaciones':['Solo se revisaron los bloques seleccionados.'],'informacion_faltante':[]}
        self.response=with_logic(self.response)

    def rows(self,sql,parameters=()):
        with closing(open_database(self.database)) as connection:
            return [dict(row) for row in connection.execute(sql,parameters)]

    def run_fake(self,response=None,claim='A1',**options):
        response = deepcopy(response if response is not None else self.response)
        response['afirmacion_id'] = self.ids[claim]
        with patch.object(client,'request_claims',return_value=(response,
                {'uso':{'promptTokenCount':1000,'candidatesTokenCount':150,'totalTokenCount':1150}})) as send:
            result = analysis.run_verification(self.database,self.ids[claim],progress=lambda message:None,**options)
        return result,send

    def coverage(self):
        return analysis.verification_coverage(self.database,self.analysis_id)

    def cannot_assess(self):
        return {**self.response,'veredicto':'Cannot be assessed','bloques_consultados':[],'evidencias':[],
                'informacion_faltante':['Faltan datos para evaluar esta afirmación.'],'evaluacion_logica':logic('Cannot be assessed')}

    def test_context_recovers_associated_text_and_identifiers_without_pdf_or_other_blocks(self):
        with patch('pymupdf.open',side_effect=AssertionError('No PDF')):
            context = analysis.prepare_verification_context(self.database,self.ids['A1'])
        self.assertEqual([b['bloque_id'] for b in context['bloques']],[self.other['bloque_id'],self.block['bloque_id']]
                         if self.other['orden']<self.block['orden'] else [self.block['bloque_id'],self.other['bloque_id']])
        self.assertEqual(context['afirmacion_id'],self.ids['A1'])
        self.assertEqual(next(b['texto'] for b in context['bloques'] if b['bloque_id']==self.block['bloque_id']),self.block['texto'])
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("UPDATE BloquesCandidatosAfirmacion SET pertinencia='no_pertinente' WHERE afirmacion_id=? AND bloque_id=?",
                               (self.ids['A1'],self.other['bloque_id']))
        self.assertEqual(len(analysis.prepare_verification_context(self.database,self.ids['A1'])['bloques']),1)

    def test_roundtrip_preserves_json_offsets_snapshots_pass_and_usage_and_marks_only_consulted(self):
        (identifier,created),send = self.run_fake()
        self.assertTrue(created); send.assert_called_once()
        run = self.rows('SELECT * FROM VerificacionesAfirmacion')[0]
        self.assertEqual(run['pasada'],1)
        self.assertEqual(run['veredicto'],'Verified')
        self.assertEqual(json.loads(run['respuesta_json']),self.response)
        self.assertEqual(json.loads(run['entrada_json']),self.context)
        self.assertEqual(analysis._account_for_run(run)['tokens']['total'],1150)
        citation = self.rows('SELECT * FROM CitasVerificacion')[0]
        self.assertEqual(self.block['texto'][citation['inicio_caracter']:citation['fin_caracter']],citation['fragmento_original'])
        states = {row['bloque_id']:row for row in self.rows('SELECT * FROM RevisionBloques')}
        self.assertEqual(states[self.block['bloque_id']]['estado'],'Revisado')
        self.assertEqual(states[self.block['bloque_id']]['usado_evidencia'],1)
        self.assertEqual(states[self.other['bloque_id']]['estado'],'Pendiente')
        self.assertEqual(states[self.other['bloque_id']]['usado_evidencia'],0)
        view = analysis._verification_text(self.database,identifier,self.ids['A1'])
        self.assertIn('PROVISIONAL',view)
        self.assertIn('Verified',view)
        self.assertIn(f"BLOQUE {self.block['bloque_id']}",view)
        self.assertFalse(self.rows('PRAGMA foreign_key_check'))

    def test_total_deadline_closes_verification_and_ignores_a_late_valid_verdict(self):
        release = threading.Event()
        workers = []
        def blocked_request(*args):
            workers.append(threading.current_thread())
            release.wait(3)
            return self.response, {'uso': {'totalTokenCount': 100}}
        started = monotonic()
        try:
            with patch.object(client, 'configured_timeout', return_value=0.15), patch.object(
                    client, 'request_claims', side_effect=blocked_request) as send:
                with self.assertRaises(client.AIError) as caught:
                    analysis.run_verification(self.database, self.ids['A1'], progress=lambda message: None)
                self.assertLess(monotonic() - started, 1)
                self.assertEqual(caught.exception.metadata['transporte']['categoria'], 'timeout_total')
                run = self.rows('SELECT * FROM VerificacionesAfirmacion')[0]
                self.assertEqual(run['estado'], 'error')
                self.assertIsNone(run['veredicto'])
                self.assertEqual(run['respuesta_json'], '{}')
                self.assertIsNotNone(run['finalizado_en'])
                self.assertEqual({r['estado'] for r in self.rows('SELECT * FROM RevisionBloques')}, {'Error'})
                self.assertFalse(self.rows('SELECT * FROM CitasVerificacion'))
                self.assertIsNone(analysis._account_for_run(run)['costo_estimado']['total'])
                self.assertFalse(list((self.root/'runtime'/'ia').glob('*.lock')))
                release.set(); workers[0].join(2)
                self.assertFalse(workers[0].is_alive())
                self.assertEqual(self.rows('SELECT * FROM VerificacionesAfirmacion')[0], run)
                self.assertFalse(self.rows('SELECT * FROM CitasVerificacion'))
                send.assert_called_once()
        finally:
            release.set()
            for worker in workers:
                worker.join(2)

    def test_contract_rejects_wrong_claim_verdict_ids_duplicates_fields_types_and_nonliteral_quotes(self):
        mutations = [lambda r:r.update(afirmacion_id='foreign'),lambda r:r.update(veredicto='verified'),
            lambda r:r.update(justificacion=' '),lambda r:r.update(limitaciones='missing'),
            lambda r:r.update(informacion_faltante=[None]),lambda r:r.update(extra='unknown'),
            lambda r:r.update(bloques_consultados=[True]),lambda r:r.update(bloques_consultados=[999999]),
            lambda r:r.update(bloques_consultados=[self.block['bloque_id']]*2),
            lambda r:r.update(bloques_consultados=[]),lambda r:r.update(evidencias=[]),
            lambda r:r['evidencias'][0].update(bloque_id=self.other['bloque_id']),
            lambda r:r['evidencias'][0].update(fragmento_original='Invented β 001 text'),
            lambda r:r['evidencias'][0].update(fragmento_original=' '),
            lambda r:r['evidencias'].append(deepcopy(r['evidencias'][0]))]
        for mutation in mutations:
            response = deepcopy(self.response); mutation(response)
            with self.subTest(response=response),self.assertRaises(ValueError):
                analysis.validate_verification(response,self.context)
        for root in (None,[],{},True):
            with self.subTest(root=root),self.assertRaises(ValueError):
                analysis.validate_verification(root,self.context)
        contradicted = {**self.response,'veredicto':'Contradicted','evidencias':[]}
        with self.assertRaises(ValueError):
            analysis.validate_verification(contradicted,self.context)

    def test_ambiguous_quotes_and_changed_words_numbers_or_symbols_are_not_repaired(self):
        for text,quote in [('same same','same'),('Value 001','Value 1'),('βA4','13A4'),('risk-\nallele','riskallele'),
                           ('risk-\nallele','risk-allele'),('one\ntwo / one two','one\ttwo'),('−0.01','-0.01')]:
            context = deepcopy(self.context)
            next(b for b in context['bloques'] if b['bloque_id']==self.block['bloque_id'])['texto'] = text
            response = deepcopy(self.response); response['evidencias'][0]['fragmento_original'] = quote
            with self.subTest(text=text),self.assertRaises(ValueError):
                analysis.validate_verification(response,context)

    def layout_response(self):
        original = 'Antes. The mean (±SD) genotype \nscore was 17.7±2.7 among subjects.\nDespués.'
        with closing(open_database(self.database)) as connection,connection:
            connection.execute('UPDATE Bloques SET texto=? WHERE bloque_id=?',(original,self.block['bloque_id']))
        quote = 'The mean (±SD) genotype score was 17.7±2.7 among subjects.'
        response = deepcopy(self.response)
        response['evidencias'][0]['fragmento_original'] = quote
        response['evidencias'][0]['fundamento_adicional'] = quote
        return original,response

    def saved_layout_error(self):
        original,response = self.layout_response()
        with patch.object(analysis,'_locate_evidence',side_effect=ValueError('Validación anterior: salto de línea diferente')):
            with self.assertRaises(ValueError):
                self.run_fake(response)
        return original,response,analysis.verification_history(self.database,self.ids['A1'])[0]

    def test_line_wrap_difference_is_located_uniquely_and_stored_as_literal_source_with_audit(self):
        original,response = self.layout_response()
        (identifier,_),_ = self.run_fake(response)
        run = analysis.verification_history(self.database,self.ids['A1'])[0]
        citation = self.rows('SELECT * FROM CitasVerificacion')[0]
        self.assertEqual(citation['fragmento_original'],original[citation['inicio_caracter']:citation['fin_caracter']])
        self.assertIn('genotype \nscore',citation['fragmento_original'])
        self.assertEqual(json.loads(run['respuesta_json']),response)
        audit=json.loads(run['metadatos_json'])['validacion_citas']['localizaciones'][0]
        self.assertEqual(audit['metodo'],'espacios_y_saltos')
        self.assertEqual(audit['fragmento_recibido'],response['evidencias'][0]['fragmento_original'])
        self.assertEqual(self.rows('SELECT texto FROM Bloques WHERE bloque_id=?',(self.block['bloque_id'],))[0]['texto'],original)
        self.assertIn('Localización por espacios',analysis._verification_text(self.database,identifier,self.ids['A1']))

    def test_layout_mapping_preserves_unicode_offsets_tabs_and_complete_original_whitespace(self):
        text='😀 Prefijo. βA4 \r\n\tvalue  \t001 ± 2.7. Fin.'
        start,end,method=analysis._locate_evidence(text,'βA4 value 001 ± 2.7.')
        self.assertEqual(text[start:end],'βA4 \r\n\tvalue  \t001 ± 2.7.')
        self.assertEqual(start,text.index('βA4'))
        self.assertEqual(method,'espacios_y_saltos')
        start,end,method=analysis._locate_evidence(text,'001 ± 2.7.')
        self.assertEqual(text[start:end],'001 ± 2.7.')
        self.assertEqual(method,'literal')

    def test_typographic_unicode_spaces_map_to_the_exact_original_without_changing_symbols(self):
        for space in ('\u00a0','\u2002','\u2003','\u2009','\u202f','\u205f','\u2028','\u2029','\u3000'):
            original=f'😀 βA4. Model result (P{space}={space}0.49). End.'
            with self.subTest(space=repr(space)):
                start,end,method=analysis._locate_evidence(original,'(P = 0.49)')
                self.assertEqual(original[start:end],f'(P{space}={space}0.49)')
                self.assertEqual(start,original.index('(P'))
                self.assertEqual(method,'espacios_unicode')
        for original,quote in [('0\u200901','001'),('P\u2009=\u20090.49','P = 0.50'),
                               ('βA4\u00a0−0.01','βA4 -0.01'),('risk-\u2009allele','riskallele'),
                               ('zero\u200bwidth','zero width')]:
            with self.subTest(original=original),self.assertRaises(ValueError):
                analysis._locate_evidence(original,quote)

    def test_unicode_layout_equivalence_rejects_ambiguous_and_duplicate_source_spans(self):
        with self.assertRaises(ValueError):
            analysis._locate_evidence('(P\u2009=\u20090.49) / (P = 0.49)','(P\u202f=\u202f0.49)')
        context=deepcopy(self.context)
        text='An additional model result was 0.900 versus 0.901 (P\u2009=\u20090.49).'
        next(b for b in context['bloques'] if b['bloque_id']==self.block['bloque_id'])['texto']=text
        response=deepcopy(self.response)
        response['evidencias'][0].update(fragmento_original=text,fundamento_adicional=text)
        other=deepcopy(response['evidencias'][0])
        other['fragmento_original']=text.replace('\u2009',' ')
        other['fundamento_adicional']=other['fragmento_original']
        response['evidencias'].append(other)
        with self.assertRaisesRegex(ValueError,'repetida'):
            analysis.validate_verification(response,context)

    def test_unicode_quote_revalidation_preserves_paid_response_usage_and_original_spacing(self):
        original='Additional comparison: 0.900 versus 0.901 (P\u2009=\u20090.49).'
        with closing(open_database(self.database)) as connection,connection:
            connection.execute('UPDATE Bloques SET texto=? WHERE bloque_id=?',(original,self.block['bloque_id']))
        response=deepcopy(self.response)
        quote=original.replace('\u2009',' ')
        response['evidencias'][0].update(fragmento_original=quote,fundamento_adicional=quote)
        with patch.object(analysis,'_locate_evidence',side_effect=ValueError('Old validator: Unicode space not supported')):
            with self.assertRaises(ValueError):
                self.run_fake(response)
        before=analysis.verification_history(self.database,self.ids['A1'])[0]
        with patch.object(client,'request_claims') as network:
            analysis.revalidate_verification(self.database,before['verificacion_id'],self.ids['A1'])
        network.assert_not_called()
        after=analysis.verification_history(self.database,self.ids['A1'])[0]
        for key in ('verificacion_id','solicitud_id','pasada','respuesta_json','entrada_json','creado_en','finalizado_en'):
            self.assertEqual(before[key],after[key],key)
        self.assertEqual(analysis._account_for_run(before),analysis._account_for_run(after))
        self.assertEqual(after['estado'],'completado')
        citation=self.rows('SELECT * FROM CitasVerificacion')[0]
        self.assertEqual(citation['fragmento_original'],original)
        metadata=json.loads(after['metadatos_json'])
        self.assertEqual(metadata['validacion_citas']['localizaciones'][0]['metodo'],'espacios_unicode')
        self.assertEqual(metadata['revalidaciones_locales'][0]['consumo_adicional'],0)
        self.assertIn('espacios Unicode',analysis._verification_text(self.database,after['verificacion_id'],self.ids['A1']))

    def test_layout_equivalence_cannot_import_duplicate_citations_for_same_source_span(self):
        original,response=self.layout_response()
        response['evidencias'].append({'bloque_id':self.block['bloque_id'],
            **{k:v for k,v in response['evidencias'][0].items() if k!='fragmento_original'},
            'fragmento_original':original[original.index('The mean'):original.index('\nDespués.')]})
        context=analysis.prepare_verification_context(self.database,self.ids['A1'])
        with self.assertRaisesRegex(ValueError,'repetida'):
            analysis.validate_verification(response,context)

    def test_local_revalidation_preserves_paid_response_usage_pass_and_failure_audit_without_network(self):
        original,response,before=self.saved_layout_error()
        with patch.object(client,'urlopen') as network,patch.object(client,'request_claims') as generate:
            identifier=analysis.revalidate_verification(self.database,before['verificacion_id'],self.ids['A1'])
        network.assert_not_called(); generate.assert_not_called()
        after=analysis.verification_history(self.database,self.ids['A1'])[0]
        self.assertEqual(after['estado'],'completado')
        self.assertEqual(after['error'],'')
        for key in ('verificacion_id','solicitud_id','pasada','creado_en','finalizado_en','entrada_json','respuesta_json','huella_entrada'):
            self.assertEqual(after[key],before[key],key)
        self.assertEqual(analysis._account_for_run(after),analysis._account_for_run(before))
        event=json.loads(after['metadatos_json'])['revalidaciones_locales'][0]
        self.assertEqual(event['error_anterior'],before['error'])
        self.assertEqual(event['consumo_adicional'],0)
        self.assertEqual(len(analysis.verification_history(self.database,self.ids['A1'])),1)
        states={row['bloque_id']:row['estado'] for row in self.rows('SELECT * FROM RevisionBloques')}
        self.assertEqual(states[self.block['bloque_id']],'Revisado')
        self.assertEqual(states[self.other['bloque_id']],'Pendiente')
        self.assertEqual(self.coverage()['evaluadas'],1)
        self.assertIn('REVALIDADA LOCALMENTE',analysis._verification_text(self.database,identifier,self.ids['A1']))

    def test_local_revalidation_rejects_changed_context_and_preserves_the_failed_attempt(self):
        original,response,before=self.saved_layout_error()
        with closing(open_database(self.database)) as connection,connection:
            connection.execute('UPDATE Bloques SET texto=texto||? WHERE bloque_id=?',(' changed',self.block['bloque_id']))
        with self.assertRaisesRegex(ValueError,'cambiaron'):
            analysis.revalidate_verification(self.database,before['verificacion_id'],self.ids['A1'])
        self.assertEqual(analysis.verification_history(self.database,self.ids['A1'])[0],before)
        self.assertFalse(self.rows('SELECT * FROM CitasVerificacion'))

    def test_local_revalidation_cannot_accept_altered_values_or_a_foreign_claim(self):
        original,response=self.layout_response()
        response['evidencias'][0]['fragmento_original']=response['evidencias'][0]['fragmento_original'].replace('17.7','17.8')
        with self.assertRaises(ValueError):
            self.run_fake(response)
        before=analysis.verification_history(self.database,self.ids['A1'])[0]
        for claim in ('A1','A2'):
            with self.subTest(claim=claim),self.assertRaises(ValueError):
                analysis.revalidate_verification(self.database,before['verificacion_id'],self.ids[claim])
        self.assertEqual(analysis.verification_history(self.database,self.ids['A1'])[0],before)

    def test_local_revalidation_is_atomic_and_cannot_be_repeated_on_a_successful_attempt(self):
        original,response,before=self.saved_layout_error()
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("CREATE TRIGGER reject_local_citation BEFORE INSERT ON CitasVerificacion BEGIN SELECT RAISE(ABORT,'Test'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            analysis.revalidate_verification(self.database,before['verificacion_id'],self.ids['A1'])
        self.assertEqual(analysis.verification_history(self.database,self.ids['A1'])[0],before)
        self.assertTrue(all(row['estado']=='Error' for row in self.rows('SELECT * FROM RevisionBloques')))
        with closing(open_database(self.database)) as connection,connection:
            connection.execute('DROP TRIGGER reject_local_citation')
        analysis.revalidate_verification(self.database,before['verificacion_id'],self.ids['A1'])
        with self.assertRaises(ValueError):
            analysis.revalidate_verification(self.database,before['verificacion_id'],self.ids['A1'])
        self.assertEqual(len(self.rows('SELECT * FROM CitasVerificacion')),1)

    def test_saved_error_menu_revalidates_without_requesting_a_key_or_generating(self):
        original,response,before=self.saved_layout_error()
        with patch.dict(os.environ,{'GEMINI_API_KEY':''}),patch.object(client,'urlopen') as network,patch.object(
                client,'request_claims') as generate,patch('ui.database_viewer._print_paginated',return_value=True),patch(
                'builtins.input',side_effect=['l','0']):
            analysis._show_verification_result(self.database,before['verificacion_id'],self.ids['A1'])
        network.assert_not_called(); generate.assert_not_called()
        self.assertEqual(analysis.verification_history(self.database,self.ids['A1'])[0]['estado'],'completado')

    def test_invalid_response_keeps_raw_usage_and_error_without_coverage_or_accepted_verdict(self):
        response = deepcopy(self.response); response['evidencias'][0]['fragmento_original'] = 'Invented text'
        with self.assertRaises(ValueError):
            self.run_fake(response)
        run = self.rows('SELECT * FROM VerificacionesAfirmacion')[0]
        self.assertEqual(run['estado'],'error'); self.assertIsNone(run['veredicto'])
        self.assertEqual(json.loads(run['respuesta_json']),response)
        self.assertEqual(analysis._account_for_run(run)['tokens']['total'],1150)
        self.assertFalse(self.rows('SELECT * FROM CitasVerificacion'))
        self.assertTrue(all(row['estado']=='Error' for row in self.rows('SELECT * FROM RevisionBloques')))
        coverage = self.coverage()
        self.assertEqual((coverage['evaluadas'],coverage['resueltas'],coverage['revisados']),(0,0,0))
        self.assertTrue(any(block['estado']=='Error' for block in coverage['bloques']))

    def test_unique_coverage_progress_and_resolution_use_latest_valid_verdict_per_claim(self):
        self.run_fake()
        coverage = self.coverage()
        self.assertEqual((coverage['revisados'],coverage['evaluadas'],coverage['resueltas']),(1,1,1))
        self.assertEqual(coverage['progreso'],50)
        self.assertAlmostEqual(coverage['cobertura_documental'],100/coverage['total_bloques'])
        self.run_fake(self.cannot_assess(),claim='A2')
        self.assertEqual(self.coverage()['progreso'],100)
        self.assertEqual(self.coverage()['resolucion'],50)
        self.run_fake(claim='A2',force=True)
        self.assertEqual(self.coverage()['resolucion'],100)
        self.assertEqual(self.coverage()['revisados'],1)
        self.run_fake(self.cannot_assess(),force=True)
        self.assertEqual(self.coverage()['resolucion'],50)
        self.assertEqual(self.coverage()['revisados'],1)
        self.assertEqual([r['pasada'] for r in analysis.verification_history(self.database,self.ids['A1'])],[2,1])

    def test_consulted_blocks_without_citations_are_reviewed_but_not_marked_as_evidence(self):
        response = self.cannot_assess(); response['bloques_consultados'] = [self.other['bloque_id']]
        self.run_fake(response)
        reviewed = next(b for b in self.coverage()['bloques'] if b['bloque_id']==self.other['bloque_id'])
        self.assertEqual(reviewed['estado'],'Revisado')
        self.assertTrue(reviewed['consultas']); self.assertFalse(reviewed['evidencias'])
        self.assertEqual(self.coverage()['progreso'],50)
        self.assertEqual(self.coverage()['resolucion'],0)

    def test_empty_candidates_are_allowed_and_missing_information_is_required_for_unassessable(self):
        with closing(open_database(self.database)) as connection,connection:
            connection.execute('DELETE FROM BloquesCandidatosAfirmacion WHERE afirmacion_id=?',(self.ids['A1'],))
        self.run_fake(self.cannot_assess())
        self.assertEqual(self.coverage()['revisados'],0)
        self.assertEqual(self.coverage()['evaluadas'],1)
        self.assertFalse(self.rows('SELECT * FROM RevisionBloques'))
        response = self.cannot_assess(); response.update(limitaciones=[],informacion_faltante=[])
        with self.assertRaises(ValueError):
            analysis.validate_verification(response,analysis.prepare_verification_context(self.database,self.ids['A1']))

    def test_no_claims_and_empty_document_denominators_are_zero(self):
        analysis.delete_analyses(self.database,1,self.analysis_id)
        with patch.object(client,'request_claims',return_value=({'afirmaciones':[]},{})):
            empty,_ = analysis.run_analysis(self.database,1,progress=lambda message:None)
        with closing(open_database(self.database)) as connection,connection:
            connection.execute('DELETE FROM Bloques')
        coverage = analysis.verification_coverage(self.database,empty)
        self.assertEqual((coverage['cobertura_documental'],coverage['progreso'],coverage['resolucion']),(0,0,0))

    def test_cached_verification_requires_no_key_or_request_and_preserves_accounting(self):
        (identifier,_),_ = self.run_fake()
        before = self.rows('SELECT * FROM VerificacionesAfirmacion')
        with patch.dict(os.environ,{'GEMINI_API_KEY':''}),patch.object(client,'request_claims') as send:
            self.assertEqual(analysis.run_verification(self.database,self.ids['A1'],progress=lambda message:None),(identifier,False))
        send.assert_not_called()
        self.assertEqual(self.rows('SELECT * FROM VerificacionesAfirmacion'),before)

    def test_failed_retry_keeps_the_prior_successful_verdict_and_coverage(self):
        self.run_fake()
        with patch.object(client,'request_claims',side_effect=client.AIError('Timeout')),self.assertRaises(client.AIError):
            analysis.run_verification(self.database,self.ids['A1'],force=True,progress=lambda message:None)
        coverage = self.coverage()
        self.assertEqual((coverage['evaluadas'],coverage['resueltas'],coverage['revisados']),(1,1,1))
        self.assertEqual(coverage['intentos_error'],1)
        run = analysis.verification_history(self.database,self.ids['A1'])[0]
        self.assertIsNone(analysis._account_for_run(run)['costo_estimado']['total'])

    def test_changed_context_invalidates_cache_and_previous_metrics_but_keeps_history(self):
        self.run_fake()
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("UPDATE BloquesCandidatosAfirmacion SET pertinencia='no_pertinente' WHERE afirmacion_id=? AND bloque_id=?",
                               (self.ids['A1'],self.other['bloque_id']))
        coverage = self.coverage()
        self.assertEqual((coverage['evaluadas'],coverage['revisados']),(0,0))
        self.assertEqual(coverage['intentos_desactualizados'],1)
        self.run_fake()
        self.assertEqual(len(analysis.verification_history(self.database,self.ids['A1'])),2)

    def test_source_change_during_request_rejects_the_whole_result(self):
        def change(*args):
            with closing(open_database(self.database)) as connection,connection:
                connection.execute('UPDATE Bloques SET texto=? WHERE bloque_id=?',('Changed source',self.block['bloque_id']))
            return self.response,{'uso':{'totalTokenCount':100}}
        with patch.object(client,'request_claims',side_effect=change),self.assertRaisesRegex(ValueError,'cambiaron'):
            analysis.run_verification(self.database,self.ids['A1'],progress=lambda message:None)
        self.assertFalse(self.rows('SELECT * FROM CitasVerificacion'))
        self.assertEqual(self.rows('SELECT estado FROM VerificacionesAfirmacion')[0]['estado'],'error')
        self.assertEqual(self.coverage()['evaluadas'],0)

    def test_missing_key_and_oversized_input_never_start_an_attempt_or_request(self):
        with patch.dict(os.environ,{'GEMINI_API_KEY':''}),patch.object(client,'request_claims') as send,self.assertRaises(ValueError):
            analysis.run_verification(self.database,self.ids['A1'],progress=lambda message:None)
        send.assert_not_called()
        with patch.object(client,'MAX_INPUT_CHARACTERS',10),patch.object(client,'request_claims') as send,self.assertRaises(ValueError):
            analysis.run_verification(self.database,self.ids['A1'],progress=lambda message:None)
        send.assert_not_called()
        self.assertFalse(self.rows('SELECT * FROM VerificacionesAfirmacion'))

    def test_interrupt_closes_attempt_and_releases_lock_without_assuming_zero_cost(self):
        with patch.object(client,'request_claims',side_effect=KeyboardInterrupt()),self.assertRaises(KeyboardInterrupt):
            analysis.run_verification(self.database,self.ids['A1'],progress=lambda message:None)
        run = analysis.verification_history(self.database,self.ids['A1'])[0]
        self.assertEqual(run['estado'],'error')
        self.assertIsNone(analysis._account_for_run(run)['tokens']['total'])
        self.assertFalse(list(self.root.glob('runtime/ia/*.lock')))

    def test_live_lock_prevents_recovery_and_duplicate_requests_even_with_force(self):
        def pending(*args):
            self.assertFalse(analysis.recover_interrupted_verifications(self.database,self.analysis_id))
            with self.assertRaisesRegex(ValueError,'en proceso'):
                analysis.run_verification(self.database,self.ids['A1'],force=True,progress=lambda message:None)
            return self.response,{}
        with patch.object(client,'request_claims',side_effect=pending) as send:
            analysis.run_verification(self.database,self.ids['A1'],progress=lambda message:None)
        send.assert_called_once()

    def test_hard_process_exit_is_recovered_without_network(self):
        script = """import os,sys
from ia_integration import analysis,client
client.request_claims=lambda *args: os._exit(0)
analysis.run_verification(sys.argv[1],sys.argv[2],progress=lambda message:None)
"""
        subprocess.run([sys.executable,'-B','-X','utf8','-c',script,str(self.database),self.ids['A1']],
                       cwd=Path(__file__).resolve().parents[1],capture_output=True,check=True,timeout=15)
        self.assertEqual(self.rows('SELECT estado FROM VerificacionesAfirmacion')[0]['estado'],'en_proceso')
        with patch.object(client,'request_claims') as send:
            self.assertEqual(len(analysis.recover_interrupted_verifications(self.database,self.analysis_id)),1)
        send.assert_not_called()
        self.assertEqual(self.rows('SELECT estado FROM VerificacionesAfirmacion')[0]['estado'],'error')
        self.assertEqual(self.coverage()['revisados'],0)

    def test_deleting_parent_during_request_does_not_resurrect_verification(self):
        def deleted(*args):
            analysis.delete_analyses(self.database,1,self.analysis_id)
            return self.response,{}
        with patch.object(client,'request_claims',side_effect=deleted),self.assertRaisesRegex(ValueError,'ya no está disponible'):
            analysis.run_verification(self.database,self.ids['A1'],progress=lambda message:None)
        for table in ('AnalisisSemanticos','Afirmaciones','VerificacionesAfirmacion','RevisionBloques','CitasVerificacion'):
            self.assertFalse(self.rows(f'SELECT * FROM {table}'))

    def test_deleting_analysis_and_project_backs_up_complete_verification_history(self):
        self.run_fake()
        summary = analysis.analysis_deletion_summary(self.database,1,self.analysis_id)
        self.assertEqual(summary['registros']['VerificacionesAfirmacion'],1)
        self.assertEqual(summary['registros']['RevisionBloques'],2)
        self.assertEqual(summary['registros']['CitasVerificacion'],1)
        result = delete_project(self.database,1)
        with closing(sqlite3.connect(Path(result['respaldo'])/'database.db')) as connection:
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM VerificacionesAfirmacion').fetchone()[0],1)
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM CitasVerificacion').fetchone()[0],1)
        for table in ('Proyectos','VerificacionesAfirmacion','RevisionBloques','CitasVerificacion'):
            self.assertFalse(self.rows(f'SELECT * FROM {table}'))

    def test_foreign_structure_blocks_are_rejected_by_schema_and_validation(self):
        self.run_fake()
        with closing(open_database(self.database)) as connection,connection:
            connection.execute('UPDATE Papers SET contenido=?',(json.dumps(source_payload('new')),))
        other,_ = generate_for_paper(self.database,1)
        foreign = self.rows('SELECT bloque_id FROM Bloques WHERE estructura_id=? LIMIT 1',(other['estructura_id'],))[0]['bloque_id']
        with closing(open_database(self.database)) as connection,self.assertRaises(sqlite3.IntegrityError):
            connection.execute('UPDATE RevisionBloques SET bloque_id=? WHERE bloque_id=?',(foreign,self.block['bloque_id']))
        response = deepcopy(self.response); response['bloques_consultados'] = [foreign]
        with self.assertRaises(ValueError):
            analysis.validate_verification(response,self.context)

    def test_quote_insert_failure_rolls_back_review_flags_and_closes_attempt(self):
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("CREATE TRIGGER reject_citation BEFORE INSERT ON CitasVerificacion BEGIN SELECT RAISE(ABORT,'Test'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.run_fake()
        self.assertFalse(self.rows('SELECT * FROM CitasVerificacion'))
        self.assertFalse(any(r['estado']=='Revisado' for r in self.rows('SELECT * FROM RevisionBloques')))
        self.assertEqual(self.coverage()['evaluadas'],0)

    def test_menu_runs_phase2_from_paper_and_shows_coverage_without_repeating_phase1(self):
        choices = ['1','f','A1','n','s','0','0','0','0']
        with patch('builtins.input',side_effect=choices),patch('ui.database_viewer._print_paginated',return_value=True) as display,patch.object(
                client,'request_claims',return_value=(self.response,{})) as send:
            analysis.show_ai_menu(self.database)
        send.assert_called_once()
        self.assertEqual(send.call_args.args[0]['fase'],2)
        self.assertEqual(send.call_args.args[2],analysis.VERIFICATION_SCHEMA)
        self.assertTrue(any('VERIFICACIÓN PROVISIONAL' in call.args[0] for call in display.call_args_list))
        self.assertIn('CONTROL DE COBERTURA',self.output.getvalue())
        self.assertEqual(len(analysis.list_analyses(self.database,1)),1)

    def test_menu_cancellation_and_count_tokens_never_generate(self):
        with patch('builtins.input',side_effect=['n','n','0']),patch.object(client,'request_claims') as send:
            analysis._show_verification_claim(self.database,self.ids['A1'])
        send.assert_not_called()
        with patch('builtins.input',side_effect=['c','0']),patch.object(client,'request_claims') as send,patch.object(
                client,'urlopen',return_value=io.BytesIO(b'{"totalTokens":1234}')) as count:
            analysis._show_verification_claim(self.database,self.ids['A1'])
        send.assert_not_called(); count.assert_called_once()
        self.assertIn('1,234',self.output.getvalue())
        self.assertFalse(self.rows('SELECT * FROM VerificacionesAfirmacion'))

    def test_batch_requires_confirmation_sends_each_claim_once_and_skips_completed(self):
        def respond(context,*args):
            response=deepcopy(self.response)
            response['afirmacion_id']=context['afirmacion_id']
            return response,{}
        with patch('builtins.input',side_effect=['t','n','0']),patch.object(client,'request_claims') as send:
            analysis.show_verification_menu(self.database,self.analysis_id)
        send.assert_not_called()
        with patch('builtins.input',side_effect=['t','s','t','0']),patch('ui.console_formatting.pause_screen'),patch.object(
                client,'request_claims',side_effect=respond) as send:
            analysis.show_verification_menu(self.database,self.analysis_id)
        self.assertEqual(send.call_count,2)
        self.assertEqual({call.args[0]['afirmacion_id'] for call in send.call_args_list},set(self.ids.values()))
        self.assertEqual(self.coverage()['evaluadas'],2)
        self.assertEqual(self.coverage()['revisados'],1)
        self.assertIn('COSTO',self.output.getvalue().upper())

    def test_batch_stops_at_first_failure_and_leaves_other_claim_pending(self):
        with patch('builtins.input',side_effect=['t','s','0']),patch('ui.console_formatting.pause_screen'),patch.object(
                client,'request_claims',side_effect=client.AIError('Simulated timeout')) as send:
            analysis.show_verification_menu(self.database,self.analysis_id)
        send.assert_called_once()
        self.assertEqual(len(self.rows('SELECT * FROM VerificacionesAfirmacion')),1)
        self.assertFalse(analysis.verification_history(self.database,self.ids['A2']))
        self.assertEqual(self.coverage()['evaluadas'],0)

    def test_context_changed_after_confirmation_is_not_sent_or_charged(self):
        approved=deepcopy(self.context)
        with closing(open_database(self.database)) as connection,connection:
            connection.execute('UPDATE Bloques SET texto=? WHERE bloque_id=?',('Changed',self.block['bloque_id']))
        with patch.object(client,'request_claims') as send,self.assertRaisesRegex(ValueError,'confirmación'):
            analysis.run_verification(self.database,self.ids['A1'],expected_context=approved,progress=lambda message:None)
        send.assert_not_called()
        self.assertFalse(self.rows('SELECT * FROM VerificacionesAfirmacion'))

    def test_pending_request_does_not_inflate_coverage(self):
        def pending(*args):
            coverage=self.coverage()
            self.assertEqual((coverage['revisados'],coverage['evaluadas'],coverage['resueltas']),(0,0,0))
            self.assertTrue(all(row['estado']=='Pendiente' for row in self.rows('SELECT * FROM RevisionBloques')))
            return self.response,{}
        with patch.object(client,'request_claims',side_effect=pending):
            analysis.run_verification(self.database,self.ids['A1'],progress=lambda message:None)

    def test_block_tracking_menu_filters_states_and_has_claim_and_pass_references(self):
        self.run_fake()
        with patch('builtins.input',side_effect=['b','r','0']),patch('ui.database_viewer._print_paginated',return_value=True) as display:
            analysis.show_verification_menu(self.database,self.analysis_id)
        table=display.call_args.args[0]
        self.assertIn('Revisado',table)
        self.assertIn('A1',table)
        self.assertIn('/P1',table)

    def test_completed_analysis_deletion_removes_phase2_children_after_backing_them_up(self):
        self.run_fake()
        summary=analysis.analysis_deletion_summary(self.database,1,self.analysis_id)
        result=analysis.delete_analyses(self.database,1,self.analysis_id,expected=summary)
        for table in ('VerificacionesAfirmacion','RevisionBloques','CitasVerificacion'):
            self.assertFalse(self.rows(f'SELECT * FROM {table}'))
        with closing(sqlite3.connect(Path(result['respaldo'])/'database.db')) as connection:
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM CitasVerificacion').fetchone()[0],1)

    def test_new_verdict_and_model_create_passes_and_history_keeps_previous_citations(self):
        self.run_fake()
        response=with_logic({**self.response,'veredicto':'Contradicted'})
        self.run_fake(response,force=True)
        self.run_fake(model='gemini-test-other')
        history=analysis.verification_history(self.database,self.ids['A1'])
        self.assertEqual([run['pasada'] for run in history],[3,2,1])
        self.assertEqual([run['veredicto'] for run in history],['Verified','Contradicted','Verified'])
        self.assertEqual(self.rows('SELECT COUNT(*) AS n FROM CitasVerificacion')[0]['n'],3)
        self.assertEqual(self.coverage()['evaluadas'],1)

    def test_accepting_candidate_manually_keeps_same_evidence_context_and_cached_result(self):
        self.run_fake()
        analysis.review_initial_claim(self.database,self.analysis_id,'A1',block_id=self.block['bloque_id'],relevance='pertinente')
        self.assertEqual(analysis.prepare_verification_context(self.database,self.ids['A1']),self.context)
        with patch.object(client,'request_claims') as send:
            analysis.run_verification(self.database,self.ids['A1'],progress=lambda message:None)
        send.assert_not_called()
        self.assertEqual(self.coverage()['evaluadas'],1)

    def test_empty_block_cannot_be_counted_as_reviewed(self):
        context=deepcopy(self.context)
        next(b for b in context['bloques'] if b['bloque_id']==self.block['bloque_id'])['texto']=' '
        response=self.cannot_assess()
        response['bloques_consultados']=[self.block['bloque_id']]
        with self.assertRaisesRegex(ValueError,'sin texto'):
            analysis.validate_verification(response,context)

    def test_usage_is_preserved_when_provider_cannot_finish_json(self):
        error=client.AIError('Respuesta incompleta',metadata={'uso':{'promptTokenCount':1000,'candidatesTokenCount':100,'totalTokenCount':1100}})
        with patch.object(client,'request_claims',side_effect=error),self.assertRaises(client.AIError):
            analysis.run_verification(self.database,self.ids['A1'],progress=lambda message:None)
        run=analysis.verification_history(self.database,self.ids['A1'])[0]
        self.assertEqual(analysis._account_for_run(run)['tokens']['total'],1100)
        self.assertEqual(self.coverage()['evaluadas'],0)


if __name__=='__main__':
    unittest.main()
