"""Encabezados anidados, alturas distintas, medidas y cobertura del texto."""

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
from services.structure_service import ensure_paper_structure
from services.table_extraction_service import run_second_pass
from services.table_service import archive_table, load_table
from storage.repository import open_database
from storage.table_repository import list_table_blocks
from structure.table_headers import resolve_headers


def nested_header_fixture():
    bounds = [[column * 50, (column + 1) * 50] for column in range(9)]
    fragments = []
    def add(text, left, top, right, bottom):
        fragments.append({'id': len(fragments), 'fila': 2, 'bbox': [left, top, right, bottom], 'texto': text})
    add('Genotype Frequencies', 110, 40, 190, 48)
    for number, text in enumerate(('No Risk Allele', '1 Risk Allele', '2 Risk Alleles')):
        add(text, number * 100 + 25, 54, number * 100 + 75, 62)
        add('No Diabetes', number * 100 + 3, 68, number * 100 + 47, 76)
        add('Diabetes', number * 100 + 60, 68, number * 100 + 90, 76)
    add('Risk-Allele Frequency', 301, 22, 349, 30)
    add('in Those without', 305, 31, 345, 39)
    add('Diabetes', 310, 40, 340, 48)
    add('Odds Ratio per Risk', 352, 4, 398, 12)
    add('Allele for Diabetes', 352, 13, 398, 21)
    add('in Framingham', 355, 22, 395, 30)
    add('Offspring Study', 355, 31, 395, 39)
    add('(95% CI)', 360, 40, 390, 48)
    add('P Value', 407, 40, 443, 48)
    add('no. of patients (%)', 110, 82, 190, 90)
    add('%', 320, 82, 330, 90)
    text = '\n'.join(fragment['texto'] for fragment in fragments)
    rows = [[''] + [None] * 8, [text] + [None] * 8]
    return rows, bounds, fragments


class HeaderTreeTests(unittest.TestCase):
    def test_three_levels_and_independent_multiline_headers(self):
        rows, bounds, fragments = nested_header_fixture()
        before = deepcopy((rows, bounds, fragments))
        result = resolve_headers(rows, [2], bounds, fragments)
        self.assertEqual(result['columnas'][0]['ruta'], ['Genotype Frequencies', 'No Risk Allele', 'No Diabetes'])
        self.assertEqual(result['columnas'][5]['ruta'], ['Genotype Frequencies', '2 Risk Alleles', 'Diabetes'])
        self.assertEqual(result['columnas'][6]['ruta'], ['Risk-Allele Frequency in Those without Diabetes'])
        self.assertEqual(result['columnas'][7]['ruta'], ['Odds Ratio per Risk Allele for Diabetes in Framingham Offspring Study (95% CI)'])
        self.assertEqual(result['columnas'][8]['ruta'], ['P Value'])
        self.assertEqual(result['grupos'][0]['columnas'], list(range(1, 7)))
        self.assertEqual(len({column['texto'] for column in result['columnas']}), 9)
        self.assertEqual((rows, bounds, fragments), before)

    def test_measures_are_associated_without_becoming_header_names(self):
        rows, bounds, fragments = nested_header_fixture()
        result = resolve_headers(rows, [2], bounds, fragments)
        measures = {measure['texto']: measure['columnas'] for measure in result['medidas']}
        self.assertEqual(measures['no. of patients (%)'], [1, 2, 3, 4, 5, 6])
        self.assertEqual(measures['%'], [7])
        self.assertNotIn('no. of patients', result['columnas'][0]['texto'])
        self.assertEqual(result['columnas'][6]['medidas'][0]['texto'], '%')

    def test_four_levels_use_the_same_tree_algorithm(self):
        bounds = [[column * 50, (column + 1) * 50] for column in range(8)]
        fragments = []
        def add(text, center, top):
            fragments.append({'id': len(fragments), 'fila': 1,
                              'bbox': [center - 15, top, center + 15, top + 8], 'texto': text})
        add('All groups', 200, 0)
        for group in range(2):
            add(f'Group {group}', 100 + group * 200, 15)
        for subgroup in range(4):
            add(f'Subgroup {subgroup}', 50 + subgroup * 100, 30)
        for column in range(8):
            add(f'Leaf {column}', 25 + column * 50, 45)
        rows = [['\n'.join(fragment['texto'] for fragment in fragments)] + [None] * 7]
        result = resolve_headers(rows, [1], bounds, fragments)
        self.assertEqual(result['columnas'][0]['ruta'], ['All groups', 'Group 0', 'Subgroup 0', 'Leaf 0'])
        self.assertEqual(result['columnas'][7]['ruta'], ['All groups', 'Group 1', 'Subgroup 3', 'Leaf 7'])

    def test_missing_text_prevents_an_incomplete_tree(self):
        rows, bounds, fragments = nested_header_fixture()
        self.assertIsNone(resolve_headers(rows, [2], bounds, fragments[:-1]))

    def test_missing_leaf_is_not_filled_with_an_invented_name(self):
        rows, bounds, fragments = nested_header_fixture()
        fragments = [fragment for fragment in fragments if fragment['id'] != 3]
        rows[1][0] = '\n'.join(fragment['texto'] for fragment in fragments)
        self.assertIsNone(resolve_headers(rows, [2], bounds, fragments))

    def test_conflicting_labels_for_one_column_remain_unresolved(self):
        bounds = [[0, 50], [50, 100]]
        fragments = [{'id': 0, 'fila': 1, 'bbox': [5, 0, 45, 8], 'texto': 'First label'},
                     {'id': 1, 'fila': 1, 'bbox': [5, 20, 45, 28], 'texto': 'Other label'},
                     {'id': 2, 'fila': 1, 'bbox': [55, 20, 95, 28], 'texto': 'Value'}]
        rows = [['\n'.join(fragment['texto'] for fragment in fragments), None]]
        self.assertIsNone(resolve_headers(rows, [1], bounds, fragments))


class HeaderPipelineTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = self.root / 'database.db'
        self.pdf = self.root / 'paper.pdf'
        with redirect_stdout(io.StringIO()), patch.object(initialize, 'DATABASE_PATH', self.database):
            initialize.initialize_database()
        with pymupdf.open() as document:
            page = document.new_page(width=600, height=500)
            def put(text, x, baseline):
                page.insert_text((x, baseline), text, fontsize=7)
            def centered(text, center, baseline):
                put(text, center - pymupdf.get_text_length(text, fontsize=7) / 2, baseline)
            centered('Genotype Frequencies', 200, 94)
            for group, label in enumerate(('No Risk Allele', '1 Risk Allele', '2 Risk Alleles')):
                centered(label, 100 + group * 100, 110)
                put('No Diabetes', 55 + group * 100, 126)
                put('Diabetes', 110 + group * 100, 126)
            for text, baseline in (('Risk-Allele Frequency', 76), ('in Those without', 85), ('Diabetes', 94)):
                put(text, 352, baseline)
            for text, baseline in (('Odds Ratio per Risk', 49), ('Allele for Diabetes', 58),
                                   ('in Framingham', 67), ('Offspring Study', 76), ('Participants', 85), ('(95% CI)', 94)):
                put(text, 427, baseline)
            put('P Value', 505, 94)
            put('no. of patients (%)', 158, 142)
            put('%', 380, 142)
            self.body = [['1716 (80.9)', '206 (80.8)', '379 (17.9)', '44 (17.3)', '26 (1.2)', '5 (2.0)', '10.2', '1.11 (0.83-1.48)', '0.48'],
                         ['001 (1.0)', '002 (2.0)', '003 (3.0)', '004 (4.0)', '005 (5.0)', '006 (6.0)', '12.5', '1.05 (0.8-1.2)', '0.001']]
            starts = [50, 100, 150, 200, 250, 300, 350, 425, 500]
            ends = [100, 150, 200, 250, 300, 350, 425, 500, 550]
            for row, values in enumerate(self.body):
                for x, value in zip(starts, values):
                    put(value, x + 2, 165 + row * 20)
            document.save(self.pdf)
        index = {'tabla': 1, 'version_indice': 1, 'estado_extraccion': 'pendiente', 'bbox': [50, 20, 550, 190],
                 'numero_filas': 4, 'numero_columnas': 9,
                 'celdas': [[[50, 20, 550, 40]] + [None] * 8, [[50, 40, 550, 150]] + [None] * 8,
                            [[left, 150, right, 170] for left, right in zip(starts, ends)],
                            [[left, 170, right, 190] for left, right in zip(starts, ends)]]}
        payload = extract_file(self.pdf)
        payload['datos']['paginas'][0]['tablas'] = [index]
        connection = open_database(self.database)
        try:
            with connection:
                connection.execute('INSERT INTO Proyectos(project_id,nombre,ruta) VALUES (1,?,?)', ('Nested', str(self.root)))
                connection.execute('INSERT INTO Papers(id,project_id,archivo,ruta,contenido) VALUES (1,1,?,?,?)',
                                   ('paper.pdf', str(self.pdf), json.dumps(payload)))
            ensure_paper_structure(connection, 1)
            self.block_id = list_table_blocks(connection, 1)[0]['bloque_id']
        finally:
            connection.close()

    def test_indexed_header_tree_is_exported_without_changing_body_values(self):
        with patch.object(pymupdf.Page, 'find_tables', side_effect=AssertionError('No debe detectar de nuevo')):
            run_second_pass(self.database, 1, progress=lambda message: None)
        _, candidate = load_table(self.database, self.block_id)
        profile = candidate['ficha']
        self.assertEqual(profile['encabezados']['estado'], 'propuesto')
        self.assertEqual(profile['filas_vacias'], [1])
        self.assertEqual(profile['encabezados']['filas'], [2])
        self.assertEqual(profile['filas_cuerpo'], [3, 4])
        self.assertEqual(candidate['tabla_organizada']['filas'], self.body)
        self.assertEqual(profile['encabezados']['columnas'][0]['ruta'], ['Genotype Frequencies', 'No Risk Allele', 'No Diabetes'])
        self.assertEqual(len(profile['encabezados']['columnas']), 9)
        record, _ = archive_table(self.database, self.block_id, candidate)
        folder = Path(record['ruta_archivo'])
        with (folder / 'tabla.csv').open(encoding='utf-8-sig', newline='') as source:
            rows = list(csv.reader(source))
        self.assertEqual(rows[1:], self.body)
        self.assertEqual(rows[0][0], 'Genotype Frequencies / No Risk Allele / No Diabetes')
        self.assertNotIn('no. of patients (%)', rows[0])
        book = openpyxl.load_workbook(folder / 'tabla.xlsx', read_only=True, data_only=False)
        try:
            self.assertEqual([list(row) for row in book['Tabla'].values], rows)
        finally:
            book.close()
        saved = json.loads((folder / 'ficha.json').read_text(encoding='utf-8'))
        self.assertEqual(saved['encabezados']['arbol'], profile['encabezados']['arbol'])
        self.assertEqual(saved['medidas_encabezado'][0]['columnas'], [1, 2, 3, 4, 5, 6])


if __name__ == '__main__':
    unittest.main()
