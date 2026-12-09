"""Encabezados y contexto del cuerpo mezclados en una misma fila física."""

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
from services.table_service import archive_table, load_table, verify_archive
from storage.repository import open_database
from storage.table_repository import list_table_blocks
from structure.table_structure import build_table_profile, organize_table
from ui import table_viewer


def mixed_fixture():
    fragments, lines = [], []
    def add(row, text, box, bold=False):
        fragments.append({'id': len(fragments), 'fila': row, 'bbox': box, 'texto': text})
        lines.append({'texto': text, 'bbox': box, 'negrita': bold, 'tamano': 8,
                      'inicio_caracter': 0, 'fin_caracter': len(text)})
    add(1, 'Table 3. Risk', [5, 0, 100, 8])
    add(2, 'Model', [5, 15, 35, 23], True)
    add(2, 'Prediction Model', [190, 15, 310, 23], True)
    add(2, 'Without Genotype', [160, 30, 240, 38])
    add(2, 'Score', [190, 39, 210, 47])
    add(2, 'With Genotype', [265, 30, 335, 38])
    add(2, 'Score', [290, 39, 310, 47])
    add(2, 'Model 1: adjusted for sex', [5, 60, 125, 68], True)
    add(2, 'Male sex vs. female sex', [5, 75, 120, 83])
    rows = [['Table 3. Risk', None, None],
            ['\n'.join(item['texto'] for item in fragments if item['fila'] == 2), None, None],
            ['Odds ratio', '001.0', '1.31'], ['95% CI', None, '1.69'],
            ['Genotype score', '', ''], ['Odds ratio', '—', '1.12'],
            ['Model 2: adjusted for age', None, None], ['Age', '', ''],
            ['Odds ratio', '1.05', '1.05'], ['95% CI', '1.03–1.06', None],
            ['P value', '', '']]
    for row, values in enumerate(rows[2:], 3):
        top = 100 + (row - 3) * 20
        context = row in (5, 7, 8)
        add(row, values[0], [5 if context else 15, top, 125, top + 8], row == 7)
        for column, value in enumerate(values[1:], 1):
            if value:
                add(row, value, [90 + column * 100, top, 110 + column * 100, top + 8])
    table = {'bloque_id': 10, 'estructura_id': 1, 'pagina': 1, 'tipo': 'tabla',
             'bbox': [0, 0, 350, 300], 'fuente_json': json.dumps({'datos': {'paginas': [
                 {'pagina': 1, 'bloques': [{'lineas': lines}]}
             ]}})}
    data = {'filas': rows, 'numero_filas': len(rows), 'numero_columnas': 3,
            'reconstruccion': {'columnas': [[0, 150], [150, 250], [250, 350]], 'fragmentos_indice': fragments}}
    return table, data


