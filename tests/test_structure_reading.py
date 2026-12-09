"""Lectura continua sin confundir fragmentos tabulares con el cuerpo del paper."""

from contextlib import redirect_stdout
from copy import deepcopy
import io
import json
import unittest
from unittest.mock import patch

from ui import database_viewer, structure_viewer
from ui.structure_reading import _text, reading_selection


def selection_fixture():
    def block(identifier, kind, text, page, box):
        return {'bloque_id': identifier, 'tipo': kind, 'texto': text, 'pagina': page,
                'seccion_id': 1, 'bbox': json.dumps(box), 'datos': '{}', 'origen': 'source',
                'inicio_caracter': 0, 'fin_caracter': len(text)}
    blocks = [
        block(386, 'encabezado', 'Study Sample', 2, [210, 20, 400, 30]),
        block(387, 'parrafo', 'People of Euro-\npean ancestry. The Fram\u00ad\n', 2, [210, 35, 400, 60]),
        block(388, 'texto_tabla', 'Table 1. Participants', 2, [15, 85, 390, 95]),
        block(389, 'texto_tabla', 'Age 001 120±14.7', 2, [15, 100, 390, 110]),
        block(404, 'tabla', '', 2, [10, 80, 400, 150]),
        block(405, 'parrafo', '* A sam-\nple note.\n† Duration in years.', 2, [10, 155, 400, 180]),
        block(406, 'pie_pagina', 'Journal · 2008', 2, [10, 200, 400, 210]),
        block(411, 'parrafo', 'ingham Offspring Study approved the work, and\n', 3, [10, 20, 200, 90]),
        block(412, 'parrafo', 'written consent was obtained from all participants.', 3, [210, 20, 400, 40]),
    ]
    blocks[4]['datos'] = json.dumps({'version_indice': 1, 'numero_filas': 4, 'numero_columnas': 2})
    candidate = {'numero_columnas': 2, 'ficha': {
        'titulo': {'texto': 'Table 1. Participants'}, 'filas_cuerpo': [3, 4],
        'notas': [{'texto_original': '* A sam-\nple note.', 'evidencia': {'bloque_id': 405}},
                  {'texto_original': '† Duration in years.', 'evidencia': {'bloque_id': 405}}],
    }}
    vocabulary = block(999, 'parrafo', 'European sample participants.', 5, [10, 20, 400, 40])
    vocabulary['seccion_id'] = 2
    return blocks, {404: candidate}, [*blocks, vocabulary]


