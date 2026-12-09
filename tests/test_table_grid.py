"""Regresión de títulos, encabezados y filas agrupadas en una sola celda."""

from contextlib import redirect_stdout
from copy import deepcopy
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import openpyxl
import pymupdf

import initialize
from extractors.dispatcher import extract_file
from extractors.pdf_table_extractor import index_fingerprint
from services.structure_service import ensure_paper_structure
from services.table_extraction_service import run_second_pass
from services.table_service import archive_table, load_table
from storage.repository import open_database
from storage.table_repository import list_table_blocks
from structure.table_grid import reconstruct_grid
from ui import console_formatting, table_viewer


class GridTests(unittest.TestCase):
    def setUp(self):
        self.index = {'numero_columnas': 3, 'celdas': [
            [[0, 0, 60, 10], [60, 0, 100, 10], [100, 0, 140, 10]],
            [[0, 10, 140, 20], None, None],
            [[0, 20, 60, 30], [60, 20, 100, 30], [100, 20, 140, 30]],
        ]}
        self.rows = [['A', '1', '2'], ['Subjects 001 024', None, None], ['B', '3', '4']]
        self.lines = [
            {'bbox': [5, 12, 40, 18], 'texto': 'Subjects'},
            {'bbox': [70, 12, 85, 18], 'texto': '001'},
            {'bbox': [110, 12, 125, 18], 'texto': '024'},
        ]

    def test_aligned_text_repairs_a_merged_row_without_mutating_input(self):
        before = deepcopy((self.index, self.rows, self.lines))
        result, details = reconstruct_grid(self.index, self.rows, self.lines)
        self.assertEqual(result[1], ['Subjects', '001', '024'])
        self.assertEqual(details['filas_reconstruidas'], [2])
        self.assertEqual((self.index, self.rows, self.lines), before)

    def test_missing_characters_prevent_reconstruction(self):
        self.lines[-1]['texto'] = '02'
        result, details = reconstruct_grid(self.index, self.rows, self.lines)
        self.assertEqual(result, self.rows)
        self.assertEqual(details['filas_reconstruidas'], [])
        self.assertTrue(details['incidencias'])

    def test_caption_is_not_distributed_across_data_columns(self):
        self.rows[1] = ['Table 1. Subjects 001 024', None, None]
        self.lines[0]['texto'] = 'Table 1. Subjects'
        result, details = reconstruct_grid(self.index, self.rows, self.lines)
        self.assertEqual(result, self.rows)
        self.assertEqual(details['filas_reconstruidas'], [])

    def test_one_anchor_row_is_insufficient(self):
        self.index['celdas'][-1] = [[0, 20, 140, 30], None, None]
        result, details = reconstruct_grid(self.index, self.rows, self.lines)
        self.assertEqual(result, self.rows)
        self.assertEqual(details['columnas'], [])

    def test_cross_column_paragraph_is_not_split(self):
        self.lines = [{'bbox': [5, 12, 130, 18], 'texto': 'Subjects 001 024'}]
        result, details = reconstruct_grid(self.index, self.rows, self.lines)
        self.assertEqual(result, self.rows)
        self.assertEqual(details['filas_reconstruidas'], [])

    def test_text_on_different_heights_is_not_assumed_to_be_separate_columns(self):
        self.lines[1]['bbox'] = [70, 15, 85, 17]
        self.lines[2]['bbox'] = [110, 18, 125, 19]
        self.lines[0]['bbox'] = [5, 10, 40, 12]
        result, details = reconstruct_grid(self.index, self.rows, self.lines)
        self.assertEqual(result, self.rows)
        self.assertEqual(details['filas_reconstruidas'], [])


class GridPipelineTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = self.root / 'database.db'
        self.pdf = self.root / 'paper.pdf'
        with redirect_stdout(io.StringIO()), patch.object(initialize, 'DATABASE_PATH', self.database):
            initialize.initialize_database()
        with pymupdf.open() as document:
            page = document.new_page()
            page.insert_text((50, 80), 'Table 1. Participant characteristics', fontsize=10)
            page.insert_text((50, 120), 'Characteristic', fontsize=10)
            page.insert_text((345, 120), 'Examination Period', fontsize=10)
            for number, x in enumerate((260, 360, 460), 1):
                page.insert_text((x, 140), f'Period {number}, Examinations', fontsize=8)
                page.insert_text((x, 152), f'Years {number} and {number + 1}', fontsize=8)
            self.body = [['Duration (yr)', '7.9', '7.8', '10.6'],
                         ['No. of subjects', '2188', '1916', '2026'],
                         ['Age (yr)', '35', '42', '50'],
                         ['Female sex (%)', '53.2', '52.7', '52.2']]
            for row, values in enumerate(self.body):
                for column, (x, value) in enumerate(zip((50, 270, 370, 470), values)):
                    page.insert_text((x, 175 + row * 20), value, fontsize=10)
            document.save(self.pdf)
        self.index = {'tabla': 1, 'version_indice': 1, 'estado_extraccion': 'pendiente',
                      'bbox': [40, 60, 540, 240], 'numero_filas': 6, 'numero_columnas': 4,
                      'celdas': [[[40, 60, 540, 100], None, None, None],
                                 [[40, 100, 540, 160], None, None, None]]}
        for row in range(4):
            top = 160 + row * 20
            self.index['celdas'].append([[40, top, 240, top + 20], [240, top, 340, top + 20],
                                        [340, top, 440, top + 20], [440, top, 540, top + 20]]
                                       if row % 2 == 0 else [[40, top, 540, top + 20], None, None, None])
        payload = extract_file(self.pdf)
        payload['datos']['paginas'][0]['tablas'] = [self.index]
        connection = open_database(self.database)
        try:
            with connection:
                connection.execute('INSERT INTO Proyectos(project_id,nombre,ruta) VALUES (1,?,?)', ('Example', str(self.root)))
                connection.execute('INSERT INTO Papers(id,project_id,archivo,ruta,contenido) VALUES (1,1,?,?,?)',
                                   ('paper.pdf', str(self.pdf), json.dumps(payload)))
            ensure_paper_structure(connection, 1)
            self.block_id = list_table_blocks(connection, 1)[0]['bloque_id']
        finally:
            connection.close()

    def extract(self):
        with patch.object(pymupdf.Page, 'find_tables', side_effect=AssertionError('La segunda pasada no debe detectar otra vez')):
            run_second_pass(self.database, 1, progress=lambda message: None)
        return load_table(self.database, self.block_id)

    def test_regression_separates_caption_header_groups_and_all_body_values(self):
        _, candidate = self.extract()
        self.assertEqual(candidate['tabla_organizada']['filas'], self.body)
        self.assertEqual(candidate['ficha']['filas_titulo'], [1])
        self.assertEqual(candidate['ficha']['encabezados']['filas'], [2])
        self.assertEqual(candidate['ficha']['encabezados']['grupos'][0]['columnas'], [2, 3, 4])
        self.assertEqual(candidate['filas_indice'][3][1:], [None, None, None])
        self.assertEqual(candidate['filas'][3], self.body[1])
        self.assertEqual(candidate['ficha']['verificacion']['incidencias'], [])

    def test_console_body_excludes_metadata_and_can_show_original_matrix(self):
        context, candidate = self.extract()
        for width in (50, 100):
            with patch.object(console_formatting.shutil, 'get_terminal_size', return_value=__import__('os').terminal_size((width, 40))):
                preview = table_viewer._preview(context, candidate)
                original = table_viewer._preview(context, candidate, original=True)
            grid = preview.split('\n\n')[1]
            self.assertNotIn('Table 1.', grid)
            grid_lines = grid.splitlines()
            header_end = next(index for index, line in enumerate(grid_lines[1:], 1) if line.startswith('+'))
            header_lines = grid_lines[1:header_end]
            visible_columns = len(header_lines[0].split('|')) - 3
            self.assertEqual(visible_columns, candidate['numero_columnas'])
            for column in range(visible_columns):
                displayed = ''.join(line.split('|')[column + 2].strip() for line in header_lines)
                expected = candidate['ficha']['encabezados']['columnas'][column]['texto']
                self.assertEqual(''.join(displayed.split()), ''.join(expected.split()))
            self.assertNotIn('Examination Period', '\n'.join(grid_lines[header_end + 1:]))
            self.assertIn('2188', grid)
            self.assertIn('4 filas de datos', preview)
            self.assertIn('Table 1.', original.split('\n\n')[1])
            self.assertTrue(all(len(line) <= width - 2 for line in preview.splitlines()))

    def test_csv_and_excel_contain_headers_and_body_with_raw_data_in_json(self):
        _, candidate = self.extract()
        record, _ = archive_table(self.database, self.block_id, candidate)
        folder = Path(record['ruta_archivo'])
        with (folder / 'tabla.csv').open(encoding='utf-8-sig', newline='') as source:
            rows = list(csv.reader(source))
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[0], candidate['tabla_organizada']['encabezados'])
        self.assertEqual(rows[1:], self.body)
        self.assertFalse(any('Table 1.' in cell for row in rows for cell in row))
        book = openpyxl.load_workbook(folder / 'tabla.xlsx', read_only=True, data_only=False)
        try:
            self.assertEqual([list(row) for row in book['Tabla'].values], rows)
        finally:
            book.close()
        exported = json.loads((folder / 'tabla.json').read_text(encoding='utf-8'))['extraccion']
        self.assertEqual(exported['filas_indice'], candidate['filas_indice'])
        self.assertEqual(exported['tabla_organizada']['filas'], self.body)

    def test_new_reader_preserves_the_previous_extraction_version(self):
        connection = open_database(self.database)
        try:
            context = connection.execute('SELECT sha256 FROM EstructurasPaper WHERE activa=1').fetchone()
            with connection:
                connection.execute('''INSERT INTO ExtraccionesTabla
                    (bloque_id,sha256_pdf,huella_indice,version_extractor,estado,datos_json)
                    VALUES (?,?,?,'1.0','extraida',?)''', (self.block_id, context['sha256'], index_fingerprint(self.index), '{"legacy":true}'))
        finally:
            connection.close()
        self.extract()
        connection = open_database(self.database, readonly=True)
        try:
            versions = list(connection.execute('SELECT version_extractor,datos_json FROM ExtraccionesTabla ORDER BY extraccion_id'))
            self.assertEqual(len(versions), 2)
            self.assertEqual(versions[0]['datos_json'], '{"legacy":true}')
            self.assertEqual(versions[1]['version_extractor'], '3.0')
        finally:
            connection.close()


if __name__ == '__main__':
    unittest.main()