class SegmentTests(unittest.TestCase):
    def test_complete_headers_and_context_from_same_physical_row(self):
        table, data = mixed_fixture()
        before = deepcopy((table, data))
        profile = build_table_profile(table, data)
        self.assertEqual([column['texto'] for column in profile['encabezados']['columnas']], [
            'Model', 'Prediction Model / Without Genotype Score', 'Prediction Model / With Genotype Score'])
        self.assertEqual(profile['encabezados']['estado'], 'propuesto')
        segment = profile['segmentacion']
        self.assertEqual(segment['filas_mixtas'], [2])
        self.assertEqual(len(segment['contextos']), 5)
        self.assertEqual(profile['filas_cuerpo'], [3, 4, 6, 9, 10, 11])
        self.assertEqual(profile['verificacion']['cuerpo']['numero_filas'], 6)
        self.assertEqual(profile['verificacion']['cuerpo']['celdas_nulas'], 2)
        self.assertEqual((table, data), before)

    def test_measurements_keep_source_values_and_model_variable_links(self):
        table, data = mixed_fixture()
        profile = build_table_profile(table, data)
        organized = organize_table(data['filas'], profile)
        self.assertEqual(organized['filas'][0], ['Model 1: adjusted for sex / Male sex vs. female sex / Odds ratio', '001.0', '1.31'])
        self.assertEqual(organized['filas'][2], ['Model 1: adjusted for sex / Genotype score / Odds ratio', '—', '1.12'])
        self.assertEqual(organized['filas'][3][0], 'Model 2: adjusted for age / Age / Odds ratio')
        for record, row in zip(organized['registros'], organized['filas']):
            self.assertEqual(record['valores'], data['filas'][record['fila_fuente'] - 1][1:])
            self.assertEqual(row[1:], record['valores'])
        self.assertEqual(organized['filas'][-1][-2:], ['', ''])
        variable = organized['contextos'][1]
        evidence = variable['fragmentos'][0]['evidencia_tipografica']
        self.assertFalse(evidence['negrita'])
        self.assertEqual(variable['fila_fuente'], 2)
        self.assertEqual(variable['padre_id'], organized['contextos'][0]['contexto_id'])

    def test_known_headers_do_not_invoke_fallback(self):
        table = {'bloque_id': 1, 'estructura_id': 1, 'pagina': 1}
        data = {'filas': [['Variable', 'Control', 'Cases'], ['Age', '001', '2']]}
        with patch('structure.table_structure.split_header_body', side_effect=AssertionError('No debe intervenir')):
            profile = build_table_profile(table, data)
        self.assertIsNone(profile['segmentacion'])
        self.assertEqual(organize_table(data['filas'], profile)['filas'], [['Age', '001', '2']])

    def test_missing_typography_keeps_header_pending(self):
        table, data = mixed_fixture()
        table.pop('fuente_json')
        profile = build_table_profile(table, data)
        self.assertIsNone(profile['segmentacion'])
        self.assertEqual(profile['encabezados']['estado'], 'pendiente')
        self.assertEqual(profile['filas_sin_clasificar'], [2])

    def test_typography_from_another_page_is_not_used(self):
        table, data = mixed_fixture()
        table['pagina'] = 2
        self.assertIsNone(build_table_profile(table, data)['segmentacion'])

    def test_unindented_measurements_keep_header_pending(self):
        table, data = mixed_fixture()
        for fragment in data['reconstruccion']['fragmentos_indice']:
            if fragment['fila'] == 3 and fragment['bbox'][0] == 15:
                fragment['bbox'][0] = 5
        self.assertIsNone(build_table_profile(table, data)['segmentacion'])

    def test_missing_fragment_or_duplicate_id_does_not_discard_text(self):
        for duplicate in (False, True):
            with self.subTest(duplicate=duplicate):
                table, data = mixed_fixture()
                fragments = data['reconstruccion']['fragmentos_indice']
                if duplicate:
                    fragments[-1]['id'] = fragments[0]['id']
                else:
                    fragments.pop()
                self.assertIsNone(build_table_profile(table, data)['segmentacion'])

    def test_numeric_values_without_label_do_not_get_invented_links(self):
        table, data = mixed_fixture()
        fragments = data['reconstruccion']['fragmentos_indice']
        data['filas'][3][0] = ''
        fragments[:] = [fragment for fragment in fragments if not (fragment['fila'] == 4 and fragment['texto'] == '95% CI')]
        self.assertIsNone(build_table_profile(table, data)['segmentacion'])

    def test_wrapped_context_keeps_all_fragments_and_enclosing_coordinates(self):
        table, data = mixed_fixture()
        fragments = data['reconstruccion']['fragmentos_indice']
        fragment = {'id': len(fragments), 'fila': 2, 'texto': 'with no family history', 'bbox': [5, 84, 145, 92]}
        fragments.append(fragment)
        data['filas'][1][0] += '\n' + fragment['texto']
        payload = json.loads(table['fuente_json'])
        payload['datos']['paginas'][0]['bloques'][0]['lineas'].append({**fragment, 'negrita': False})
        table['fuente_json'] = json.dumps(payload)
        profile = build_table_profile(table, data)
        variable = profile['segmentacion']['contextos'][1]
        self.assertEqual(variable['texto'], 'Male sex vs. female sex with no family history')
        self.assertEqual(variable['bbox'], [5, 75, 145, 92])
        self.assertEqual(len(variable['fragmentos']), 2)
        self.assertEqual(len(profile['filas_cuerpo']), 6)

    def test_new_group_without_variable_does_not_inherit_previous_variable(self):
        table, data = mixed_fixture()
        data['filas'][7] = ['', '', '']
        fragments = data['reconstruccion']['fragmentos_indice']
        fragments[:] = [fragment for fragment in fragments if fragment['fila'] != 8]
        self.assertIsNone(build_table_profile(table, data)['segmentacion'])


