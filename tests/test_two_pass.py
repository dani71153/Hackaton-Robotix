"""Separación de etapas, reanudación y conservación de resultados anteriores."""

from contextlib import redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pymupdf

import initialize
from services.ingestion import ingest_project
from services.structure_service import ensure_paper_structure
from services import table_extraction_service as second_pass
from services.table_service import archive_table, load_table, verify_archive
from storage.repository import open_database
from storage.table_repository import ensure_table_schema, get_table_extraction, list_table_blocks, table_context, table_status
from ui import table_viewer


class TwoPassTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = self.root / 'database.db'
        output = redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)
        with patch.object(initialize, 'DATABASE_PATH', self.database):
            initialize.initialize_database()
        self.project = self.root / 'dataset' / 'project'
        self.project.mkdir(parents=True)
        self.pdf = self.project / 'paper.pdf'
        self.matrices = ([['id', 'value'], ['001', '12.50'], ['002', '24.00']],
                         [['gene', 'count'], ['APOE', '024'], ['GENE2', '003']])
        with pymupdf.open() as document:
            for number, matrix in enumerate(self.matrices, 1):
                page = document.new_page()
                page.insert_text((50, 50), f'Table {number}. Example')
                for x in (50, 150, 250):
                    page.draw_line((x, 100), (x, 190))
                for y in (100, 130, 160, 190):
                    page.draw_line((50, y), (250, y))
                for row, values in enumerate(matrix):
                    for column, value in enumerate(values):
                        page.insert_text((60 + column * 100, 120 + row * 30), value)
                if number == 1:
                    document.new_page().insert_text((50, 50), 'This page has no tables.')
            document.save(self.pdf)
        ingest_project(self.project, self.database, progress=lambda message: None)
        connection = open_database(self.database, readonly=True)
        try:
            self.tables = list_table_blocks(connection, 1)
        finally:
            connection.close()

    def run_pass(self, **kwargs):
        return second_pass.run_second_pass(self.database, 1, progress=lambda message: None, **kwargs)

    def cache(self):
        connection = open_database(self.database, readonly=True)
        try:
            return [dict(row) for row in connection.execute('SELECT * FROM ExtraccionesTabla ORDER BY bloque_id')]
        finally:
            connection.close()

    def test_first_pass_keeps_only_index_and_unmodified_source_text(self):
        self.assertEqual(self.cache(), [])
        self.assertEqual(len(self.tables), 2)
        for table in self.tables:
            data = json.loads(table['datos'])
            self.assertNotIn('filas', data)
            self.assertEqual(data['estado_extraccion'], 'pendiente')
            self.assertEqual(len(data['celdas']), 3)
        connection = open_database(self.database, readonly=True)
        try:
            self.assertEqual(table_status(connection, self.tables[0]), 'pendiente')
            self.assertTrue(connection.execute("SELECT texto FROM Bloques WHERE tipo='texto_tabla'").fetchone()['texto'])
        finally:
            connection.close()
        with self.assertRaisesRegex(ValueError, 'segunda pasada'):
            load_table(self.database, self.tables[0]['bloque_id'])

    def test_auxiliary_pdfs_keep_full_extraction_and_are_reused_without_changes(self):
        for directory in ('data', 'supplements'):
            folder = self.project / directory
            folder.mkdir()
            (folder / 'auxiliary.pdf').write_bytes(self.pdf.read_bytes())
        ingest_project(self.project, self.database, progress=lambda message: None)
        connection = open_database(self.database, readonly=True)
        try:
            original = {}
            for table in ('Data', 'Supplements'):
                content = connection.execute(f'SELECT contenido FROM {table}').fetchone()['contenido']
                original[table] = content
                payload = json.loads(content)
                self.assertEqual(payload['version_extractor'], 3)
                matrices = [item['filas'] for page in payload['datos']['paginas'] for item in page['tablas']]
                self.assertEqual(matrices, list(self.matrices))
        finally:
            connection.close()
        with patch('services.ingestion.extract_file', side_effect=AssertionError('Debe reutilizar el contenido previo')):
            report = ingest_project(self.project, self.database, progress=lambda message: None)
        self.assertTrue(all(item['operacion'] == 'reutilizado' for item in report['archivos']))
        connection = open_database(self.database, readonly=True)
        try:
            for table, content in original.items():
                self.assertEqual(connection.execute(f'SELECT contenido FROM {table}').fetchone()['contenido'], content)
        finally:
            connection.close()

    def test_second_pass_reads_only_indexed_pages_and_never_detects_tables_again(self):
        original = self.pdf.read_bytes()
        before = deepcopy(self.tables)
        regions = []
        get_textpage = pymupdf.Page.get_textpage
        def capture(page, *args, **kwargs):
            regions.append((page.number, list(kwargs['clip'])))
            return get_textpage(page, *args, **kwargs)
        with patch.object(pymupdf.Page, 'get_textpage', new=capture), patch.object(
            pymupdf.Page, 'find_tables', side_effect=AssertionError('No debe detectar de nuevo')
        ):
            report = self.run_pass()
        self.assertEqual(report['extraidas'], 2)
        self.assertEqual([page for page, _ in regions], [0, 2])
        self.assertEqual(self.tables, before)
        self.assertEqual(self.pdf.read_bytes(), original)
        for table, matrix in zip(self.tables, self.matrices):
            _, candidate = load_table(self.database, table['bloque_id'])
            self.assertEqual(candidate['filas'], matrix)
            self.assertEqual(candidate['metodo'], 'segunda_pasada')
            self.assertIn('extraccion_id', candidate)
            connection = open_database(self.database, readonly=True)
            try:
                self.assertEqual(table_context(connection, table['bloque_id'])['datos'], table['datos'])
            finally:
                connection.close()

    def test_complete_results_are_reused_without_opening_pdf(self):
        self.run_pass()
        with patch.object(pymupdf, 'open', side_effect=AssertionError('No debe abrir el PDF')):
            report = self.run_pass()
        self.assertEqual(report['reutilizadas'], 2)
        self.assertEqual(report['extraidas'], 0)
        self.assertEqual([record['intentos'] for record in self.cache()], [1, 1])

    def test_only_failed_tables_are_retried(self):
        extract = second_pass.extract_indexed_table
        def fail_second(page, index):
            if page.number == 2:
                raise ValueError('simulated table error')
            return extract(page, index)
        with patch.object(second_pass, 'extract_indexed_table', side_effect=fail_second):
            report = self.run_pass()
        self.assertEqual((report['extraidas'], report['errores']), (1, 1))
        first_id = self.cache()[0]['extraccion_id']
        with patch.object(second_pass, 'extract_indexed_table', wraps=extract) as reader:
            resumed = self.run_pass()
        self.assertEqual(reader.call_count, 1)
        self.assertEqual((resumed['extraidas'], resumed['reutilizadas']), (1, 1))
        records = self.cache()
        self.assertEqual([record['intentos'] for record in records], [1, 2])
        self.assertEqual(records[0]['extraccion_id'], first_id)

    def test_changed_source_is_rejected_and_can_be_retried_after_restore(self):
        original = self.pdf.read_bytes()
        self.pdf.write_bytes(b'changed source')
        with patch.object(pymupdf, 'open', side_effect=AssertionError('No debe abrir una fuente cambiada')):
            report = self.run_pass()
        self.assertEqual(report['errores'], 2)
        self.assertTrue(all(record['estado'] == 'error' for record in self.cache()))
        self.pdf.write_bytes(original)
        resumed = self.run_pass()
        self.assertEqual(resumed['extraidas'], 2)
        self.assertEqual([record['intentos'] for record in self.cache()], [2, 2])

    def test_source_change_during_extraction_discards_unverified_results(self):
        with patch.object(second_pass, 'file_hash', return_value='changed'), patch.object(
            second_pass, 'extract_indexed_table', wraps=second_pass.extract_indexed_table
        ) as reader:
            report = self.run_pass()
        self.assertEqual(report['errores'], 2)
        self.assertEqual(reader.call_count, 1)
        self.assertTrue(all(json.loads(record['datos_json']) == {} for record in self.cache()))

    def test_interruption_retains_completed_tables_for_resume(self):
        def interrupt_after_save(message):
            if 'guardada en ExtraccionesTabla' in message:
                raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            second_pass.run_second_pass(self.database, 1, progress=interrupt_after_save)
        self.assertEqual(len(self.cache()), 1)
        report = self.run_pass()
        self.assertEqual((report['extraidas'], report['reutilizadas']), (1, 1))

    def test_saved_matrix_remains_usable_without_original_pdf(self):
        self.run_pass()
        self.pdf.unlink()
        _, candidate = load_table(self.database, self.tables[0]['bloque_id'])
        record, _ = archive_table(self.database, self.tables[0]['bloque_id'], candidate)
        manifest = verify_archive(record)
        self.assertEqual(candidate['filas'], self.matrices[0])
        self.assertEqual(manifest['estado_archivo'], 'parcial')
        self.assertNotIn('original.png', manifest['archivos'])

    def test_invalid_cell_geometry_is_reported_without_losing_other_tables(self):
        connection = open_database(self.database)
        try:
            data = json.loads(self.tables[0]['datos'])
            data['celdas'][0][0] = [1, 1, 10, 10]
            with connection:
                connection.execute('UPDATE Bloques SET datos=? WHERE bloque_id=?', (json.dumps(data), self.tables[0]['bloque_id']))
        finally:
            connection.close()
        report = self.run_pass()
        self.assertEqual((report['extraidas'], report['errores']), (1, 1))
        self.assertIn('fuera', self.cache()[0]['error'])

    def test_selection_cannot_include_another_source(self):
        with self.assertRaisesRegex(ValueError, 'otra versión'):
            self.run_pass(block_ids=[999999])
        self.assertEqual(self.cache(), [])

    def test_unknown_index_version_is_not_reported_as_legacy_success(self):
        connection = open_database(self.database)
        try:
            data = json.loads(self.tables[0]['datos'])
            data['version_indice'] = 99
            with connection:
                connection.execute('UPDATE Bloques SET datos=? WHERE bloque_id=?', (json.dumps(data), self.tables[0]['bloque_id']))
        finally:
            connection.close()
        report = self.run_pass()
        self.assertEqual((report['extraidas'], report['errores'], report['anteriores']), (1, 1, 0))

    def test_selecting_one_pending_table_extracts_only_that_table(self):
        with patch('builtins.input', side_effect=['1', '1', '0', '0']), patch.object(
            table_viewer, '_print_paginated', return_value=True
        ), patch.object(pymupdf.Page, 'find_tables', side_effect=AssertionError('No debe detectar de nuevo')):
            table_viewer.show_table_menu(self.database)
        self.assertEqual(len(self.cache()), 1)
        self.assertEqual(self.cache()[0]['bloque_id'], self.tables[0]['bloque_id'])
        connection = open_database(self.database, readonly=True)
        try:
            self.assertEqual(table_status(connection, self.tables[1]), 'pendiente')
        finally:
            connection.close()

    def test_source_revision_does_not_reuse_results_from_another_version(self):
        self.run_pass()
        old_id = self.tables[0]['bloque_id']
        _, old_candidate = load_table(self.database, old_id)
        archived, _ = archive_table(self.database, old_id, old_candidate)
        with pymupdf.open(self.pdf) as document:
            document.set_metadata({'title': 'New source revision'})
            changed = document.tobytes()
        self.pdf.write_bytes(changed)
        ingest_project(self.project, self.database, progress=lambda message: None)
        connection = open_database(self.database, readonly=True)
        try:
            active = list_table_blocks(connection, 1)
            self.assertNotEqual(active[0]['estructura_id'], self.tables[0]['estructura_id'])
            self.assertIsNone(get_table_extraction(connection, active[0]))
        finally:
            connection.close()
        report = self.run_pass()
        self.assertEqual((report['extraidas'], report['reutilizadas']), (2, 0))
        self.assertEqual(len(self.cache()), 4)
        self.assertEqual(load_table(self.database, old_id)[1]['filas'], old_candidate['filas'])
        verify_archive(archived)

    def test_legacy_extractions_remain_readable_without_running_second_pass(self):
        connection = open_database(self.database)
        try:
            payload = json.loads(connection.execute('SELECT contenido FROM Papers WHERE id=1').fetchone()['contenido'])
            position = 0
            for page in payload['datos']['paginas']:
                for table in page['tablas']:
                    for key in ('celdas', 'version_indice', 'estado_extraccion'):
                        table.pop(key)
                    table['filas'] = self.matrices[position]
                    position += 1
            payload['version_extractor'] = 3
            with connection:
                connection.execute('UPDATE Papers SET contenido=? WHERE id=1', (json.dumps(payload),))
            structure_id, _ = ensure_paper_structure(connection, 1)
            legacy_tables = list_table_blocks(connection, 1, structure_id)
        finally:
            connection.close()
        with patch.object(pymupdf, 'open', side_effect=AssertionError('No debe abrir el PDF')):
            report = self.run_pass()
            _, candidate = load_table(self.database, legacy_tables[0]['bloque_id'])
        self.assertEqual(report['anteriores'], 2)
        self.assertEqual(candidate['metodo'], 'guardado')
        self.assertEqual(candidate['filas'], self.matrices[0])

    def test_additive_schema_migration_preserves_all_existing_tables(self):
        connection = open_database(self.database)
        try:
            names = [row['name'] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name!='ExtraccionesTabla'")]
            before = {name: [tuple(row) for row in connection.execute(f'SELECT * FROM "{name}" ORDER BY rowid')] for name in names}
            connection.execute('DROP TABLE ExtraccionesTabla')
            ensure_table_schema(connection)
            ensure_table_schema(connection)
            after = {name: [tuple(row) for row in connection.execute(f'SELECT * FROM "{name}" ORDER BY rowid')] for name in names}
            self.assertEqual(before, after)
            self.assertEqual(connection.execute('PRAGMA foreign_key_check').fetchall(), [])
        finally:
            connection.close()

    def test_menu_runs_pending_tables_then_displays_and_archives_one(self):
        output = io.StringIO()
        with redirect_stdout(output), patch('builtins.input', side_effect=['1', 'x', '1', 'f', 'e', '0', '0']), patch.object(
            table_viewer, '_print_paginated', return_value=True
        ), patch.object(pymupdf.Page, 'find_tables', side_effect=AssertionError('No debe detectar de nuevo')):
            table_viewer.show_table_menu(self.database)
        self.assertEqual(len(self.cache()), 2)
        self.assertIn('Segunda pasada terminada: 2', output.getvalue())
        self.assertIn('pendiente', output.getvalue())
        self.assertIn('extraida', output.getvalue())
        connection = open_database(self.database, readonly=True)
        try:
            archived = dict(connection.execute('SELECT * FROM TablasArchivadas').fetchone())
        finally:
            connection.close()
        self.assertEqual(archived['metodo'], 'segunda_pasada')
        self.assertEqual(json.loads(archived['datos_json'])['filas'], self.matrices[0])


if __name__ == '__main__':
    unittest.main()
