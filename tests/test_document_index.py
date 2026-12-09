"""El índice permite leer todas las páginas, aunque carezcan de encabezados."""

from collections import Counter
from contextlib import redirect_stdout
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import initialize
from services.structure_service import generate_for_paper
from storage.repository import open_database
from structure.document_index import build_document_index, indexed_blocks
from ui import console_formatting, structure_viewer


def document_fixture():
    def source(text, top=100, heading=False):
        return {'texto': text + '\n', 'bbox': [50, top, 500, top + 14], 'lineas': [
            {'texto': text, 'bbox': [50, top, 500, top + 14], 'inicio_caracter': 0,
             'fin_caracter': len(text) + 1, 'tamano': 12 if heading else 10, 'negrita': heading}]}
    pages = []
    for number in range(1, 8):
        blocks = []
        if number == 1:
            title = source('Example article without initial section labels', 80, True)
            title['lineas'][0]['tamano'] = 18
            blocks.append(title)
        if number <= 4:
            blocks.append(source(f'Page {number} original scientific content with all its words preserved.'))
        if number == 4:
            blocks.extend([source('ACKNOWLEDGMENTS', 400, True), source('The authors thank the participants.', 430)])
        if number == 5:
            blocks.extend([source('References (31–37)', 100, True), source('31. An original reference.', 130)])
        if number == 6:
            blocks.extend([source('REFERENCES', 100, True), source('1. Another original reference.', 130)])
        if number == 7:
            blocks.append(source('2. Final reference.', 100))
        blocks.append(source(str(number), 770))
        pages.append({'pagina': number, 'alto': 800, 'ancho': 600, 'texto': f'Page {number}', 'bloques': blocks, 'tablas': []})
    return {'formato': '.pdf', 'version_extractor': 6, 'sha256': 'example-source',
            'datos': {'numero_paginas': 7, 'paginas': pages, 'marcadores': [], 'metadatos_pdf': {}}}


class CompleteIndexTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.database = Path(temporary.name) / 'database.db'
        self.output = io.StringIO()
        context = redirect_stdout(self.output)
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        with patch.object(initialize, 'DATABASE_PATH', self.database):
            initialize.initialize_database()
        self.payload = document_fixture()
        connection = open_database(self.database)
        try:
            with connection:
                connection.execute("INSERT INTO Proyectos(project_id,nombre,ruta) VALUES(1,'Example',?)", (str(self.database.parent),))
                connection.execute('INSERT INTO Papers(id,project_id,archivo,ruta,contenido) VALUES(1,1,?,?,?)',
                                   ('paper.pdf', str(self.database.parent / 'paper.pdf'), json.dumps(self.payload)))
        finally:
            connection.close()
        self.structure, _ = generate_for_paper(self.database, 1)
        self.document, self.saved, self.sections, self.blocks = structure_viewer._load_view(self.database, 1)

    def test_initial_pages_and_partial_fourth_page_precede_acknowledgments(self):
        entries = build_document_index(self.sections, self.blocks)
        self.assertEqual([entry['pagina_inicio'] for entry in entries[:4]], [1, 2, 3, 4])
        self.assertTrue(all(entry['tipo'] == 'sin_encabezado' for entry in entries[:4]))
        self.assertEqual(entries[4]['titulo'], 'ACKNOWLEDGMENTS')
        for number, entry in enumerate(entries[:4], 1):
            selected = indexed_blocks(entry, self.blocks)
            self.assertTrue(any(f'Page {number} original scientific content' in block['texto'] for block in selected))
            self.assertFalse(any('ACKNOWLEDGMENTS' in block['texto'] for block in selected))
        self.assertEqual(len(self.sections), 3)

    def test_index_covers_every_saved_block_and_unassigned_blocks_exactly_once(self):
        entries = build_document_index(self.sections, self.blocks)
        covered = {identifier for entry in entries for identifier in entry['bloque_ids']}
        self.assertEqual(covered, {block['bloque_id'] for block in self.blocks})
        additional = [identifier for entry in entries if entry['tipo'] != 'seccion' for identifier in entry['bloque_ids']]
        expected = [block['bloque_id'] for block in self.blocks if block['seccion_id'] is None]
        self.assertEqual(Counter(additional), Counter(expected))

    def test_numbered_menu_entries_open_the_four_pages_then_the_real_section(self):
        before = self.database.read_bytes()
        with patch('builtins.input', side_effect=['1', '1', '2', '3', '4', '5', '0']), patch.object(
            structure_viewer, '_print_paginated', return_value=True
        ) as pager:
            structure_viewer.show_structure_menu(self.database)
        displayed = [call.args[0] for call in pager.call_args_list]
        for number in range(1, 5):
            self.assertIn(f'Page {number} original scientific content', displayed[number])
        self.assertIn('The authors thank', displayed[5])
        self.assertEqual(self.database.read_bytes(), before)

    def test_visible_index_explains_unlabeled_content_without_inventing_headings(self):
        text = structure_viewer._tree_text(self.document, self.saved, self.sections, self.blocks, detailed=True)
        self.assertLess(text.index('Página 1'), text.index('ACKNOWLEDGMENTS'))
        self.assertIn('Página 4', text)
        self.assertIn('sin encabezado reconocido', text)
        self.assertNotIn('INTRODUCTION', text)
        self.assertEqual([section['titulo_original'] for section in self.sections], ['ACKNOWLEDGMENTS', 'References (31–37)', 'REFERENCES'])

    def test_all_unlabeled_pages_remain_selectable_when_no_section_was_recognized(self):
        blocks = [dict(block, seccion_id=None) for block in self.blocks]
        entries = build_document_index([], blocks)
        self.assertEqual([entry['pagina_inicio'] for entry in entries], list(range(1, 8)))
        self.assertTrue(all(entry['tipo'] == 'sin_encabezado' for entry in entries))
        self.assertEqual(sum(len(entry['bloque_ids']) for entry in entries), len(blocks))

    def test_page_elements_after_sections_are_grouped_without_hiding_initial_content(self):
        entries = build_document_index(self.sections, self.blocks)
        extras = [entry for entry in entries if entry['tipo'] == 'elementos_pagina']
        self.assertEqual(len(extras), 1)
        selected = indexed_blocks(extras[0], self.blocks)
        self.assertTrue(all(block['tipo'] in ('cabecera', 'pie_pagina', 'metadatos', 'titulo') for block in selected))
        self.assertTrue(all(block['pagina'] >= 4 for block in selected))

    def test_parent_section_keeps_its_descendant_blocks(self):
        sections = [{'seccion_id': 1, 'padre_id': None, 'titulo_original': 'Methods', 'pagina_inicio': 1, 'pagina_fin': 2},
                    {'seccion_id': 2, 'padre_id': 1, 'titulo_original': 'Study Sample', 'pagina_inicio': 2, 'pagina_fin': 2}]
        blocks = [{'bloque_id': 1, 'seccion_id': 1, 'orden': 0, 'pagina': 1, 'tipo': 'encabezado'},
                  {'bloque_id': 2, 'seccion_id': 2, 'orden': 1, 'pagina': 2, 'tipo': 'encabezado'},
                  {'bloque_id': 3, 'seccion_id': 2, 'orden': 2, 'pagina': 2, 'tipo': 'parrafo'}]
        entries = build_document_index(sections, list(reversed(blocks)))
        self.assertEqual([block['bloque_id'] for block in indexed_blocks(entries[0], list(reversed(blocks)))], [1, 2, 3])
        self.assertEqual(entries[1]['bloque_ids'], [2, 3])

    def test_body_without_section_between_named_sections_remains_in_order(self):
        sections = [{'seccion_id': 1, 'padre_id': None, 'titulo_original': 'Methods', 'pagina_inicio': 1, 'pagina_fin': 1},
                    {'seccion_id': 2, 'padre_id': None, 'titulo_original': 'Results', 'pagina_inicio': 3, 'pagina_fin': 3}]
        blocks = [{'bloque_id': 1, 'seccion_id': 1, 'orden': 0, 'pagina': 1, 'tipo': 'encabezado'},
                  {'bloque_id': 2, 'seccion_id': None, 'orden': 1, 'pagina': 2, 'tipo': 'parrafo'},
                  {'bloque_id': 3, 'seccion_id': 2, 'orden': 2, 'pagina': 3, 'tipo': 'encabezado'}]
        entries = build_document_index(sections, blocks)
        self.assertEqual([entry['tipo'] for entry in entries], ['seccion', 'sin_encabezado', 'seccion'])
        self.assertEqual(entries[1]['bloque_ids'], [2])

    def test_index_and_numbers_fit_narrow_terminals(self):
        for columns in (32, 44, 80, 120):
            with self.subTest(columns=columns), patch.object(console_formatting.shutil, 'get_terminal_size', return_value=os.terminal_size((columns, 30))):
                text = structure_viewer._tree_text(self.document, self.saved, self.sections, self.blocks, detailed=True)
                self.assertTrue(all(len(line) <= console_formatting.terminal_width() for line in text.splitlines()))

    def test_history_selection_uses_that_versions_unlabeled_blocks(self):
        updated = deepcopy(self.payload)
        updated['extraido_en'] = 'later'
        updated['datos']['paginas'][0]['bloques'][1]['texto'] = 'New scientific text.\n'
        updated['datos']['paginas'][0]['bloques'][1]['lineas'] = []
        connection = open_database(self.database)
        try:
            with connection:
                connection.execute('UPDATE Papers SET contenido=? WHERE id=1', (json.dumps(updated),))
        finally:
            connection.close()
        generate_for_paper(self.database, 1)
        with patch('builtins.input', side_effect=['1', 'v', '2', '1', '0']), patch.object(
            structure_viewer, '_print_paginated', return_value=True
        ) as pager:
            structure_viewer.show_structure_menu(self.database)
        result = pager.call_args_list[-1].args[0]
        self.assertIn('Page 1 original scientific content', result)
        self.assertNotIn('New scientific text', result)


if __name__ == '__main__':
    unittest.main()