class SegmentPipelineTests(unittest.TestCase):
    def test_pdf_cache_display_and_versioned_archive_preserve_raw_data(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            database, pdf = root / 'database.db', root / 'paper.pdf'
            with redirect_stdout(io.StringIO()), patch.object(initialize, 'DATABASE_PATH', database):
                initialize.initialize_database()
            with pymupdf.open() as document:
                page = document.new_page(width=600, height=400)
                def put(text, x, baseline, bold=False):
                    page.insert_text((x, baseline), text, fontsize=7, fontname='hebo' if bold else 'helv')
                def centered(text, center, baseline, bold=False):
                    font = 'hebo' if bold else 'helv'
                    put(text, center - pymupdf.get_text_length(text, fontname=font, fontsize=7) / 2, baseline, bold)
                put('Table 3. Risk', 55, 65, True)
                put('Model', 55, 90, True)
                centered('Prediction Model', 400, 90, True)
                centered('Without Genotype', 350, 108)
                centered('With Genotype', 450, 108)
                centered('Score', 350, 117)
                centered('Score', 450, 117)
                put('Model 1: adjusted for sex', 55, 140, True)
                put('Male sex vs. female sex', 55, 154)
                body = [['Odds ratio', '001.0', '1.31'], ['95% CI', '1.02-1.68', '1.02-1.69'],
                        ['Genotype score', '', ''], ['Odds ratio', '-', '1.12'],
                        ['Model 2: adjusted for age', '', ''], ['Age', '', ''],
                        ['Odds ratio', '1.05', '1.05'], ['95% CI', '1.03-1.06', '1.03-1.06']]
                for index, values in enumerate(body):
                    context = index in (2, 4, 5)
                    put(values[0], 55 if context else 67, 175 + index * 20, index == 4)
                    for x, value in zip((340, 440), values[1:]):
                        if value:
                            put(value, x, 175 + index * 20)
                document.save(pdf)
            cells = [[[50, 50, 500, 75], None, None], [[50, 75, 500, 160], None, None]]
            cells.extend([[50, top, 300, top + 20], [300, top, 400, top + 20], [400, top, 500, top + 20]]
                         for top in range(160, 320, 20))
            index = {'tabla': 1, 'version_indice': 1, 'estado_extraccion': 'pendiente',
                     'bbox': [50, 50, 500, 320], 'numero_filas': len(cells), 'numero_columnas': 3, 'celdas': cells}
            payload = extract_file(pdf)
            payload['datos']['paginas'][0]['tablas'] = [index]
            connection = open_database(database)
            try:
                with connection:
                    connection.execute('INSERT INTO Proyectos(project_id,nombre,ruta) VALUES (1,?,?)', ('Mixed', str(root)))
                    connection.execute('INSERT INTO Papers(id,project_id,archivo,ruta,contenido) VALUES (1,1,?,?,?)',
                                       ('paper.pdf', str(pdf), json.dumps(payload)))
                ensure_paper_structure(connection, 1)
                block_id = list_table_blocks(connection, 1)[0]['bloque_id']
            finally:
                connection.close()
            with patch.object(pymupdf.Page, 'find_tables', side_effect=AssertionError('No debe redetectar')):
                run_second_pass(database, 1, progress=lambda message: None)
            connection = open_database(database, readonly=True)
            try:
                cached = connection.execute('SELECT datos_json FROM ExtraccionesTabla').fetchone()[0]
            finally:
                connection.close()
            with patch.object(pymupdf, 'open', side_effect=AssertionError('La ficha debe funcionar desde caché')):
                context, candidate = load_table(database, block_id)
            self.assertEqual(candidate['filas'], json.loads(cached)['filas'])
            profile = candidate['ficha']
            self.assertEqual(profile['encabezados']['columnas'][1]['texto'], 'Prediction Model / Without Genotype Score')
            self.assertEqual(len(profile['filas_cuerpo']), 5)
            with patch.object(table_viewer, 'terminal_width', return_value=160):
                preview = table_viewer._preview(context, candidate)
                original = table_viewer._preview(context, candidate, original=True)
            self.assertIn('5 filas de datos', preview)
            self.assertIn('Model 1: adjusted for sex', preview)
            self.assertIn('↳ Genotype score', preview)
            self.assertIn('001.0', preview)
            self.assertIn('MATRIZ ORIGINAL', original)
            self.assertIn('Filas físicas compartidas', table_viewer._profile_text(candidate))
            record, created = archive_table(database, block_id, candidate)
            self.assertTrue(created)
            verify_archive(record)
            same, created = archive_table(database, block_id, candidate)
            self.assertFalse(created)
            self.assertEqual(same['tabla_id'], record['tabla_id'])
            folder = Path(record['ruta_archivo'])
            saved = json.loads((folder / 'tabla.json').read_text(encoding='utf-8'))['extraccion']
            self.assertEqual(saved['filas'], candidate['filas'])
            self.assertEqual(saved['filas_indice'], candidate['filas_indice'])
            self.assertEqual(saved['ficha']['segmentacion'], profile['segmentacion'])
            with (folder / 'tabla.csv').open(encoding='utf-8-sig', newline='') as source:
                rows = list(csv.reader(source))
            self.assertEqual(rows[1:], candidate['tabla_organizada']['filas'])
            self.assertEqual(rows[1][1:], ['001.0', '1.31'])
            self.assertEqual(rows[-1][0], 'Model 2: adjusted for age / Age / 95% CI')
            book = openpyxl.load_workbook(folder / 'tabla.xlsx', read_only=True, data_only=False)
            try:
                self.assertEqual([list(row) for row in book['Tabla'].values], rows)
                details = list(book['Ficha'].values)
                self.assertTrue(any(row[0] == 'Filas físicas mixtas' and row[1] == '2' for row in details))
            finally:
                book.close()
            connection = open_database(database, readonly=True)
            try:
                self.assertEqual(connection.execute('SELECT datos_json FROM ExtraccionesTabla').fetchone()[0], cached)
                self.assertEqual(connection.execute('SELECT contenido FROM Papers').fetchone()[0], json.dumps(payload))
                self.assertEqual(connection.execute('PRAGMA foreign_key_check').fetchall(), [])
            finally:
                connection.close()


if __name__ == '__main__':
    unittest.main()
