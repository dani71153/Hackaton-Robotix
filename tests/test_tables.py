"""Consulta individual y archivado fiel de las tablas ya extraídas del paper."""

from contextlib import redirect_stdout
from copy import deepcopy
import csv
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import openpyxl
import pymupdf

from extractors.pdf_table_extractor import assess_table, render_region
import initialize
from services.ingestion import ingest_project
from services.table_extraction_service import run_second_pass
from services import table_service
from storage.repository import open_database
from storage.table_repository import list_archives, list_table_blocks, set_review
from ui import console_formatting, table_viewer


class TableTests(unittest.TestCase):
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
        self.ingest_tables([['id', 'value'], ['001', '12.50'], ['002', '24.00']])

    def ingest_tables(self, *matrices):
        with pymupdf.open() as document:
            for number, matrix in enumerate(matrices, 1):
                columns = max(map(len, matrix))
                page = document.new_page(width=max(595, 100 + 100 * columns), height=max(842, 130 + 30 * len(matrix)))
                page.insert_text((50, 50), f'Table {number}. Example values')
                for column in range(columns + 1):
                    x = 50 + column * 100
                    page.draw_line((x, 100), (x, 100 + 30 * len(matrix)))
                for row in range(len(matrix) + 1):
                    y = 100 + row * 30
                    page.draw_line((50, y), (50 + columns * 100, y))
                for row, values in enumerate(matrix):
                    for column, value in enumerate(values):
                        if value is not None and value != '':
                            page.insert_text((60 + column * 100, 120 + row * 30), str(value))
            document.save(self.pdf)
        ingest_project(self.project, self.database, progress=lambda message: None)
        connection = open_database(self.database, readonly=True)
        try:
            self.block_id = list_table_blocks(connection, 1)[0]['bloque_id']
        finally:
            connection.close()
        run_second_pass(self.database, 1, progress=lambda message: None)
        self.context, self.candidate = table_service.load_table(self.database, self.block_id)

    def archives(self):
        connection = open_database(self.database, readonly=True)
        try:
            return list_archives(connection, self.block_id)
        finally:
            connection.close()

    def test_saved_table_load_preserves_source_without_reading_pdf(self):
        source = self.pdf.read_bytes()
        database = self.database.read_bytes()
        with patch.object(pymupdf, 'open', side_effect=AssertionError('No debe leer el PDF')):
            context, candidate = table_service.load_table(self.database, self.block_id)
        self.assertEqual(candidate['filas'], [['id', 'value'], ['001', '12.50'], ['002', '24.00']])
        self.assertEqual(candidate['bloque_id'], self.block_id)
        self.assertEqual(context, self.context)
        self.assertEqual(self.pdf.read_bytes(), source)
        self.assertEqual(self.database.read_bytes(), database)

    def test_quality_flags_report_merged_rows_and_split_numbers_without_changes(self):
        rows = [['Merged header', None, None], ['Age', '7 .9', '10.6'], []]
        original = deepcopy(rows)
        assessment = assess_table(rows)
        self.assertEqual(assessment['numero_columnas'], 3)
        self.assertGreaterEqual(len(assessment['incidencias']), 3)
        self.assertEqual(rows, original)

    def test_invalid_regions_and_nonfinite_cells_are_rejected(self):
        for bbox in ([1, 2, 1, 3], [-1, 2, 100, 200], [1, 2, float('nan'), 4], [1, 2, 3]):
            with self.subTest(bbox=bbox), self.assertRaises(ValueError):
                render_region(self.pdf, 1, bbox, self.root / 'invalid.png')
        with self.assertRaises(ValueError):
            assess_table([[float('nan')]])

    def test_changed_pdf_does_not_prevent_archiving_saved_table(self):
        self.pdf.write_bytes(b'changed source')
        record, _ = table_service.archive_table(self.database, self.block_id, self.candidate)
        manifest = table_service.verify_archive(record)
        self.assertEqual(json.loads(record['datos_json'])['filas'], self.candidate['filas'])
        self.assertNotIn('original.png', manifest['archivos'])
        self.assertIn('cambi', ' '.join(manifest['incidencias_archivo']))

    def test_archive_contains_complete_json_csv_xlsx_png_and_manifest(self):
        record, created = table_service.archive_table(self.database, self.block_id, self.candidate)
        self.assertTrue(created)
        directory = Path(record['ruta_archivo'])
        self.assertEqual({path.name for path in directory.iterdir()}, {'tabla.json', 'ficha.json', 'tabla.csv', 'tabla.xlsx', 'original.png', 'manifiesto.json'})
        exported = json.loads((directory / 'tabla.json').read_text(encoding='utf-8'))
        self.assertEqual(exported['extraccion']['filas'], self.candidate['filas'])
        self.assertEqual(exported['origen']['bloque_id'], self.block_id)
        self.assertEqual(json.loads((directory / 'ficha.json').read_text(encoding='utf-8')), self.candidate['ficha'])
        self.assertEqual(self.candidate['ficha']['encabezados']['columnas'][0]['texto'], 'id')
        self.assertEqual(self.candidate['ficha']['procedencia']['bloque_id'], self.block_id)
        with (directory / 'tabla.csv').open(encoding='utf-8-sig', newline='') as source:
            self.assertEqual(list(csv.reader(source)), self.candidate['filas'])
        book = openpyxl.load_workbook(directory / 'tabla.xlsx', read_only=True, data_only=False)
        try:
            self.assertEqual(book.sheetnames, ['Tabla', 'Origen', 'Ficha'])
            self.assertEqual([list(row) for row in book['Tabla'].values], self.candidate['filas'])
        finally:
            book.close()
        self.assertTrue((directory / 'original.png').read_bytes().startswith(b'\x89PNG\r\n\x1a\n'))
        manifest = table_service.verify_archive(record)
        self.assertEqual(manifest['estado_archivo'], 'completo')
        self.assertEqual(record['estado_revision'], 'pendiente')

    def test_same_candidate_is_idempotent_and_retains_manual_review(self):
        first, _ = table_service.archive_table(self.database, self.block_id, self.candidate)
        connection = open_database(self.database)
        try:
            set_review(connection, first['tabla_id'], 'revisado', 'Compared against original')
        finally:
            connection.close()
        second, created = table_service.archive_table(self.database, self.block_id, self.candidate)
        self.assertFalse(created)
        self.assertEqual(second['tabla_id'], first['tabla_id'])
        self.assertEqual(second['estado_revision'], 'revisado')
        self.assertEqual(len(self.archives()), 1)

    def test_other_extraction_methods_are_rejected_without_changing_archive(self):
        first, _ = table_service.archive_table(self.database, self.block_id, self.candidate)
        previous_json = (Path(first['ruta_archivo']) / 'tabla.json').read_bytes()
        candidate = deepcopy(self.candidate)
        candidate['metodo'] = 'lineas'
        with self.assertRaisesRegex(ValueError, 'extracción guardada'):
            table_service.archive_table(self.database, self.block_id, candidate)
        self.assertEqual((Path(first['ruta_archivo']) / 'tabla.json').read_bytes(), previous_json)
        self.assertEqual(len(self.archives()), 1)

    def test_missing_original_still_archives_saved_data_and_reports_missing_image(self):
        self.pdf.unlink()
        record, _ = table_service.archive_table(self.database, self.block_id, self.candidate)
        manifest = table_service.verify_archive(record)
        self.assertEqual(manifest['estado_archivo'], 'parcial')
        self.assertNotIn('original.png', manifest['archivos'])
        self.assertTrue(manifest['incidencias_archivo'])
        self.assertTrue((Path(record['ruta_archivo']) / 'tabla.json').is_file())
        same, created = table_service.archive_table(self.database, self.block_id, self.candidate)
        self.assertFalse(created)
        self.assertEqual(record['tabla_id'], same['tabla_id'])

    def test_export_failure_rolls_back_database_and_removes_staged_files(self):
        with patch.object(table_service, '_write_csv', side_effect=OSError('simulated disk failure')):
            with self.assertRaises(OSError):
                table_service.archive_table(self.database, self.block_id, self.candidate)
        self.assertEqual(self.archives(), [])
        self.assertFalse(list((self.root / 'exports').rglob('tabla.json')))

    def test_database_failure_after_rename_cleans_only_new_archive(self):
        with patch.object(table_service, 'finish_archive', side_effect=sqlite3.OperationalError('simulated database failure')):
            with self.assertRaises(sqlite3.Error):
                table_service.archive_table(self.database, self.block_id, self.candidate)
        self.assertEqual(self.archives(), [])
        self.assertFalse(list((self.root / 'exports').rglob('tabla.json')))

    def test_modified_export_is_preserved_and_not_silently_overwritten(self):
        record, _ = table_service.archive_table(self.database, self.block_id, self.candidate)
        path = Path(record['ruta_archivo']) / 'tabla.csv'
        path.write_text('manually edited', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'cambi'):
            table_service.archive_table(self.database, self.block_id, self.candidate)
        self.assertEqual(path.read_text(encoding='utf-8'), 'manually edited')
        self.assertEqual(len(self.archives()), 1)

    def test_excel_writer_preserves_literal_strings_and_csv_keeps_empty_cells(self):
        rows = [['id', 'value'], ['001', '=1+1'], ['', None]]
        table_service._write_xlsx(self.root / 'literal.xlsx', rows, {})
        table_service._write_csv(self.root / 'literal.csv', rows)
        with (self.root / 'literal.csv').open(encoding='utf-8-sig', newline='') as source:
            self.assertEqual(list(csv.reader(source)), [['id', 'value'], ['001', '=1+1'], ['', '']])
        book = openpyxl.load_workbook(self.root / 'literal.xlsx', read_only=True, data_only=False)
        try:
            self.assertEqual(book['Tabla']['A2'].value, '001')
            self.assertEqual(book['Tabla']['B2'].value, '=1+1')
            self.assertEqual(book['Tabla']['B2'].data_type, 's')
        finally:
            book.close()

    def test_unavailable_excel_writer_is_reported_as_partial_archive(self):
        with patch.object(table_service, '_write_xlsx', side_effect=ImportError('openpyxl')):
            record, _ = table_service.archive_table(self.database, self.block_id, self.candidate)
        manifest = table_service.verify_archive(record)
        self.assertEqual(manifest['estado_archivo'], 'parcial')
        self.assertNotIn('tabla.xlsx', manifest['archivos'])
        self.assertIn('tabla.json', manifest['archivos'])

    def test_archive_rejects_candidate_linked_to_another_source(self):
        candidate = deepcopy(self.candidate)
        candidate['sha256_fuente'] = 'different'
        with self.assertRaises(ValueError):
            table_service.archive_table(self.database, self.block_id, candidate)
        self.assertEqual(self.archives(), [])

    def test_archive_foreign_key_rejects_unknown_block(self):
        record, _ = table_service.archive_table(self.database, self.block_id, self.candidate)
        connection = open_database(self.database)
        try:
            with self.assertRaises(sqlite3.IntegrityError), connection:
                connection.execute('UPDATE TablasArchivadas SET bloque_id = 999999 WHERE tabla_id = ?', (record['tabla_id'],))
            self.assertEqual(connection.execute('PRAGMA foreign_key_check').fetchall(), [])
        finally:
            connection.close()

    def test_complete_table_shows_all_rows_and_columns_without_pagination(self):
        self.ingest_tables([[f'{row}-{column}' for column in range(8)] for row in range(15)])
        candidate = self.candidate
        output = io.StringIO()
        with patch.object(console_formatting.shutil, 'get_terminal_size', return_value=__import__('os').terminal_size((50, 25))):
            preview = table_viewer._preview(self.context, candidate)
            with redirect_stdout(output), patch('builtins.input', return_value='0'), patch.object(
                table_viewer, '_print_paginated', side_effect=AssertionError('La tabla completa no debe paginarse')
            ):
                table_viewer._work_table(self.database, self.block_id)
        self.assertTrue(all(len(line) <= 48 for line in preview.splitlines()))
        for value in ('0-0', '0-7', '14-0', '14-7'):
            self.assertIn(value, preview)
            self.assertIn(value, output.getvalue())
        self.assertNotIn('Enter para continuar', output.getvalue())
        record, _ = table_service.archive_table(self.database, self.block_id, candidate)
        self.assertEqual(json.loads(record['datos_json'])['filas'], candidate['filas'])

    def test_menu_selects_one_table_and_archives_it(self):
        output = io.StringIO()
        with redirect_stdout(output), patch('builtins.input', side_effect=['1', '1', 'r', 'f', 'a', 'e', '0', '0']), patch.object(
            table_viewer, '_print_paginated', return_value=True
        ), patch.object(pymupdf.Page, 'find_tables', side_effect=AssertionError('No debe volver a detectar tablas')):
            table_viewer.show_table_menu(self.database)
        self.assertEqual(len(self.archives()), 1)
        self.assertIn('DOS PASADAS', output.getvalue())
        self.assertNotIn('extraer región', output.getvalue())

    def test_profile_cannot_be_modified_separately_from_source(self):
        candidate = deepcopy(self.candidate)
        candidate['ficha']['encabezados']['columnas'][0]['texto'] = 'Invented header'
        with self.assertRaises(ValueError):
            table_service.archive_table(self.database, self.block_id, candidate)
        self.assertEqual(self.archives(), [])

    def test_legacy_archive_remains_readable_without_profile(self):
        candidate = deepcopy(self.candidate)
        candidate.pop('ficha')
        preview = table_viewer._preview(self.context, candidate)
        self.assertIn('sin ficha', preview)
        self.assertIn('anterior', table_viewer._profile_text(candidate))

    def test_excel_rejects_cells_that_would_be_silently_truncated(self):
        with self.assertRaisesRegex(ValueError, '32767'):
            table_service._write_xlsx(self.root / 'too_long.xlsx', [['x' * 32768]], {})

    def test_modified_or_combined_rows_cannot_replace_extracted_table(self):
        for rows in ([['Changed', 'data']], self.candidate['filas'] + self.candidate['filas']):
            candidate = deepcopy(self.candidate)
            candidate['filas'] = rows
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                table_service.archive_table(self.database, self.block_id, candidate)
        self.assertEqual(self.archives(), [])

    def test_extracted_tables_are_archived_individually(self):
        matrices = ([['id', 'value'], ['001', '12.50']], [['gene', 'count'], ['APOE', '24']])
        self.ingest_tables(*matrices)
        connection = open_database(self.database, readonly=True)
        try:
            tables = list_table_blocks(connection, 1)
        finally:
            connection.close()
        self.assertEqual(len(tables), 2)
        directories = []
        for table, matrix in zip(tables, matrices):
            record, created = table_service.archive_table(self.database, table['bloque_id'])
            self.assertTrue(created)
            self.assertEqual(json.loads(record['datos_json'])['filas'], matrix)
            self.assertEqual(record['revision'], 1)
            directories.append(record['ruta_archivo'])
        self.assertNotEqual(directories[0], directories[1])

    def test_history_excludes_old_reextractions_and_preserves_their_records(self):
        legacy = deepcopy(self.candidate)
        legacy['metodo'] = 'lineas'
        connection = open_database(self.database)
        try:
            with connection:
                connection.execute('''INSERT INTO TablasArchivadas
                    (bloque_id, revision, metodo, huella_datos, datos_json)
                    VALUES (?, 1, 'lineas', 'legacy', ?)''', (self.block_id, json.dumps(legacy)))
        finally:
            connection.close()
        saved, _ = table_service.archive_table(self.database, self.block_id, self.candidate)
        connection = open_database(self.database, readonly=True)
        try:
            self.assertEqual(len(list_archives(connection, self.block_id)), 2)
            self.assertEqual(len(list_archives(connection, self.block_id, saved_only=True)), 1)
            self.assertEqual(list_table_blocks(connection, 1)[0]['revisiones'], 1)
        finally:
            connection.close()
        with patch('builtins.input', return_value='1'):
            selected = table_viewer._choose_history(self.database, self.block_id)
        self.assertEqual(selected['tabla_id'], saved['tabla_id'])

    def test_main_menu_exposes_individual_table_workflow(self):
        with patch.object(initialize, 'DATABASE_PATH', self.database), patch.object(initialize, 'load_dataset_root', return_value=None), patch(
            'builtins.input', side_effect=['7', '0', '0']
        ):
            initialize.main()


if __name__ == '__main__':
    unittest.main()