class StructureReadingTests(unittest.TestCase):
    def test_hyphen_continuation_with_overlapping_ocr_boxes_stays_in_one_paragraph(self):
        base, _, _ = selection_fixture()
        first, second = deepcopy(base[1]), deepcopy(base[-2])
        first.update({'texto': 'An association of apolipoprotein E type 4 allele (APOE-\n',
                      'bbox': json.dumps([53, 200, 293, 319.3]), 'pagina': 1,
                      'metadatos': json.dumps({'tamano_fuente': 9.43})})
        second.update({'texto': 'e4) and Alzheimer disease is suggested.\n',
                       'bbox': json.dumps([54.2, 313.2, 293.5, 389.7]), 'pagina': 1,
                       'metadatos': json.dumps({'tamano_fuente': 8.43})})
        original = deepcopy((first, second))
        text = reading_selection([first, second], 'ABSTRACT', 98)
        self.assertIn('(APOE-e4)', text)
        self.assertEqual((first, second), original)
        # Sin guion no se confunde una caja solapada con una continuación.
        first['texto'] = 'A complete original observation.\n'
        text = reading_selection([first, second], 'ABSTRACT', 98)
        self.assertIn('observation.\n\ne4)', text)

    def test_paragraph_continues_across_table_notes_page_and_column(self):
        blocks, views, source = selection_fixture()
        before = deepcopy((blocks, views, source))
        text = reading_selection(blocks, 'Study Sample', 98, views, source)
        plain = ' '.join(text.split())
        self.assertIn('People of European ancestry. The Framingham Offspring Study', plain)
        self.assertIn('and written consent was obtained from all participants.', plain)
        self.assertNotIn('B0387', text)
        self.assertNotIn('TEXTO DE TABLA', text)
        self.assertNotIn('Age 001', text)
        self.assertEqual(text.count('Table 1. Participants'), 1)
        self.assertIn('2 filas de datos × 2 columnas', text)
        self.assertIn('opción 7', text)
        self.assertLess(text.index('written consent'), text.index('TABLAS DE ESTA SELECCIÓN'))
        self.assertLess(text.index('TABLAS DE ESTA SELECCIÓN'), text.index('NOTAS DE LAS TABLAS'))
        self.assertIn('* A sample note.', text)
        self.assertIn('Journal · 2008', text)
        self.assertEqual((blocks, views, source), before)

    def test_technical_view_keeps_individual_blocks_and_table_fragments(self):
        blocks, _, _ = selection_fixture()
        text = structure_viewer._blocks_text(blocks, detailed=True)
        self.assertIn('B0387', text)
        self.assertIn('B0389', text)
        self.assertIn('Age 001 120±14.7', text)
        self.assertIn('Bloques.bloque_id=', text)
        self.assertIn('Coordenadas PDF:', text)

    def test_pending_table_still_separates_explicit_notes_without_extracting(self):
        blocks, _, source = selection_fixture()
        text = reading_selection(blocks, 'Study Sample', 98, source_blocks=source)
        plain = ' '.join(text.split())
        self.assertIn('The Framingham Offspring Study', plain)
        self.assertIn('segunda pasada pendiente', text)
        self.assertIn('* A sample note.', text)
        self.assertIn('† Duration in years.', text)

    def test_unassociated_table_fragments_remain_visible(self):
        blocks, _, _ = selection_fixture()
        fragment = blocks[3]
        text = reading_selection([fragment], 'Search', 98)
        self.assertIn('TEXTO TABULAR SIN MATRIZ', text)
        self.assertIn('Age 001 120±14.7', text)

    def test_table_fragment_outside_indexed_region_is_not_discarded(self):
        blocks, _, _ = selection_fixture()
        blocks[3]['bbox'] = json.dumps([450, 100, 550, 110])
        text = reading_selection(blocks, 'Study Sample', 98)
        self.assertIn('Age 001 120±14.7', text)

    def test_missing_note_geometry_does_not_hide_the_text(self):
        blocks, _, _ = selection_fixture()
        blocks[5]['bbox'] = None
        text = reading_selection(blocks, 'Study Sample', 98)
        self.assertIn('A sample note.', text)
        self.assertNotIn('NOTAS DE LAS TABLAS', text)

    def test_missing_passages_in_search_results_are_not_joined(self):
        blocks, _, source = selection_fixture()
        unrelated = deepcopy(blocks[-1])
        unrelated.update({'bloque_id': 700, 'texto': 'An intervening paragraph.', 'bbox': json.dumps([10, 20, 200, 30])})
        source.insert(source.index(blocks[-2]), unrelated)
        text = reading_selection([blocks[1], blocks[-2]], 'Search', 98, source_blocks=source)
        self.assertNotIn('The Framingham', text)
        self.assertIn('The Fram', text)
        self.assertIn('ingham Offspring', text)

    def test_different_sections_and_nonadjacent_pages_are_not_joined(self):
        for field, value in (('seccion_id', 2), ('pagina', 8)):
            with self.subTest(field=field):
                blocks, _, _ = selection_fixture()
                following = deepcopy(blocks[-2])
                following[field] = value
                text = reading_selection([blocks[1], following], 'Search', 98)
                self.assertNotIn('The Framingham', text)

    def test_visible_hyphens_need_unambiguous_document_evidence(self):
        self.assertEqual(_text('Euro-\npean', {'european'}), 'European')
        self.assertEqual(_text('Euro-\npean'), 'Euro-pean')
        self.assertEqual(_text('re-\ncreation', {'recreation', 're-creation'}), 're-creation')
        self.assertEqual(_text('follow-\nup', {'follow-up'}), 'follow-up')
        self.assertEqual(_text('fol-\nlow-up', {'follow-up'}), 'follow-up')
        self.assertEqual(_text('120±14.7 001 95% CI 1.02–1.68'), '120±14.7 001 95% CI 1.02–1.68')

    def test_reading_and_technical_views_fit_narrow_consoles(self):
        blocks, views, source = selection_fixture()
        for width in (30, 42, 78, 98):
            with self.subTest(width=width):
                text = reading_selection(blocks, 'Study Sample', width, views, source)
                self.assertTrue(all(len(line) <= width for line in text.splitlines()))
                self.assertIn('Study Sample', text)

    def test_menu_loads_cached_table_without_starting_extraction(self):
        blocks, views, source = selection_fixture()
        with patch.object(structure_viewer, 'load_table', return_value=({}, views[404])) as load, patch.object(
            structure_viewer, '_print_paginated', return_value=True
        ) as display:
            structure_viewer._show_blocks('database.db', blocks, 'Study Sample', False, source)
        load.assert_called_once_with('database.db', 404)
        self.assertIn('contenido guardado', display.call_args.args[0])
        self.assertEqual(display.call_args.kwargs['heading'], 'Study Sample')

    def test_reading_heading_is_repeated_after_clear_on_each_screen(self):
        output = io.StringIO()
        with redirect_stdout(output), patch.object(database_viewer, 'clear_screen') as clear, patch(
            'builtins.input', return_value=''
        ):
            database_viewer._print_paginated('\n'.join(f'Line {i}' for i in range(10)), page_lines=8, heading='Study Sample')
        self.assertEqual(clear.call_count, 2)
        self.assertEqual(output.getvalue().count('Study Sample'), 2)
        self.assertIn('Line 9', output.getvalue())


if __name__ == '__main__':
    unittest.main()
