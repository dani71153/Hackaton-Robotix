"""Contexto, encabezados y comprobaciones sin alterar la matriz fuente."""

from copy import deepcopy
import unittest

from structure.table_structure import build_table_profile


class TableStructureTests(unittest.TestCase):
    def setUp(self):
        self.table = {'bloque_id': 10, 'estructura_id': 1, 'pagina': 2, 'tipo': 'tabla',
                      'bbox': [20, 100, 300, 200], 'project_id': 3, 'paper_id': 4,
                      'origen': 'datos.paginas[1].tablas[0]', 'sha256_fuente': 'pdfhash'}
        self.data = {'filas': [['Variable', 'Control (mg/dl)', 'Cases (mg/dl)'],
                               ['Age (yr)', '001', '2 .5'], ['Sex (%)', '', None]],
                     'numero_filas': 3, 'numero_columnas': 3}
        self.caption = self.block(11, 'Table 1. Study\n measurements', [20, 70, 300, 90])
        self.note = self.block(12, '* Sample note.\nContinuation.\n† Second note.\n', [20, 210, 300, 230])
        self.sections = [{'seccion_id': 5, 'titulo_original': 'Results'},
                         {'seccion_id': 6, 'titulo_original': 'Measurements'}]

    def block(self, identifier, text, bbox, **overrides):
        return {'bloque_id': identifier, 'estructura_id': 1, 'pagina': 2, 'tipo': 'parrafo',
                'bbox': bbox, 'texto': text, 'origen': f'datos.paginas[1].bloques[{identifier}]',
                'inicio_caracter': 50, 'fin_caracter': 50 + len(text), **overrides}

    def profile(self, blocks=None, data=None):
        return build_table_profile(self.table, data or self.data,
                                   [self.caption, self.note] if blocks is None else blocks, self.sections)

    def test_profile_preserves_values_and_tracks_context_and_headers(self):
        source = deepcopy((self.data, self.caption, self.note, self.sections))
        profile = self.profile()
        self.assertEqual(profile['titulo']['texto'], 'Table 1. Study measurements')
        self.assertEqual(profile['titulo']['texto_original'], self.caption['texto'])
        self.assertEqual(profile['encabezados']['filas'], [1])
        self.assertEqual(profile['encabezados']['columnas'][1]['texto'], 'Control (mg/dl)')
        self.assertEqual(profile['filas_cuerpo'], [2, 3])
        self.assertEqual(profile['secciones'], self.sections)
        self.assertEqual(profile['procedencia']['bloque_id'], 10)
        self.assertEqual((self.data, self.caption, self.note, self.sections), source)

    def test_notes_preserve_exact_fragments_and_unicode_offsets(self):
        notes = self.profile()['notas']
        self.assertEqual(len(notes), 2)
        for note in notes:
            evidence = note['evidencia']
            start, end = evidence['inicio_en_bloque'], evidence['fin_en_bloque']
            self.assertEqual(note['texto_original'], self.note['texto'][start:end])
            self.assertEqual(evidence['inicio_caracter'], 50 + start)
            self.assertEqual(evidence['fin_caracter'], 50 + end)
        self.assertIn('Continuation.', notes[0]['texto_original'])

    def test_units_are_literal_cell_references(self):
        profile = self.profile()
        for unit in profile['unidades']:
            cell = self.data['filas'][unit['fila'] - 1][unit['columna'] - 1]
            self.assertEqual(cell[unit['inicio_caracter']:unit['fin_caracter']], unit['texto'])
        self.assertEqual({unit['texto'] for unit in profile['unidades']}, {'mg/dl', 'yr', '%'})
        self.assertEqual(self.data['filas'][1][1:], ['001', '2 .5'])

    def test_context_from_other_pages_or_structures_is_excluded(self):
        foreign = [self.block(20, 'Table 9. Wrong paper', [20, 90, 300, 98], estructura_id=2),
                   self.block(21, '* Wrong page', [20, 201, 300, 208], pagina=3)]
        profile = self.profile(foreign)
        self.assertIsNone(profile['titulo'])
        self.assertEqual(profile['notas'], [])

    def test_nearby_tables_retain_their_own_captions_and_notes(self):
        second = dict(self.table, bloque_id=30, bbox=[20, 300, 300, 400])
        other_caption = self.block(31, 'Table 2. Other data', [20, 270, 300, 290])
        other_note = self.block(32, '* Other note.', [20, 410, 300, 430])
        blocks = [self.table, second, self.caption, self.note, other_caption, other_note]
        first = self.profile(blocks)
        other = build_table_profile(second, self.data, blocks)
        self.assertEqual(first['titulo']['evidencia']['bloque_id'], 11)
        self.assertEqual(other['titulo']['evidencia']['bloque_id'], 31)
        self.assertEqual({note['evidencia']['bloque_id'] for note in first['notas']}, {12})
        self.assertEqual({note['evidencia']['bloque_id'] for note in other['notas']}, {32})

    def test_ambiguous_shared_caption_and_note_are_not_assigned(self):
        left = dict(self.table, bbox=[20, 100, 150, 200])
        right = dict(self.table, bloque_id=30, bbox=[170, 100, 300, 200])
        blocks = [left, right, self.caption, self.note]
        for table in (left, right):
            profile = build_table_profile(table, self.data, blocks)
            self.assertIsNone(profile['titulo'])
            self.assertEqual(profile['notas'], [])

    def test_merged_headers_remain_pending_and_are_not_split(self):
        data = {'filas': [['Variable Control Cases', None, None], ['Age', '1', '2']]}
        original = deepcopy(data)
        profile = self.profile(data=data)
        self.assertEqual(profile['encabezados']['estado'], 'pendiente')
        self.assertEqual([item['texto'] for item in profile['encabezados']['columnas']], ['C1', 'C2', 'C3'])
        self.assertEqual(profile['filas_cuerpo'], [2])
        self.assertEqual(profile['filas_sin_clasificar'], [1])
        self.assertEqual(data, original)

    def test_numeric_first_row_is_not_assumed_to_be_a_header(self):
        profile = self.profile(data={'filas': [['001', '2.50'], ['002', '3.50']]})
        self.assertEqual(profile['encabezados']['filas'], [])
        self.assertEqual(profile['filas_cuerpo'], [1, 2])

    def test_caption_inside_matrix_is_preserved_and_identified(self):
        data = {'filas': [['Table 3. Summary', None], ['Group', 'Value'], ['Case', '001']]}
        profile = self.profile(blocks=[], data=data)
        self.assertEqual(profile['titulo']['fuente'], 'celda')
        self.assertEqual(profile['titulo']['evidencia']['fila'], 1)
        self.assertEqual(profile['filas_titulo'], [1])
        self.assertEqual(profile['encabezados']['filas'], [2])
        self.assertEqual(profile['filas_cuerpo'], [3])
        self.assertEqual(data['filas'][0][0], 'Table 3. Summary')

    def test_external_caption_cannot_replace_a_different_explicit_table_label(self):
        data = {'filas': [['Table 3. Summary', None], ['Group', 'Value'], ['Case', '001']]}
        profile = self.profile(data=data)
        self.assertEqual(profile['titulo']['texto'], 'Table 3. Summary')
        self.assertEqual(profile['titulo']['fuente'], 'celda')

    def test_unspecified_dimensions_are_distinguished_from_verified_dimensions(self):
        profile = self.profile(data={'filas': [['Group', 'Value'], ['Case', '001']]})
        self.assertIsNone(profile['verificacion']['dimensiones_coinciden'])

    def test_verification_distinguishes_null_empty_and_absent_cells(self):
        profile = self.profile(data={'filas': [['A', 'B', 'C'], ['x', '', None], ['y']],
                                     'numero_filas': 4, 'numero_columnas': 3})
        check = profile['verificacion']
        self.assertEqual(check['celdas_nulas'], 1)
        self.assertEqual(check['cadenas_vacias'], 1)
        self.assertEqual(check['celdas_ausentes'], 2)
        self.assertEqual(check['filas_irregulares'], [3])
        self.assertFalse(check['dimensiones_coinciden'])

    def test_stray_decimal_punctuation_is_reported_without_correction(self):
        data = {'filas': [['Group', 'Value'], ['Case', '179\n.']]}
        profile = self.profile(data=data)
        self.assertTrue(any('F2C2' in text for text in profile['verificacion']['incidencias']))
        self.assertEqual(data['filas'][1][1], '179\n.')


if __name__ == '__main__':
    unittest.main()
