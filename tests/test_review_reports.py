"""Expedientes locales, trazabilidad, instantáneas y HTML sin llamadas a Gemini."""

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

import initialize
from ia_integration import analysis,client,complementary
from services import review_report as reports
from storage.repository import open_database
from ui import review_report_viewer
import test_ia_phase2 as phase2_tests
from verification_fixtures import with_logic


class ReviewReportTests(unittest.TestCase):
    setUp=phase2_tests.VerificationTests.setUp
    rows=phase2_tests.VerificationTests.rows
    run_fake=phase2_tests.VerificationTests.run_fake
    cannot_assess=phase2_tests.VerificationTests.cannot_assess

    def evaluated(self):
        self.run_fake()
        self.run_fake(response=self.cannot_assess(),claim='A2')

    def test_metrics_use_unique_blocks_current_verdicts_and_explicit_denominators(self):
        self.evaluated()
        report=reports.build_dossier(self.database,1)
        overview=report['resumen_general']
        self.assertEqual(overview['total_afirmaciones'],2)
        self.assertEqual(overview['distribucion_veredictos'],{'Verified':1,'Contradicted':0,'Cannot be assessed':1,'Sin veredicto vigente':0})
        self.assertEqual(overview['verificacion']['porcentaje'],100)
        self.assertEqual(overview['resolucion']['porcentaje'],50)
        self.assertEqual(overview['cobertura_documental_verificacion']['numerador'],1)
        self.assertEqual(overview['cobertura_documental_verificacion']['denominador'],len(self.rows('SELECT * FROM Bloques')))

    def test_export_uses_no_api_key_network_model_or_database_writes(self):
        self.evaluated()
        before=self.database.read_bytes()
        with patch.dict(os.environ,{'GEMINI_API_KEY':''}),patch.object(client,'request_claims',side_effect=AssertionError('No AI')),patch.object(
                client,'urlopen',side_effect=AssertionError('No HTTPS')),patch.object(client,'count_tokens',side_effect=AssertionError('No token call')):
            result=reports.export_dossiers(self.database,1)
        self.assertEqual(self.database.read_bytes(),before)
        self.assertEqual(result['llamadas_ia'],0)
        self.assertTrue(Path(result['indice']).is_file())
        self.assertTrue(Path(result['expedientes'][0]['json']).is_file())
        self.assertTrue(Path(result['expedientes'][0]['html']).is_file())

    def test_citations_keep_paper_structure_page_section_block_and_literal_offsets(self):
        self.run_fake()
        claim=reports.build_dossier(self.database,1)['afirmaciones'][0]
        citation=claim['evidencias']['favorables'][0]
        location=citation['ubicacion']
        self.assertEqual(location['paper_id'],1)
        self.assertEqual(location['bloque_id'],self.block['bloque_id'])
        self.assertEqual(location['pagina'],self.block['pagina'])
        self.assertTrue(location['seccion'])
        self.assertTrue(citation['literal_comprobado'])
        self.assertEqual(self.block['texto'][location['inicio_caracter']:location['fin_caracter']],citation['fragmento_original'])
        self.assertEqual(claim['origenes'][0]['ubicacion']['pagina'],1)
        self.assertIsNone(claim['origenes'][0]['ubicacion']['bloque_id'])

    def test_report_preserves_recorded_individual_evidence_polarity(self):
        self.run_fake()
        evidence=reports.build_dossier(self.database,1)['afirmaciones'][0]['evidencias']
        self.assertEqual(len(evidence['favorables']),1)
        self.assertEqual(evidence['contradictorias'],[])
        self.assertEqual(evidence['sin_polaridad_registrada'],[])
        self.assertEqual(evidence['favorables'][0]['clasificacion'],'Supporting')
        self.assertEqual(evidence['favorables'][0]['veredicto_de_la_evaluacion'],'Verified')

    def test_latest_failed_attempt_does_not_replace_a_valid_verdict(self):
        self.run_fake()
        with patch.object(client,'request_claims',side_effect=client.AIError('Simulated failure')),self.assertRaises(client.AIError):
            analysis.run_verification(self.database,self.ids['A1'],force=True,progress=lambda m:None)
        claim=reports.build_dossier(self.database,1)['afirmaciones'][0]
        self.assertEqual(claim['veredicto_final'],'Verified')
        self.assertEqual([v['estado'] for v in claim['historial']],['error','completado'])
        self.assertEqual(claim['verificacion_vigente_id'],claim['historial'][1]['verificacion_id'])

    def test_changed_context_keeps_previous_citations_historical_and_marks_pending(self):
        self.run_fake()
        with closing(open_database(self.database)) as c,c:
            c.execute("UPDATE BloquesCandidatosAfirmacion SET pertinencia='no_pertinente' WHERE bloque_id=?",(self.block['bloque_id'],))
        report=reports.build_dossier(self.database,1)
        claim=report['afirmaciones'][0]
        self.assertIsNone(claim['veredicto_final'])
        self.assertEqual(claim['estado'],'pendiente_actualizacion')
        self.assertFalse(claim['historial'][0]['contexto_vigente'])
        self.assertTrue(claim['historial'][0]['evidencias'][0]['literal_comprobado'])
        self.assertEqual(report['resumen_general']['verificacion']['numerador'],0)

    def test_inconsistent_saved_citation_is_reported_and_excluded_from_current_metrics(self):
        self.run_fake()
        with closing(open_database(self.database)) as c,c:
            c.execute("UPDATE CitasVerificacion SET fragmento_original='Invented fragment'")
        report=reports.build_dossier(self.database,1)
        self.assertEqual(report['afirmaciones'][0]['estado'],'trazabilidad_inconsistente')
        self.assertIsNone(report['afirmaciones'][0]['veredicto_final'])
        self.assertTrue(report['inconsistencias_y_pendientes']['alertas_trazabilidad'])
        self.assertEqual(report['resumen_general']['cobertura_documental_verificacion']['numerador'],0)

    def test_missing_archived_citation_is_detected_against_the_original_response(self):
        self.run_fake()
        with closing(open_database(self.database)) as c,c:
            c.execute('DELETE FROM CitasVerificacion')
        report=reports.build_dossier(self.database,1)
        self.assertIsNone(report['afirmaciones'][0]['veredicto_final'])
        self.assertTrue(report['inconsistencias_y_pendientes']['alertas_trazabilidad'])

    def test_contradictions_insufficient_evidence_and_pending_claims_are_separate(self):
        response=with_logic({**self.response,'veredicto':'Contradicted'})
        self.run_fake(response=response)
        pending=reports.build_dossier(self.database,1)['inconsistencias_y_pendientes']
        self.assertEqual(pending['contradicciones_detectadas'],['A1'])
        self.assertEqual(pending['evidencia_insuficiente'],[])
        self.assertEqual([c['id'] for c in pending['afirmaciones_pendientes']],['A2'])
        self.assertTrue(pending['bloques_pendientes_o_error'])

    def test_html_escapes_paper_text_quotes_and_claims(self):
        with closing(open_database(self.database)) as c,c:
            c.execute("UPDATE Afirmaciones SET afirmacion='<script>alert(1)</script> & 001'")
            c.execute("UPDATE EstructurasPaper SET titulo_documento='<img src=x onerror=alert(1)>'")
        text=reports.render_html(reports.build_dossier(self.database,1))
        self.assertNotIn('<script>',text)
        self.assertNotIn('<img src=x',text)
        self.assertIn('&lt;script&gt;',text)
        self.assertIn('&lt;img src=x',text)
        self.assertIn('001',text)
        self.assertNotIn('cdn.',text)

    def test_manifest_hashes_and_report_fingerprint_match_written_utf8_files(self):
        result=reports.export_dossiers(self.database,1)
        root=Path(result['directorio'])
        manifest=json.loads((root/'manifest.json').read_text(encoding='utf-8'))
        for item in manifest['archivos']:
            self.assertEqual(hashlib.sha256((root/item['ruta']).read_bytes()).hexdigest(),item['sha256'])
        data=json.loads(Path(result['expedientes'][0]['json']).read_text(encoding='utf-8'))
        digest=data.pop('huella_contenido_sha256')
        self.assertEqual(hashlib.sha256(analysis._json(data).encode('utf-8')).hexdigest(),digest)

    def test_repeated_export_preserves_previous_reports(self):
        first=reports.export_dossiers(self.database,1)
        original=Path(first['expedientes'][0]['json']).read_bytes()
        second=reports.export_dossiers(self.database,1)
        self.assertNotEqual(first['directorio'],second['directorio'])
        self.assertEqual(Path(first['expedientes'][0]['json']).read_bytes(),original)

    def test_incomplete_output_is_not_published_when_a_file_write_fails(self):
        write=Path.write_text
        def fail(path,*args,**kwargs):
            if path.name=='expediente.html':
                raise OSError('Simulated export failure')
            return write(path,*args,**kwargs)
        with patch.object(Path,'write_text',fail),self.assertRaises(OSError):
            reports.export_dossiers(self.database,1)
        self.assertEqual(list((self.root/'outputs').iterdir()),[])

    def test_automatic_selection_prefers_nonempty_finished_analysis_and_can_be_overridden(self):
        independent=complementary.ensure_review(self.database,1)
        self.assertEqual(reports.build_dossier(self.database,1)['analisis']['analisis_id'],self.analysis_id)
        empty=reports.build_dossier(self.database,1,independent)
        self.assertEqual(empty['resumen_general']['total_afirmaciones'],0)
        self.assertEqual(empty['analisis']['analisis_id'],independent)
        self.assertTrue(empty['inconsistencias_y_pendientes']['bloques_pendientes_o_error'])

    def test_unprocessed_claims_can_be_exported_without_creating_a_verification(self):
        before=self.rows('SELECT * FROM VerificacionesAfirmacion')
        report=reports.build_dossier(self.database,1)
        self.assertEqual(report['resumen_general']['distribucion_veredictos']['Sin veredicto vigente'],2)
        self.assertEqual(self.rows('SELECT * FROM VerificacionesAfirmacion'),before)

    def test_wrong_paper_or_analysis_ids_are_rejected_without_creating_outputs(self):
        for paper_id,analysis_id in ((99999,None),(1,99999),(True,None),(1,True)):
            with self.subTest(paper_id=paper_id,analysis_id=analysis_id),self.assertRaises(ValueError):
                reports.export_dossiers(self.database,paper_id,analysis_id)
        self.assertFalse((self.root/'outputs').exists())

    def test_collection_summary_contains_only_requested_analysis_per_paper(self):
        result=reports.export_dossiers(self.database)
        summary=json.loads(Path(result['resumen_json']).read_text(encoding='utf-8'))
        self.assertEqual(summary['papers_generados'],1)
        self.assertEqual(summary['afirmaciones_totales'],2)
        self.assertEqual(summary['expedientes'][0]['analisis_id'],self.analysis_id)
        self.assertEqual(summary['llamadas_ia'],0)

    def test_collection_exports_a_separate_dossier_for_each_paper_and_marks_missing_analysis(self):
        from services.structure_service import generate_for_paper
        with closing(open_database(self.database)) as c,c:
            content=c.execute('SELECT contenido FROM Papers WHERE id=1').fetchone()[0]
            c.execute("INSERT INTO Papers(project_id,archivo,ruta,contenido) VALUES (1,'second.pdf',?,?)",(str(self.root/'second.pdf'),content))
        generate_for_paper(self.database,2)
        result=reports.export_dossiers(self.database)
        self.assertEqual({r['paper_id'] for r in result['expedientes']},{1,2})
        second=next(r for r in result['expedientes'] if r['paper_id']==2)
        data=json.loads(Path(second['json']).read_text(encoding='utf-8'))
        self.assertEqual(data['analisis']['estado'],'sin_analisis')
        self.assertEqual(data['afirmaciones'],[])
        self.assertTrue(data['inconsistencias_y_pendientes']['bloques_pendientes_o_error'])
        self.assertEqual(json.loads(Path(result['resumen_json']).read_text(encoding='utf-8'))['papers_generados'],2)
        with self.assertRaises(ValueError):
            reports.build_dossier(self.database,2,self.analysis_id)

    def test_report_menu_exports_selected_analysis_without_opening_browser_automatically(self):
        with patch('ui.review_report_viewer.clear_screen'),patch('builtins.input',return_value=''),patch.object(
                review_report_viewer.webbrowser,'open') as browser,patch.object(client,'request_claims') as send:
            review_report_viewer.show_report_menu(self.database,analysis_id=self.analysis_id)
        browser.assert_not_called(); send.assert_not_called()
        self.assertEqual(len(list((self.root/'outputs').glob('revision_*'))),1)

    def test_main_menu_option_ten_opens_the_report_menu(self):
        with patch.object(initialize,'load_dataset_root',return_value=None),patch.object(initialize,'clear_screen'),patch.object(
                initialize,'show_report_menu') as menu,patch('builtins.input',side_effect=['10','0']):
            initialize.main()
        menu.assert_called_once_with(initialize.DATABASE_PATH)


if __name__=='__main__':
    unittest.main()
