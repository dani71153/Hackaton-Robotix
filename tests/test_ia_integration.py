"""Afirmaciones, citas y errores de API con bases temporales y sin consumo real."""

from contextlib import closing, redirect_stdout
from copy import deepcopy
from datetime import date
from decimal import Decimal
import io
import json
import os
from pathlib import Path
import _thread
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import threading
from time import monotonic
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

import initialize
from ia_integration import analysis, client
from services.project_service import delete_project, get_project_summary
from services.structure_service import generate_for_paper
from storage.repository import open_database
from test_structure import source_payload, block


class AIIntegrationTests(unittest.TestCase):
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

        self.quote=self.fragment
        self.block={'bloque_id': self.candidate}

    def rows(self, sql, parameters=()):
        with closing(open_database(self.database)) as connection:
            return [dict(row) for row in connection.execute(sql, parameters)]

    def run_fake(self, response=None, **options):
        with patch.object(client, 'request_claims', return_value=(response if response is not None else self.response,
                {'response_id': 'fake', 'uso': {'totalTokenCount': 100}})) as send:
            result = analysis.run_analysis(self.database, 1, progress=lambda message: None, **options)
        return result, send

    def document_snapshot(self):
        return {name: self.rows(f'SELECT * FROM {name} ORDER BY rowid') for name in (
            'Proyectos', 'Papers', 'Data', 'Supplements', 'EstructurasPaper', 'Secciones',
            'Bloques', 'ExtraccionesTabla', 'TablasArchivadas')}

    def test_cache_needs_no_key_and_does_not_call_the_provider_or_change_reviews(self):
        (identifier, _), _ = self.run_fake()
        with closing(open_database(self.database)) as connection, connection:
            connection.execute("UPDATE Afirmaciones SET utilidad='util'")
        with patch.dict(os.environ, {'GEMINI_API_KEY': ''}), patch.object(client, 'request_claims') as send:
            self.assertEqual(analysis.run_analysis(self.database, 1, progress=lambda message: None), (identifier, False))
        send.assert_not_called()
        self.assertEqual(self.rows('SELECT utilidad FROM Afirmaciones')[0]['utilidad'], 'util')

    def test_model_prompt_and_explicit_retry_create_separate_analyses(self):
        self.run_fake()
        self.run_fake(model='gemini-test-other')
        with patch.object(analysis, 'PROMPT_VERSION', 'next'):
            self.run_fake()
        self.run_fake(force=True)
        self.assertEqual(len(self.rows('SELECT * FROM AnalisisSemanticos')), 4)




    def test_missing_key_and_oversized_context_do_not_start_a_request(self):
        with patch.dict(os.environ, {'GEMINI_API_KEY': ''}), patch.object(client, 'request_claims') as send:
            with self.assertRaisesRegex(ValueError, 'GEMINI_API_KEY'):
                analysis.run_analysis(self.database, 1, progress=lambda message: None)
            send.assert_not_called()
        with patch.object(client, 'MAX_INPUT_CHARACTERS', 10), patch.object(client, 'request_claims') as send:
            with self.assertRaisesRegex(ValueError, 'límite'):
                analysis.run_analysis(self.database, 1, progress=lambda message: None)
            send.assert_not_called()
        self.assertFalse(self.rows('SELECT * FROM AnalisisSemanticos'))

    def test_failed_request_has_one_attempt_and_keeps_prior_analysis(self):
        self.run_fake()
        with patch.object(client, 'request_claims', side_effect=client.AIError('Gemini indicó un límite de uso.')) as send:
            with self.assertRaisesRegex(ValueError, 'límite de uso'):
                analysis.run_analysis(self.database, 1, force=True, progress=lambda message: None)
        send.assert_called_once()
        runs = self.rows('SELECT * FROM AnalisisSemanticos ORDER BY analisis_id')
        self.assertEqual([run['estado'] for run in runs], ['completado', 'error'])
        self.assertIn('límite de uso', runs[1]['error'])
        self.assertNotIn('test-not-a-real-key', runs[1]['error'])
        self.assertEqual(len(self.rows('SELECT * FROM Afirmaciones')), 1)


    def test_references_cannot_cross_structure_boundaries(self):
        self.run_fake()
        with closing(open_database(self.database)) as connection, connection:
            connection.execute('UPDATE Papers SET contenido=?', (json.dumps(source_payload('new')),))
        other, _ = generate_for_paper(self.database, 1)
        foreign_block = self.rows('SELECT bloque_id FROM Bloques WHERE estructura_id=? LIMIT 1', (other['estructura_id'],))[0]['bloque_id']
        with closing(open_database(self.database)) as connection:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute('UPDATE BloquesCandidatosAfirmacion SET bloque_id=?', (foreign_block,))

    def test_project_deletion_backs_up_analysis_and_removes_children(self):
        self.run_fake()
        summary = get_project_summary(self.database, 1)
        self.assertEqual(summary['registros']['AnalisisSemanticos'], 1)
        self.assertEqual(summary['registros']['BloquesCandidatosAfirmacion'], 1)
        result = delete_project(self.database, 1, expected=summary)
        for table in ('Proyectos', 'Papers', 'AnalisisSemanticos', 'Afirmaciones', 'BloquesCandidatosAfirmacion'):
            self.assertFalse(self.rows(f'SELECT * FROM {table}'))
        with closing(sqlite3.connect(Path(result['respaldo']) / 'database.db')) as connection:
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM Afirmaciones').fetchone()[0], 1)


    def test_delete_one_analysis_backs_up_mixed_sources_and_preserves_other_runs_and_documents(self):
        response = deepcopy(self.response)
        response['afirmaciones'][0]['bloques_relacionados'].append(self.context['indice_bloques'][0]['bloque_id'])
        (first, _), _ = self.run_fake(response)
        (second, _), _ = self.run_fake(force=True)
        before = self.document_snapshot()
        other = next(run for run in analysis.list_analyses(self.database, 1) if run['analisis_id'] == second)
        summary = analysis.analysis_deletion_summary(self.database, 1, first)
        self.assertEqual(summary['registros'], {'AnalisisSemanticos': 1, 'Afirmaciones': 1,
            'BloquesCandidatosAfirmacion': 2,'VerificacionesAfirmacion':0,'RevisionBloques':0,'CitasVerificacion':0,
            'ExtraccionesBloqueIA':0,'OrigenesAfirmacion':0,'SolicitudesExtraccionIA':0,
            'RevisionesComplementarias':0,'HallazgosComplementarios':0,'RelacionesComplementarias':0,'SolicitudesRevisionComplementaria':0})
        result = analysis.delete_analyses(self.database, 1, first, expected=summary)
        self.assertEqual(analysis.list_analyses(self.database, 1), [other])
        self.assertEqual(self.document_snapshot(), before)
        self.assertFalse(self.rows('PRAGMA foreign_key_check'))
        backup = Path(result['respaldo'])
        self.assertEqual(json.loads((backup / 'respaldo.json').read_text(encoding='utf-8'))['ids'], [first])
        with closing(sqlite3.connect(backup / 'database.db')) as saved:
            self.assertEqual(saved.execute('SELECT COUNT(*) FROM AnalisisSemanticos').fetchone()[0], 2)
            self.assertEqual(saved.execute('SELECT COUNT(*) FROM BloquesCandidatosAfirmacion').fetchone()[0], 3)


    def test_delete_rejects_a_run_belonging_to_another_paper(self):
        (run_id, _), _ = self.run_fake()
        with closing(open_database(self.database)) as connection, connection:
            connection.execute("INSERT INTO Papers(project_id,archivo,ruta,contenido) VALUES (1,'other.pdf',?,?)",
                               (str(self.root / 'other.pdf'), json.dumps(self.payload)))
        with self.assertRaises(ValueError):
            analysis.delete_analyses(self.database, 2, run_id)
        self.assertEqual(len(analysis.list_analyses(self.database, 1)), 1)
        self.assertFalse((self.root / 'backups').exists())

    def test_history_deletion_covers_versions_and_errors_and_preserves_other_project(self):
        self.run_fake()
        payload = deepcopy(self.payload)
        payload['sha256'] = 'c'*64
        with closing(open_database(self.database)) as connection, connection:
            connection.execute('UPDATE Papers SET contenido=? WHERE id=1', (json.dumps(payload),))
        generate_for_paper(self.database,1)
        context = analysis.prepare_context(self.database,1)
        response = deepcopy(self.response)
        response['afirmaciones'][0]['bloques_relacionados'] = [context['indice_bloques'][-1]['bloque_id']]
        self.run_fake(response)
        with patch.object(client,'request_claims',side_effect=client.AIError('Simulated failure')), self.assertRaises(client.AIError):
            analysis.run_analysis(self.database,1,force=True,progress=lambda message:None)
        with closing(open_database(self.database)) as connection, connection:
            connection.execute("INSERT INTO Proyectos(nombre,ruta) VALUES ('Other',?)", (str(self.root/'other'),))
            connection.execute("INSERT INTO Papers(project_id,archivo,ruta,contenido) VALUES (2,'paper.pdf',?,?)",
                               (str(self.root/'other'/'paper.pdf'),json.dumps(self.payload)))
        generate_for_paper(self.database,2)
        other_context = analysis.prepare_context(self.database,2)
        response['afirmaciones'][0]['bloques_relacionados'] = [other_context['indice_bloques'][-1]['bloque_id']]
        with patch.object(client,'request_claims',return_value=(response,{})):
            analysis.run_analysis(self.database,2,progress=lambda message:None)
        other = analysis.list_analyses(self.database,2)
        documents = self.document_snapshot()
        summary = analysis.analysis_deletion_summary(self.database,1)
        self.assertEqual(summary['registros']['AnalisisSemanticos'],3)
        self.assertEqual(len({run['estructura_id'] for run in analysis.list_analyses(self.database,1)}),2)
        analysis.delete_analyses(self.database,1,expected=summary)
        self.assertFalse(analysis.list_analyses(self.database,1))
        self.assertEqual(analysis.list_analyses(self.database,2),other)
        self.assertEqual(self.document_snapshot(),documents)
        self.assertEqual(len(self.rows('SELECT * FROM Afirmaciones')),1)
        delete_project(self.database,1)
        self.assertEqual(analysis.list_analyses(self.database,2),other)
        self.assertEqual(len(self.rows('SELECT * FROM BloquesCandidatosAfirmacion')),1)
        self.assertFalse(self.rows('PRAGMA foreign_key_check'))

    def test_delete_rejects_changes_after_preview_before_creating_a_backup(self):
        self.run_fake()
        summary = analysis.analysis_deletion_summary(self.database, 1)
        with closing(open_database(self.database)) as connection, connection:
            connection.execute("UPDATE Afirmaciones SET utilidad='util'")
        with self.assertRaisesRegex(ValueError, 'cambiaron'):
            analysis.delete_analyses(self.database, 1, expected=summary)
        self.assertEqual(len(analysis.list_analyses(self.database, 1)), 1)
        self.assertFalse((self.root / 'backups').exists())

    def test_backup_manifest_failure_prevents_deletion(self):
        self.run_fake()
        before = {name: self.rows(f'SELECT * FROM {name}') for name in ('AnalisisSemanticos', 'Afirmaciones', 'BloquesCandidatosAfirmacion')}
        with patch.object(Path, 'write_text', side_effect=OSError('Backup unavailable')):
            with self.assertRaises(OSError):
                analysis.delete_analyses(self.database, 1)
        for name, rows in before.items():
            self.assertEqual(self.rows(f'SELECT * FROM {name}'), rows)

    def test_delete_failure_after_removing_citations_rolls_back_every_record(self):
        self.run_fake()
        before = {name: self.rows(f'SELECT * FROM {name}') for name in ('AnalisisSemanticos', 'Afirmaciones', 'BloquesCandidatosAfirmacion')}
        with closing(open_database(self.database)) as connection, connection:
            connection.execute("""CREATE TRIGGER reject_claim_delete BEFORE DELETE ON Afirmaciones
                BEGIN SELECT RAISE(ABORT,'Test: keep the claim'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            analysis.delete_analyses(self.database, 1)
        for name, rows in before.items():
            self.assertEqual(self.rows(f'SELECT * FROM {name}'), rows)
        self.assertFalse(self.rows('PRAGMA foreign_key_check'))

    def test_change_during_backup_prevents_deletion(self):
        self.run_fake()
        write = Path.write_text
        def update_after_manifest(path, *args, **kwargs):
            result = write(path, *args, **kwargs)
            if path.name == 'respaldo.json':
                with closing(sqlite3.connect(self.database)) as connection, connection:
                    connection.execute("UPDATE AnalisisSemanticos SET error='Changed concurrently'")
            return result
        with patch.object(Path, 'write_text', update_after_manifest):
            with self.assertRaisesRegex(ValueError, 'cambió durante el respaldo'):
                analysis.delete_analyses(self.database, 1)
        self.assertEqual(len(analysis.list_analyses(self.database, 1)), 1)
        self.assertEqual(len(self.rows('SELECT * FROM BloquesCandidatosAfirmacion')), 1)

    def test_delete_menu_cancellation_and_confirmed_single_then_history_never_use_network(self):
        (first, _), _ = self.run_fake()
        self.run_fake(force=True)
        with patch.object(client, 'urlopen') as network, patch('ui.console_formatting.pause_screen'), patch(
                'builtins.input', side_effect=['1', 'e', str(first), '', 'h', '', '0']):
            analysis.show_ai_menu(self.database)
        network.assert_not_called()
        self.assertEqual(len(analysis.list_analyses(self.database, 1)), 2)
        self.assertFalse((self.root / 'backups').exists())
        with patch.object(client, 'urlopen') as network, patch('ui.console_formatting.pause_screen'), patch(
                'builtins.input', side_effect=['1', 'e', f'ID {first}', f'ELIMINAR {first}', 'h', 'HISTORIAL 1', '0']):
            analysis.show_ai_menu(self.database)
        network.assert_not_called()
        self.assertFalse(analysis.list_analyses(self.database, 1))
        self.assertEqual(len(list((self.root / 'backups').glob('deleted_analyses_paper_*'))), 2)

    def test_deleted_running_analysis_is_not_recreated_when_its_response_arrives(self):
        backups = []
        def respond_after_deletion(*args):
            summary = analysis.analysis_deletion_summary(self.database, 1)
            self.assertEqual(summary['en_proceso'], 1)
            backups.append(analysis.delete_analyses(self.database, 1, expected=summary))
            return self.response, {}
        with patch.object(client, 'request_claims', side_effect=respond_after_deletion):
            with self.assertRaisesRegex(ValueError, 'ya no está disponible'):
                analysis.run_analysis(self.database, 1, progress=lambda message: None)
        self.assertFalse(analysis.list_analyses(self.database, 1))
        self.assertFalse(self.rows('SELECT * FROM Afirmaciones'))
        with closing(sqlite3.connect(Path(backups[0]['respaldo']) / 'database.db')) as saved:
            self.assertEqual(saved.execute('SELECT estado FROM AnalisisSemanticos').fetchone()[0], 'en_proceso')

    def test_keyboard_interrupt_and_system_exit_close_the_attempt_and_release_its_lock(self):
        for error in (KeyboardInterrupt(), SystemExit(1)):
            with self.subTest(kind=type(error).__name__), patch.object(client, 'request_claims', side_effect=error) as send:
                with self.assertRaises(type(error)):
                    analysis.run_analysis(self.database, 1, progress=lambda message: None)
            send.assert_called_once()
            run = analysis.list_analyses(self.database, 1)[0]
            self.assertEqual(run['estado'], 'error')
            self.assertIsNotNone(run['finalizado_en'])
            self.assertEqual(json.loads(run['metadatos_json'])['ejecucion']['fase'], 'interrumpido')
            self.assertFalse(list((self.root / 'runtime' / 'ia').glob('*.lock')))
            self.assertIsNone(analysis._account_for_run(run)['costo_estimado']['total'])

    def test_hard_process_exit_is_recovered_without_a_request_or_assuming_free_usage(self):
        script = """import os,sys
from ia_integration import analysis,client
client.request_claims=lambda *args: os._exit(0)
analysis.run_analysis(sys.argv[1],1,progress=lambda message:None)
"""
        subprocess.run([sys.executable, '-B', '-X', 'utf8', '-c', script, str(self.database)],
                       cwd=Path(__file__).resolve().parents[1], capture_output=True, check=True, timeout=15)
        pending = analysis.list_analyses(self.database, 1)[0]
        self.assertEqual(pending['estado'], 'en_proceso')
        before = self.document_snapshot()
        with patch.object(client, 'request_claims') as send:
            self.assertEqual(analysis.recover_interrupted_analyses(self.database, 1), [pending['analisis_id']])
        send.assert_not_called()
        run = analysis.list_analyses(self.database, 1)[0]
        self.assertEqual(run['estado'], 'error')
        self.assertEqual(run['entrada_json'], pending['entrada_json'])
        self.assertEqual(self.document_snapshot(), before)
        self.assertIsNone(analysis._account_for_run(run)['costo_estimado']['total'])
        self.run_fake()
        self.assertEqual(analysis.list_analyses(self.database, 1)[0]['estado'], 'completado')

    def test_live_lock_prevents_recovery_and_duplicate_generation_even_with_force(self):
        def response_while_active(*args):
            with closing(open_database(self.database)) as connection, connection:
                connection.execute("UPDATE AnalisisSemanticos SET creado_en='2000-01-01T00:00:00Z'")
            self.assertEqual(analysis.recover_interrupted_analyses(self.database, 1), [])
            with self.assertRaisesRegex(ValueError, 'Ya existe un análisis en proceso'):
                analysis.run_analysis(self.database, 1, force=True, progress=lambda message: None)
            self.assertEqual(analysis.list_analyses(self.database, 1)[0]['estado'], 'en_proceso')
            return self.response, {}
        with patch.object(client, 'request_claims', side_effect=response_while_active) as send:
            analysis.run_analysis(self.database, 1, progress=lambda message: None)
        send.assert_called_once()
        self.assertEqual(analysis.list_analyses(self.database, 1)[0]['estado'], 'completado')

    def test_waiting_reports_elapsed_time_and_stops_reporting_when_response_arrives(self):
        reported = threading.Event()
        messages = []
        def progress(message):
            messages.append(message)
            if message.startswith('Esperando respuesta de Gemini'):
                reported.set()
        def delayed_response(*args):
            self.assertTrue(reported.wait(2))
            return self.response, {}
        with patch.object(analysis, 'PROGRESS_INTERVAL_SECONDS', 0.01), patch.object(
                client, 'request_claims', side_effect=delayed_response) as send:
            analysis.run_analysis(self.database, 1, progress=progress)
        send.assert_called_once()
        self.assertTrue(any('transcurridos' in message for message in messages))
        self.assertFalse(any(thread.name == 'gemini-espera' for thread in threading.enumerate()))
        self.assertEqual(analysis.list_analyses(self.database, 1)[0]['estado'], 'completado')

    def test_real_main_thread_interrupt_returns_while_network_worker_is_still_blocked(self):
        release = threading.Event()
        workers = []
        def blocked_request(*args):
            workers.append(threading.current_thread())
            _thread.interrupt_main()
            release.wait(3)
            return self.response, {}
        started = monotonic()
        try:
            with patch.object(client, 'request_claims', side_effect=blocked_request) as send:
                with self.assertRaises(KeyboardInterrupt):
                    analysis.run_analysis(self.database, 1, progress=lambda message: None)
                self.assertLess(monotonic() - started, 1)
                self.assertTrue(workers[0].is_alive())
                self.assertIsNot(workers[0], threading.main_thread())
                run = analysis.list_analyses(self.database, 1)[0]
                self.assertEqual(run['estado'], 'error')
                transport = json.loads(run['metadatos_json'])['transporte']
                self.assertEqual(transport['categoria'], 'interrupcion_local')
                self.assertFalse(transport['cabeceras_recibidas'])
                self.assertIsNone(analysis._account_for_run(run)['costo_estimado']['total'])
                self.assertFalse(list((self.root/'runtime'/'ia').glob('*.lock')))
                release.set(); workers[0].join(2)
                self.assertFalse(workers[0].is_alive())
                self.assertEqual(analysis.list_analyses(self.database, 1)[0], run)
                self.assertFalse(self.rows('SELECT * FROM Afirmaciones'))
                send.assert_called_once()
        finally:
            release.set()
            for worker in workers:
                worker.join(2)

    def test_total_deadline_aborts_partial_body_and_late_response_cannot_write_sqlite(self):
        release = threading.Event()
        workers = []
        sock = Mock()
        sock.shutdown.side_effect = lambda how: release.set()
        prefix = b'{"candidates":'
        class PartialResponse:
            status = 200
            def __enter__(response):
                response.first = True
                return response
            def __exit__(response, *args):
                pass
            def read1(response, size):
                if response.first:
                    response.first = False
                    return prefix
                release.wait(3)
                return b''
        def open_response(*args, **kwargs):
            workers.append(threading.current_thread())
            client._REQUEST_LOCAL.control.bind(sock)
            return PartialResponse()
        started = monotonic()
        try:
            with patch.object(client, 'configured_timeout', return_value=0.15), patch.object(
                    client, 'urlopen', side_effect=open_response) as send:
                with self.assertRaises(client.AIError) as caught:
                    analysis.run_analysis(self.database, 1, progress=lambda message: None)
                self.assertLess(monotonic() - started, 1)
                transport = caught.exception.metadata['transporte']
                self.assertEqual(transport['categoria'], 'timeout_total')
                self.assertEqual(transport['etapa'], 'leyendo_respuesta')
                self.assertTrue(transport['cabeceras_recibidas'])
                self.assertEqual(transport['bytes_recibidos'], len(prefix))
                self.assertEqual(transport['http_status'], 200)
                self.assertIsNotNone(transport['tiempo_hasta_cabeceras_segundos'])
                sock.shutdown.assert_called_once_with(socket.SHUT_RDWR)
                sock.close.assert_called_once()
                run = analysis.list_analyses(self.database, 1)[0]
                self.assertEqual(run['estado'], 'error')
                self.assertEqual(run['respuesta_json'], '{}')
                self.assertIsNone(analysis._account_for_run(run)['costo_estimado']['total'])
                workers[0].join(2)
                self.assertFalse(workers[0].is_alive())
                self.assertEqual(analysis.list_analyses(self.database, 1)[0], run)
                self.assertFalse(self.rows('SELECT * FROM Afirmaciones'))
                self.assertFalse(list((self.root/'runtime'/'ia').glob('*.lock')))
                send.assert_called_once()
        finally:
            release.set()
            for worker in workers:
                worker.join(2)

    def test_legacy_pending_is_preserved_until_user_confirms_the_old_execution_was_closed(self):
        self.run_fake()
        run = analysis.list_analyses(self.database, 1)[0]
        metadata = json.loads(run['metadatos_json'])
        metadata.pop('ejecucion')
        with closing(open_database(self.database)) as connection, connection:
            connection.execute("UPDATE AnalisisSemanticos SET estado='en_proceso',finalizado_en=NULL,metadatos_json=?",
                               (json.dumps(metadata),))
        self.assertFalse(analysis.recover_interrupted_analyses(self.database, 1))
        with patch('ui.console_formatting.pause_screen'), patch('builtins.input', return_value=''):
            analysis._show_run_recovery(self.database, 1)
        self.assertEqual(analysis.list_analyses(self.database, 1)[0]['estado'], 'en_proceso')
        with patch.object(client, 'urlopen') as network, patch('ui.console_formatting.pause_screen'), patch(
                'builtins.input', return_value='CERRAR 1'):
            analysis._show_run_recovery(self.database, 1)
        network.assert_not_called()
        recovered = analysis.list_analyses(self.database, 1)[0]
        self.assertEqual(recovered['estado'], 'error')
        self.assertEqual(recovered['respuesta_json'], run['respuesta_json'])
        self.assertEqual(recovered['afirmaciones'], 1)

    def test_menu_interrupt_returns_to_menu_with_a_closed_attempt(self):
        with patch.object(client, 'request_claims', side_effect=KeyboardInterrupt()) as send, patch(
                'ui.console_formatting.pause_screen'), patch('builtins.input', side_effect=['1', 'n', 's', '0']):
            analysis.show_ai_menu(self.database)
        send.assert_called_once()
        self.assertEqual(analysis.list_analyses(self.database, 1)[0]['estado'], 'error')

    def test_interrupt_during_validation_preserves_the_already_reported_consumption(self):
        def interrupt_validation(message):
            if message.startswith('Respuesta recibida.'):
                raise KeyboardInterrupt()
        usage = {'promptTokenCount': 1000, 'candidatesTokenCount': 100, 'totalTokenCount': 1100}
        with patch.object(client, 'request_claims', return_value=(self.response, {'uso': usage})), self.assertRaises(KeyboardInterrupt):
            analysis.run_analysis(self.database, 1, progress=interrupt_validation)
        run = analysis.list_analyses(self.database, 1)[0]
        self.assertEqual(run['estado'], 'error')
        self.assertEqual(analysis._account_for_run(run)['tokens']['total'], 1100)
        self.assertFalse(self.rows('SELECT * FROM Afirmaciones'))

    def test_malformed_response_is_recorded_as_error_without_importing_claims(self):
        with self.assertRaisesRegex(ValueError, 'estructura'):
            self.run_fake({'not_claims': []})
        self.assertEqual(self.rows('SELECT estado FROM AnalisisSemanticos')[0]['estado'], 'error')
        self.assertFalse(self.rows('SELECT * FROM Afirmaciones'))

    def test_menu_opens_saved_analysis_without_key_or_network(self):
        self.run_fake()
        with patch.dict(os.environ, {'GEMINI_API_KEY': ''}), patch.object(initialize, 'DATABASE_PATH', self.database), patch.object(
                initialize, 'load_dataset_root', return_value=None), patch.object(client, 'request_claims') as send, patch(
                'builtins.input', side_effect=['9', '1', 'n', '', '0', '0']), patch(
                'ui.database_viewer._print_paginated', return_value=True) as display:
            initialize.main()
        send.assert_not_called()
        for line in self.quote.splitlines():
            self.assertIn(line, display.call_args.args[0])
        self.assertIn('ID ' + str(self.block['bloque_id']), display.call_args.args[0])

    def test_menu_cancellation_does_not_call_api(self):
        output = io.StringIO()
        with redirect_stdout(output), patch.object(client, 'urlopen') as network, patch.object(
                client, 'request_claims') as send, patch('builtins.input', side_effect=['1', 'n', 'n', '0']):
            analysis.show_ai_menu(self.database)
        send.assert_not_called(); network.assert_not_called()
        self.assertIn('COSTO ESTIMADO DE LA EXTRACCIÓN', output.getvalue())
        self.assertIn('CONSUMO ACUMULADO DEL PAPER', output.getvalue())
        self.assertFalse(self.rows('SELECT * FROM AnalisisSemanticos'))

    def test_reported_usage_is_saved_when_gemini_truncates_a_response(self):
        usage = {'promptTokenCount': 1000, 'candidatesTokenCount': 50,
                 'thoughtsTokenCount': 50, 'totalTokenCount': 1100}
        envelope = {'candidates': [{'finishReason': 'MAX_TOKENS'}], 'usageMetadata': usage}
        with patch.object(client, 'urlopen', return_value=io.BytesIO(json.dumps(envelope).encode())), self.assertRaises(client.AIError):
            analysis.run_analysis(self.database, 1, progress=lambda message: None)
        run = self.rows('SELECT * FROM AnalisisSemanticos')[0]
        metadata = json.loads(run['metadatos_json'])
        self.assertEqual(run['estado'], 'error')
        self.assertEqual(metadata['uso'], usage)
        self.assertEqual(metadata['contabilidad']['tokens']['salida_facturable'], 100)
        self.assertGreater(Decimal(metadata['contabilidad']['costo_estimado']['total']), 0)
        self.assertIn('prevision', metadata)

    def test_usage_survives_claim_validation_failure_after_a_successful_generation(self):
        usage = {'promptTokenCount': 1000, 'candidatesTokenCount': 100, 'totalTokenCount': 1100}
        envelope = {'candidates': [{'finishReason': 'STOP', 'content': {'parts': [{'text': '{"invalid":true}'}]}}],
                    'usageMetadata': usage}
        with patch.object(client, 'urlopen', return_value=io.BytesIO(json.dumps(envelope).encode())), self.assertRaises(ValueError):
            analysis.run_analysis(self.database, 1, progress=lambda message: None)
        run = self.rows('SELECT * FROM AnalisisSemanticos')[0]
        self.assertEqual(run['estado'], 'error')
        self.assertEqual(json.loads(run['metadatos_json'])['contabilidad']['tokens']['total'], 1100)
        self.assertFalse(self.rows('SELECT * FROM Afirmaciones'))

    def test_missing_usage_after_timeout_is_unknown_instead_of_free(self):
        with patch.object(client, 'request_claims', side_effect=client.AIError('Sin respuesta.')), self.assertRaises(ValueError):
            analysis.run_analysis(self.database, 1, progress=lambda message: None)
        run = self.rows('SELECT * FROM AnalisisSemanticos')[0]
        account = analysis._account_for_run(run)
        self.assertIsNone(account['tokens']['entrada'])
        self.assertIsNone(account['tokens']['total'])
        self.assertIsNone(account['costo_estimado']['total'])
        summary = analysis._usage_summary([run])
        self.assertIn('N/D', summary)
        self.assertIn('1 análisis sin costo calculable', summary)

    def test_transport_diagnosis_is_saved_on_timeout_without_assuming_free_consumption(self):
        with patch.object(client, 'urlopen', side_effect=TimeoutError('SECRET NETWORK DETAIL')) as send:
            with self.assertRaises(client.AIError):
                analysis.run_analysis(self.database, 1, progress=lambda message: None)
        send.assert_called_once()
        run = self.rows('SELECT * FROM AnalisisSemanticos')[0]
        metadata = json.loads(run['metadatos_json'])
        self.assertEqual(metadata['transporte']['categoria'], 'timeout')
        self.assertEqual(metadata['transporte']['espera_segundos'], 300)
        self.assertIsNone(analysis._account_for_run(run)['costo_estimado']['total'])
        self.assertNotIn('SECRET', run['error'])

    def test_local_cache_is_not_counted_twice_and_keeps_its_original_rate_snapshot(self):
        account = client.account_usage({'promptTokenCount': 10000, 'candidatesTokenCount': 1500,
                                        'thoughtsTokenCount': 500, 'totalTokenCount': 12000},
                                       client.DEFAULT_MODEL, date(2026, 12, 9))
        with patch.object(client, 'request_claims', return_value=(self.response, {'contabilidad': account})) as send:
            first = analysis.run_analysis(self.database, 1, progress=lambda message: None)
            second = analysis.run_analysis(self.database, 1, progress=lambda message: None)
        self.assertEqual(first[0], second[0])
        self.assertFalse(second[1]); send.assert_called_once()
        runs = analysis.list_analyses(self.database, 1)
        self.assertEqual(len(runs), 1)
        self.assertEqual(analysis._account_for_run(runs[0]), account)
        summary = analysis._usage_summary(runs)
        self.assertIn('12,000', summary)
        self.assertIn('USD 0.015000', summary)
        self.assertIn('Salida visible: 1,500', analysis._analysis_text(self.database, first[0]))

    def test_count_menu_sends_one_tokenization_request_per_batch_and_never_generates(self):
        output = io.StringIO()
        with redirect_stdout(output), patch.object(client, 'urlopen', side_effect=lambda *args,**kwargs:io.BytesIO(b'{"totalTokens":1234}')) as count, patch.object(
                client, 'request_claims') as generate, patch('builtins.input', side_effect=['1', 'c', '', '0']):
            analysis.show_ai_menu(self.database)
        expected=len(analysis.prepare_extraction_context(self.database,1)['lotes'])
        self.assertEqual(count.call_count,expected); generate.assert_not_called()
        self.assertTrue(count.call_args.args[0].full_url.endswith(':countTokens'))
        self.assertIn(f'{1234*expected:,}', output.getvalue())
        self.assertFalse(self.rows('SELECT * FROM AnalisisSemanticos'))




class GeminiConfigurationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.env_path = Path(temporary.name) / '.env'
        path = patch.object(client, 'ENV_PATH', self.env_path)
        path.start(); self.addCleanup(path.stop)
        environment = patch.dict(os.environ)
        environment.start(); self.addCleanup(environment.stop)
        os.environ.pop('GEMINI_API_KEY', None)
        os.environ.pop('GEMINI_MODEL', None)
        os.environ.pop('GEMINI_TIMEOUT_SECONDS', None)

    def test_timeout_defaults_and_file_environment_configuration_are_validated(self):
        self.assertEqual(client.configured_timeout(), 300)
        self.env_path.write_text('GEMINI_TIMEOUT_SECONDS=900\n', encoding='utf-8')
        self.assertEqual(client.configured_timeout(), 900)
        with patch.dict(os.environ, {'GEMINI_TIMEOUT_SECONDS': '120'}):
            self.assertEqual(client.configured_timeout(), 120)
        for raw in ('0', '29', '1801', '-1', '1.5', 'SECRET_INVALID'):
            with self.subTest(value=raw), patch.dict(os.environ, {'GEMINI_TIMEOUT_SECONDS': raw}):
                with self.assertRaises(client.AIError) as caught:
                    client.configured_timeout()
                self.assertNotIn('SECRET', str(caught.exception))

    def test_project_file_supplies_header_and_model_without_modifying_environment(self):
        self.env_path.write_text('# Configuration\nGEMINI_API_KEY = "local-test-key" # private\n'
                                 "GEMINI_MODEL='gemini-test-model'\n", encoding='utf-8-sig')
        before = dict(os.environ)
        envelope = {'candidates': [{'finishReason': 'STOP', 'content': {'parts': [{'text': '{"afirmaciones":[]}'}]}}]}
        with patch.object(client, 'urlopen', side_effect=[io.BytesIO(json.dumps(envelope).encode()),
                                                        io.BytesIO(b'{"totalTokens":25}')]) as network:
            model = client.configured_model()
            response, metadata = client.request_claims({}, 'instructions', analysis.CLAIMS_SCHEMA, model)
            client.count_tokens({}, 'instructions', analysis.CLAIMS_SCHEMA, model)
        self.assertEqual(model, 'gemini-test-model')
        self.assertEqual(response, {'afirmaciones': []})
        self.assertEqual(network.call_count, 2)
        for call in network.call_args_list:
            request = call.args[0]
            self.assertEqual(request.get_header('X-goog-api-key'), 'local-test-key')
            self.assertNotIn('local-test-key', request.full_url)
            self.assertNotIn(b'local-test-key', request.data)
        self.assertNotIn('local-test-key', json.dumps(metadata))
        self.assertEqual(dict(os.environ), before)

    def test_existing_environment_takes_precedence_including_explicitly_empty_values(self):
        self.env_path.write_text('GEMINI_API_KEY=file-key\nGEMINI_MODEL=gemini-file-model\n', encoding='utf-8')
        with patch.dict(os.environ, {'GEMINI_API_KEY': 'environment-key', 'GEMINI_MODEL': 'gemini-environment-model'}):
            self.assertEqual(client.check_configuration(), 'environment-key')
            self.assertEqual(client.configured_model(), 'gemini-environment-model')
        with patch.dict(os.environ, {'GEMINI_API_KEY': '', 'GEMINI_MODEL': ''}):
            with self.assertRaisesRegex(client.AIError, r'\.env'):
                client.check_configuration()
            self.assertEqual(client.configured_model(), client.DEFAULT_MODEL)

    def test_missing_or_blank_file_explains_setup_and_saved_changes_are_reloaded(self):
        self.assertEqual(client.configured_model(), client.DEFAULT_MODEL)
        with self.assertRaisesRegex(client.AIError, r'\.env.example'):
            client.check_configuration()
        self.env_path.write_text('GEMINI_API_KEY=\n', encoding='utf-8')
        with self.assertRaisesRegex(client.AIError, 'GEMINI_API_KEY'):
            client.check_configuration()
        for key in ('first-local-key', 'updated-local-key'):
            self.env_path.write_text('GEMINI_API_KEY=' + key + '\n', encoding='utf-8')
            self.assertEqual(client.check_configuration(), key)

    def test_malformed_or_unreadable_config_errors_never_echo_the_secret(self):
        for raw in ('"SECRET_UNCLOSED', 'SECRET_VALUE extra-word'):
            self.env_path.write_text('# Comment\nGEMINI_API_KEY=' + raw + '\n', encoding='utf-8')
            with self.assertRaises(client.AIError) as caught:
                client.check_configuration()
            self.assertIn('línea 2', str(caught.exception))
            self.assertNotIn('SECRET', str(caught.exception))
        for error in (PermissionError('SECRET_ACCESS'), UnicodeError('SECRET_ENCODING')):
            with patch.object(Path, 'read_text', side_effect=error), self.assertRaises(client.AIError) as caught:
                client.check_configuration()
            self.assertNotIn('SECRET', str(caught.exception))

    def test_values_remain_literal_and_unrelated_settings_do_not_enter_environment(self):
        literal = '${UNRELATED_TOKEN}$(do-not-run)'
        self.env_path.write_text("GEMINI_API_KEY='" + literal + "'\nUNRELATED_TOKEN=private\n", encoding='utf-8')
        before = dict(os.environ)
        self.assertEqual(client.check_configuration(), literal)
        self.assertEqual(dict(os.environ), before)


class GeminiClientTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(os.environ, {'GEMINI_TIMEOUT_SECONDS': '300'})
        environment.start(); self.addCleanup(environment.stop)

    def envelope(self, text='{"afirmaciones":[]}'):
        return {'candidates': [{'finishReason': 'STOP', 'content': {'parts': [{'text': text}]}}],
                'responseId': 'test-response', 'modelVersion': 'test-model', 'usageMetadata': {'totalTokenCount': 10}}

    def transport(self, data):
        return io.BytesIO(json.dumps(data).encode('utf-8'))

    def test_https_request_uses_schema_header_and_one_request(self):
        context = {'bloques': [], 'tablas': [{'bloque_id': 10, 'extraccion_id': 3,
                   'filas': [['ID', 'Value'], ['001', None], ['', False]]}]}
        with patch.dict(os.environ, {'GEMINI_API_KEY': 'secret-for-test'}), patch.object(
                client, 'urlopen', return_value=self.transport(self.envelope())) as send:
            response, metadata = client.request_claims(context, 'instructions', analysis.CLAIMS_SCHEMA, client.DEFAULT_MODEL)
        send.assert_called_once()
        request = send.call_args.args[0]
        self.assertNotIn('secret-for-test', request.full_url)
        self.assertEqual(request.get_header('X-goog-api-key'), 'secret-for-test')
        body = json.loads(request.data)
        self.assertEqual(json.loads(body['contents'][0]['parts'][0]['text']), context)
        self.assertEqual(body['generationConfig']['responseJsonSchema'], analysis.CLAIMS_SCHEMA)
        self.assertEqual(body['systemInstruction']['parts'][0]['text'], 'instructions')
        self.assertEqual(response, {'afirmaciones': []})
        self.assertEqual(metadata['uso']['totalTokenCount'], 10)

    def test_controlled_success_preserves_payload_usage_and_records_safe_transport_timings(self):
        envelope = self.envelope()
        raw = json.dumps(envelope).encode('utf-8')
        reply = io.BytesIO(raw)
        reply.status = 200
        context = {'bloques': []}
        original = client._generation_body(context, 'instructions', analysis.CLAIMS_SCHEMA)
        with patch.dict(os.environ, {'GEMINI_API_KEY': 'SECRET'}), patch.object(
                client, 'urlopen', return_value=reply) as send:
            response, metadata = analysis._wait_for_claims(context, client.DEFAULT_MODEL, lambda message: None,
                                                          instructions='instructions')
        self.assertEqual(json.loads(send.call_args.args[0].data), original)
        self.assertEqual(response, {'afirmaciones': []})
        self.assertEqual(metadata['uso'], envelope['usageMetadata'])
        self.assertEqual(metadata['transporte']['bytes_recibidos'], len(raw))
        self.assertEqual(metadata['transporte']['http_status'], 200)
        self.assertTrue(metadata['transporte']['cabeceras_recibidas'])
        self.assertEqual(metadata['transporte']['estado_local'], 'completado')
        self.assertIsNotNone(metadata['transporte']['tiempo_lectura_segundos'])
        self.assertNotIn('SECRET', json.dumps(metadata))
        send.assert_called_once()

    def test_controlled_http_and_decoder_errors_keep_stage_and_unknown_cost(self):
        cases = [(HTTPError('https://example.invalid', 504, 'SECRET', {}, io.BytesIO()), 'error_http'),
                 (io.BytesIO(b'not JSON SECRET'), 'procesando_json')]
        for reply, stage in cases:
            with self.subTest(stage=stage), patch.dict(os.environ, {'GEMINI_API_KEY': 'SECRET'}), patch.object(
                    client, 'urlopen', side_effect=reply if isinstance(reply, Exception) else None,
                    return_value=reply) as send:
                with self.assertRaises(client.AIError) as caught:
                    analysis._wait_for_claims({}, client.DEFAULT_MODEL, lambda message: None)
            metadata = caught.exception.metadata
            self.assertEqual(metadata['transporte']['etapa'], stage)
            self.assertTrue(metadata['transporte']['cabeceras_recibidas'])
            if stage == 'error_http':
                self.assertEqual(metadata['transporte']['categoria'], 'http')
                self.assertEqual(metadata['transporte']['http_status'], 504)
            else:
                self.assertEqual(metadata['transporte']['bytes_recibidos'], len(b'not JSON SECRET'))
            self.assertNotIn('SECRET', str(caught.exception))
            self.assertNotIn('SECRET', json.dumps(metadata))
            self.assertIsNone(client.enrich_metadata(metadata, client.DEFAULT_MODEL)['contabilidad']['costo_estimado']['total'])
            send.assert_called_once()

    def test_cancel_before_or_during_connect_prevents_sending_after_user_has_returned(self):
        for when in ('before', 'during'):
            control = client.RequestControl(300)
            sock = Mock()
            connection = client._TrackedHTTPSConnection('example.invalid', control=control)
            def connecting():
                connection.sock = sock
                control.cancel()
            if when == 'before':
                control.cancel()
            with self.subTest(when=when), patch.object(client.HTTPSConnection, 'connect', side_effect=connecting) as connect:
                with self.assertRaises(client.AIError):
                    connection.connect()
            if when == 'before':
                connect.assert_not_called()
            else:
                connect.assert_called_once()
                sock.shutdown.assert_called_once_with(socket.SHUT_RDWR)
                sock.close.assert_called_once()

    def test_tracked_handler_is_installed_without_changing_the_default_uncontrolled_transport(self):
        request = client.Request('https://example.invalid')
        with patch.object(client, '_stdlib_urlopen') as normal, patch.object(client, 'build_opener') as build:
            client.urlopen(request, timeout=300)
            normal.assert_called_once_with(request, timeout=300)
            build.assert_not_called()
            control = client.RequestControl(300)
            with client.controlled_request(control):
                client.urlopen(request, timeout=300)
            build.assert_called_once()
            self.assertIsInstance(build.call_args.args[0], client._TrackedHTTPSHandler)
            build.return_value.open.assert_called_once_with(request, timeout=300)
            self.assertIsNone(client._REQUEST_LOCAL.control)

    def test_tracked_connection_keeps_certificate_verification_and_waits_before_reading_headers(self):
        control = client.RequestControl(300)
        handler = client._TrackedHTTPSHandler(control)
        request = client.Request('https://example.invalid')
        with patch.object(handler, 'do_open') as opening:
            handler.https_open(request)
            connection = opening.call_args.args[0]('example.invalid', timeout=300)
        try:
            self.assertEqual(connection._context.verify_mode, ssl.CERT_REQUIRED)
            self.assertTrue(connection._context.check_hostname)
            with patch.object(client.HTTPSConnection, 'getresponse') as reading:
                connection.getresponse()
                reading.assert_called_once()
            self.assertEqual(control.snapshot()['etapa'], 'esperando_cabeceras')
            self.assertFalse(control.snapshot()['cabeceras_recibidas'])
        finally:
            connection.close()

    def test_incomplete_blocked_and_non_json_responses_are_rejected(self):
        truncated = self.envelope(); truncated['candidates'][0]['finishReason'] = 'MAX_TOKENS'
        malformed = self.envelope(); malformed['candidates'][0]['content'] = []
        malformed_parts = self.envelope(); malformed_parts['candidates'][0]['content']['parts'] = 'invalid'
        responses = [truncated, {'promptFeedback': {'blockReason': 'SAFETY'}}, self.envelope('not JSON'), malformed, malformed_parts]
        for data in responses:
            with self.subTest(data=data), patch.dict(os.environ, {'GEMINI_API_KEY': 'test'}), patch.object(
                    client, 'urlopen', return_value=self.transport(data)), self.assertRaises(client.AIError):
                client.request_claims({}, 'instructions', analysis.CLAIMS_SCHEMA, client.DEFAULT_MODEL)

    def test_http_and_connection_errors_do_not_expose_server_messages_or_retry(self):
        for error in (HTTPError('https://example.invalid', 403, 'SECRET CREDENTIAL', {}, io.BytesIO()), URLError('SECRET CREDENTIAL')):
            with self.subTest(error=type(error).__name__), patch.dict(os.environ, {'GEMINI_API_KEY': 'test'}), patch.object(
                    client, 'urlopen', side_effect=error) as send, self.assertRaises(client.AIError) as caught:
                client.request_claims({}, 'instructions', analysis.CLAIMS_SCHEMA, client.DEFAULT_MODEL)
            self.assertNotIn('SECRET CREDENTIAL', str(caught.exception))
            send.assert_called_once()

    def test_timeout_reason_is_distinct_and_configured_wait_reaches_transport(self):
        for error in (TimeoutError('SECRET'), URLError(TimeoutError('SECRET'))):
            with self.subTest(error=type(error).__name__), patch.dict(os.environ, {
                    'GEMINI_API_KEY': 'test', 'GEMINI_TIMEOUT_SECONDS': '600'}), patch.object(
                    client, 'urlopen', side_effect=error) as send, self.assertRaises(client.AIError) as caught:
                client.request_claims({}, 'instructions', analysis.CLAIMS_SCHEMA, client.DEFAULT_MODEL)
            self.assertEqual(send.call_args.kwargs['timeout'], 600)
            self.assertEqual(caught.exception.metadata['transporte']['categoria'], 'timeout')
            self.assertIn('600 s', str(caught.exception))
            self.assertNotIn('SECRET', str(caught.exception))
            send.assert_called_once()

    def test_network_diagnostics_distinguish_permissions_resets_dns_and_tls_without_leaking_details(self):
        cases = [(PermissionError(13, 'SECRET'), 'permisos_red'),
                 (ConnectionResetError(10054, 'SECRET'), 'conexion_reiniciada'),
                 (socket.gaierror(-2, 'SECRET'), 'dns'),
                 (ssl.SSLCertVerificationError(1, 'SECRET'), 'certificado_tls')]
        for error, category in cases:
            with self.subTest(category=category), patch.dict(os.environ, {'GEMINI_API_KEY': 'test'}), patch.object(
                    client, 'urlopen', side_effect=URLError(error)) as send, self.assertRaises(client.AIError) as caught:
                client.request_claims({}, 'instructions', analysis.CLAIMS_SCHEMA, client.DEFAULT_MODEL)
            self.assertEqual(caught.exception.metadata['transporte']['categoria'], category)
            self.assertNotIn('SECRET', str(caught.exception))
            self.assertNotIn('SECRET', json.dumps(caught.exception.metadata))
            send.assert_called_once()

    def test_gateway_timeout_is_saved_as_http_error_without_retry(self):
        error = HTTPError('https://example.invalid', 504, 'SECRET', {}, io.BytesIO())
        with patch.dict(os.environ, {'GEMINI_API_KEY': 'test'}), patch.object(client, 'urlopen', side_effect=error) as send:
            with self.assertRaises(client.AIError) as caught:
                client.request_claims({}, 'instructions', analysis.CLAIMS_SCHEMA, client.DEFAULT_MODEL)
        self.assertEqual(caught.exception.metadata['transporte']['http_status'], 504)
        self.assertIn('pasarela', str(caught.exception))
        self.assertNotIn('SECRET', str(caught.exception))
        send.assert_called_once()

    def test_count_tokens_uses_the_generation_content_and_schema_and_binds_the_preview(self):
        context = {'bloques': [], 'tablas': [{'filas': [['001', None]]}]}
        with patch.dict(os.environ, {'GEMINI_API_KEY': 'secret'}), patch.object(
                client, 'urlopen', return_value=io.BytesIO(b'{"totalTokens":1234}')) as send:
            counted = client.count_tokens(context, 'instructions', analysis.CLAIMS_SCHEMA, client.DEFAULT_MODEL)
        body = json.loads(send.call_args.args[0].data)['generateContentRequest']
        self.assertEqual(body['model'], 'models/' + client.DEFAULT_MODEL)
        self.assertEqual(json.loads(body['contents'][0]['parts'][0]['text']), context)
        self.assertEqual(body['generationConfig']['responseJsonSchema'], analysis.CLAIMS_SCHEMA)
        preview = client.preview_usage(context, 'instructions', analysis.CLAIMS_SCHEMA, client.DEFAULT_MODEL, counted)
        self.assertEqual(preview['tokens_entrada'], 1234)
        self.assertIn('countTokens', preview['metodo'])
        for changed_context, changed_model in (({'bloques': ['changed']}, client.DEFAULT_MODEL), (context, 'gemini-other')):
            preview = client.preview_usage(changed_context, 'instructions', analysis.CLAIMS_SCHEMA, changed_model, counted)
            self.assertIn('aproximación local', preview['metodo'])

    def test_invalid_token_count_is_not_silently_accepted(self):
        for payload in ({}, {'totalTokens': -1}, {'totalTokens': True}, {'totalTokens': '100'}):
            with self.subTest(payload=payload), patch.dict(os.environ, {'GEMINI_API_KEY': 'test'}), patch.object(
                    client, 'urlopen', return_value=io.BytesIO(json.dumps(payload).encode())), self.assertRaises(client.AIError):
                client.count_tokens({}, 'instructions', analysis.CLAIMS_SCHEMA, client.DEFAULT_MODEL)


class TokenAccountingTests(unittest.TestCase):
    def account(self, usage, model=client.DEFAULT_MODEL, day=date(2026, 12, 9)):
        return client.account_usage(usage, model, day)

    def test_thoughts_are_charged_at_output_rate_once(self):
        account = self.account({'promptTokenCount': 10000, 'candidatesTokenCount': 1500,
                                'thoughtsTokenCount': 500, 'totalTokenCount': 12000})
        self.assertEqual(account['tokens']['salida_facturable'], 2000)
        self.assertEqual(account['tokens']['total'], 12000)
        costs = account['costo_estimado']
        self.assertEqual(Decimal(costs['entrada']), Decimal('0.0075'))
        self.assertEqual(Decimal(costs['salida']), Decimal('0.0075'))
        self.assertEqual(Decimal(costs['total']), Decimal('0.015'))

    def test_cached_tokens_are_part_of_input_and_use_the_discounted_rate(self):
        account = self.account({'promptTokenCount': 10000, 'cachedContentTokenCount': 4000,
                                'candidatesTokenCount': 1000, 'totalTokenCount': 11000})
        self.assertEqual(account['tokens']['entrada'], 10000)
        self.assertEqual(Decimal(account['costo_estimado']['entrada']), Decimal('0.0048'))
        self.assertEqual(Decimal(account['costo_estimado']['total']), Decimal('0.00855'))

    def test_tool_prompt_tokens_are_charged_as_additional_input(self):
        account = self.account({'promptTokenCount': 10000, 'toolUsePromptTokenCount': 100,
                                'candidatesTokenCount': 500, 'thoughtsTokenCount': 500, 'totalTokenCount': 11100})
        self.assertEqual(Decimal(account['costo_estimado']['entrada']), Decimal('0.007575'))
        self.assertEqual(account['tokens']['total'], 11100)

    def test_scheduled_january_rate_change_does_not_reprice_existing_records(self):
        usage = {'promptTokenCount': 10000, 'candidatesTokenCount': 2000}
        december = self.account(usage, day=date(2026, 12, 31))
        january = self.account(usage, day=date(2027, 1, 1))
        self.assertEqual(Decimal(december['costo_estimado']['total']), Decimal('0.015'))
        self.assertEqual(Decimal(january['costo_estimado']['total']), Decimal('0.030'))
        metadata = client.enrich_metadata({'contabilidad': december}, client.DEFAULT_MODEL, date(2027, 1, 1))
        self.assertEqual(metadata['contabilidad'], december)

    def test_unknown_models_and_unverified_dates_keep_counts_without_inventing_prices(self):
        usage = {'promptTokenCount': 100, 'candidatesTokenCount': 20, 'totalTokenCount': 120}
        for model, day in (('gemini-unknown', date(2026, 12, 9)), (client.DEFAULT_MODEL, date(2026, 12, 8))):
            with self.subTest(model=model, day=day):
                account = self.account(usage, model, day)
                self.assertEqual(account['tokens']['total'], 120)
                self.assertIsNone(account['costo_estimado']['total'])
                self.assertIsNone(account['costo_estimado']['tarifa'])

    def test_missing_usage_does_not_mean_zero_and_total_alone_is_not_a_cost_breakdown(self):
        for usage in ({}, {'totalTokenCount': 100}):
            account = self.account(usage)
            self.assertIsNone(account['tokens']['entrada'])
            self.assertIsNone(account['tokens']['salida_facturable'])
            self.assertIsNone(account['costo_estimado']['total'])

    def test_inconsistent_counts_or_other_service_tiers_are_not_priced_as_standard(self):
        for usage in ({'promptTokenCount': 100, 'candidatesTokenCount': 20, 'totalTokenCount': 999},
                      {'promptTokenCount': 100, 'candidatesTokenCount': 20, 'cachedContentTokenCount': 200},
                      {'promptTokenCount': 100, 'candidatesTokenCount': 20, 'serviceTier': 'priority'},
                      {'promptTokenCount': -1, 'candidatesTokenCount': 20},
                      {'promptTokenCount': True, 'candidatesTokenCount': 20}):
            with self.subTest(usage=usage):
                self.assertIsNone(self.account(usage)['costo_estimado']['total'])

    def test_tiny_positive_costs_are_not_displayed_as_zero(self):
        self.assertEqual(analysis._money('0.000000075'), 'USD 0.000000075')
        self.assertEqual(analysis._money(None), 'N/D')

    def test_missing_metadata_is_counted_as_unknown_in_the_aggregate(self):
        known = self.account({'promptTokenCount': 10000, 'candidatesTokenCount': 2000, 'totalTokenCount': 12000})
        runs = [{'modelo': client.DEFAULT_MODEL, 'creado_en': '2026-12-09T12:00:00Z',
                 'metadatos_json': json.dumps({'contabilidad': known})},
                {'modelo': client.DEFAULT_MODEL, 'creado_en': '2026-12-09T12:00:00Z', 'metadatos_json': '{}'}]
        summary = analysis._usage_summary(runs)
        self.assertIn('subtotal conocido; 1 sin desglose', summary)
        self.assertIn('USD 0.015000', summary)
        self.assertIn('1 análisis sin costo calculable', summary)


if __name__ == '__main__':
    unittest.main()
