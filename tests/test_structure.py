"""Migración, trazabilidad y consulta de las estructuras documentales."""

from contextlib import redirect_stdout
from copy import deepcopy
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import initialize
from structure.paper_structure import build_structure, extraction_fingerprint
from storage.repository import open_database
from storage.structure_repository import ensure_structure_schema, get_structure, list_blocks, list_sections, list_structures, save_structure, set_profile
from services.structure_service import ensure_paper_structure, generate_for_paper
from ui import console_formatting, structure_viewer


def block(lines, x=50, y=100, size=10, bold=False, width=400):
    records, text = [], ""
    for index, item in enumerate(lines):
        content, line_size, line_bold = item if isinstance(item, tuple) else (item, size, bold)
        start = len(text)
        text += content + "\n"
        records.append({"texto": content, "inicio_caracter": start, "fin_caracter": len(text),
                        "bbox": [x, y + index * 14, x + width, y + index * 14 + 12],
                        "tamano": line_size, "negrita": line_bold, "fuentes": ["test"]})
    return {"bbox": [x, y, x + width, y + max(1, len(lines)) * 14], "texto": text, "lineas": records}


def source_payload(revision="first"):
    paragraph = "This paragraph contains the original evidence and all its words for later verification."
    return {
        "formato": ".pdf", "version_extractor": 3, "sha256": hashlib.sha256(revision.encode()).hexdigest(),
        "extraido_en": "first-time", "datos": {"metadatos_pdf": {}, "marcadores": [], "paginas": [
            {"pagina": 1, "alto": 800, "ancho": 600, "texto": "source page one", "tablas": [], "bloques": [
                block(["Document title"], y=80, size=18),
                block(["Abstr act"], y=120, size=12),
                block([("Background", 10, True), paragraph], y=160),
                block([("Methods", 10, True), paragraph], y=220),
                block([("Conclusions", 10, True), paragraph], y=280),
            ]},
            {"pagina": 2, "alto": 800, "ancho": 600, "texto": "source page two", "tablas": [], "bloques": [
                block(["Unlabelled introduction " + revision], y=80),
                block(["METHODS"], y=130, size=12, bold=True),
                block([("Study Sample", 9, True), paragraph], y=165),
                block(["Results"], y=230, size=12, bold=True),
                block([paragraph], y=260),
                block(["Discussion"], y=300, size=12, bold=True),
                block([paragraph], y=330),
                block(["References"], y=400, size=12, bold=True),
                block(["1. Bibliographic reference, 2026."], y=430),
            ]},
        ]}, "incidencias": [], "estado_extraccion": "correcto",
    }


class StructureTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = self.root / "database.db"
        self.output = io.StringIO()
        context = redirect_stdout(self.output)
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        with patch.object(initialize, "DATABASE_PATH", self.database):
            initialize.initialize_database()

    def add_paper(self, payload=None):
        payload = payload or source_payload()
        connection = open_database(self.database)
        try:
            with connection:
                project_id = connection.execute("INSERT INTO Proyectos (nombre, ruta) VALUES ('Project', ?)", (str(self.root),)).lastrowid
                paper_id = connection.execute(
                    "INSERT INTO Papers (project_id, archivo, ruta, contenido) VALUES (?, 'paper.pdf', ?, ?)",
                    (project_id, str(self.root / f'paper_{project_id}.pdf'), json.dumps(payload)),
                ).lastrowid
            return paper_id
        finally:
            connection.close()

    def update_source(self, paper_id, payload):
        connection = open_database(self.database)
        try:
            with connection:
                connection.execute("UPDATE Papers SET contenido = ? WHERE id = ?", (json.dumps(payload), paper_id))
        finally:
            connection.close()

    def test_additive_migration_is_idempotent_and_preserves_existing_records(self):
        self.add_paper()
        connection = open_database(self.database)
        try:
            before = {table: [tuple(row) for row in connection.execute(f'SELECT * FROM {table}')] for table in ('Proyectos', 'Papers', 'Data', 'Supplements')}
            for table in ('Bloques', 'Secciones', 'EstructurasPaper'):
                connection.execute(f'DROP TABLE {table}')
            ensure_structure_schema(connection)
            ensure_structure_schema(connection)
            after = {table: [tuple(row) for row in connection.execute(f'SELECT * FROM {table}')] for table in before}
            self.assertEqual(before, after)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM sqlite_master WHERE type = 'table'").fetchone()[0], 22)
            self.assertEqual(connection.execute('PRAGMA foreign_key_check').fetchall(), [])
        finally:
            connection.close()

    def test_detected_hierarchy_preserves_native_titles_and_separates_abstract(self):
        structure = build_structure(source_payload())
        sections = structure['secciones']
        abstract = next(item for item in sections if item['categoria'] == 'resumen')
        self.assertEqual(abstract['titulo_original'], 'Abstr act')
        self.assertEqual(structure['titulo_documento'], 'Document title')
        children = [item for item in sections if item['padre'] == abstract['clave']]
        self.assertEqual([item['categoria'] for item in children], ['introduccion', 'metodos', 'conclusiones'])
        main_methods = next(item for item in sections if item['titulo_original'] == 'METHODS')
        self.assertIsNone(main_methods['padre'])
        sample = next(item for item in sections if item['titulo_original'] == 'Study Sample')
        self.assertEqual(sample['padre'], main_methods['clave'])
        unlabelled = next(item for item in structure['bloques'] if 'Unlabelled introduction' in item['texto'])
        self.assertIsNone(unlabelled['seccion'])

    def test_offsets_reproduce_source_and_cover_each_nonwhitespace_character_once(self):
        payload = source_payload()
        before = deepcopy(payload)
        structure = build_structure(payload)
        coverage = {}
        for item in structure['bloques']:
            if item['inicio_caracter'] is None:
                continue
            match = re.fullmatch(r'datos.paginas\[(\d+)\].bloques\[(\d+)\]', item['origen'])
            page_index, block_index = map(int, match.groups())
            text = payload['datos']['paginas'][page_index]['bloques'][block_index]['texto']
            self.assertEqual(text[item['inicio_caracter']:item['fin_caracter']], item['texto'])
            counts = coverage.setdefault((page_index, block_index), [0] * len(text))
            for offset in range(item['inicio_caracter'], item['fin_caracter']):
                counts[offset] += 1
        for (page_index, block_index), counts in coverage.items():
            text = payload['datos']['paginas'][page_index]['bloques'][block_index]['texto']
            self.assertTrue(all(count == 1 for character, count in zip(text, counts) if not character.isspace()))
        expected_sources = {
            (page_index, block_index)
            for page_index, page in enumerate(payload['datos']['paginas'])
            for block_index, source in enumerate(page['bloques']) if source['texto'].strip()
        }
        self.assertEqual(set(coverage), expected_sources)
        self.assertEqual(payload, before)

    def test_table_block_preserves_structured_cells_and_source_reference(self):
        payload = source_payload()
        page = payload['datos']['paginas'][1]
        page['bloques'].insert(3, block(['001 12.50'], y=200))
        original_table = {'tabla': 1, 'bbox': [45, 195, 455, 220], 'filas': [['id', 'value'], ['001', '12.50']]}
        page['tablas'] = [original_table]
        structure = build_structure(payload)
        table = next(item for item in structure['bloques'] if item['tipo'] == 'tabla')
        self.assertEqual(table['datos'], original_table)
        self.assertEqual(table['origen'], 'datos.paginas[1].tablas[0]')
        self.assertIsNone(table['inicio_caracter'])
        self.assertIsNone(table['fin_caracter'])
        self.assertIsNotNone(table['seccion'])
        overlap = next(item for item in structure['bloques'] if item['tipo'] == 'texto_tabla')
        self.assertEqual(table['orden'], overlap['orden'] + 1)

    def test_no_headings_keeps_unassigned_blocks_without_inventing_sections(self):
        payload = source_payload()
        payload['datos']['paginas'] = [{'pagina': 1, 'texto': 'A plain paragraph without a heading.', 'bloques': [], 'tablas': []}]
        structure = build_structure(payload)
        self.assertEqual(structure['secciones'], [])
        self.assertEqual(len(structure['bloques']), 1)
        self.assertIsNone(structure['bloques'][0]['seccion'])
        self.assertEqual(structure['bloques'][0]['origen'], 'datos.paginas[0].texto')
        self.assertTrue(structure['metadatos']['advertencias'])

    def test_multiline_heading_is_one_section_and_single_panel_letters_are_not_sections(self):
        payload = source_payload()
        page = payload['datos']['paginas'][1]
        page['bloques'].insert(3, block([('Selection of variables,', 9, True), ('and preprocessing', 9, True)], y=200))
        page['bloques'].append(block(['A'], y=500, size=16, bold=True))
        sections = build_structure(payload)['secciones']
        self.assertTrue(any(item['titulo_original'] == 'Selection of variables,\nand preprocessing' for item in sections))
        self.assertFalse(any(item['titulo_original'] == 'A' for item in sections))

    def test_bookmark_supplies_hierarchy_for_nonstandard_heading(self):
        payload = source_payload()
        payload['datos']['marcadores'] = [{'nivel': 2, 'titulo': 'Custom protocol', 'pagina': 2}]
        payload['datos']['paginas'][1]['bloques'].insert(2, block(['Custom protocol'], y=150))
        section = next(item for item in build_structure(payload)['secciones'] if item['titulo_original'] == 'Custom protocol')
        self.assertEqual(section['fuente'], 'marcador_pdf')
        self.assertEqual(section['nivel'], 2)

    def test_timestamps_do_not_change_extraction_identity(self):
        payload = source_payload()
        modified = deepcopy(payload)
        modified['extraido_en'] = 'a later time'
        self.assertEqual(extraction_fingerprint(payload), extraction_fingerprint(modified))

    def test_repeated_generation_preserves_ids_profile_review_and_source_json(self):
        paper_id = self.add_paper()
        first, created = generate_for_paper(self.database, paper_id)
        self.assertTrue(created)
        connection = open_database(self.database)
        try:
            ids = [item['bloque_id'] for item in list_blocks(connection, first['estructura_id'])]
            source_before = connection.execute('SELECT contenido FROM Papers WHERE id = ?', (paper_id,)).fetchone()[0]
            set_profile(connection, first['estructura_id'], 'observacional')
            with connection:
                connection.execute("UPDATE EstructurasPaper SET estado_revision = 'revisado' WHERE estructura_id = ?", (first['estructura_id'],))
        finally:
            connection.close()
        second, created = generate_for_paper(self.database, paper_id)
        self.assertFalse(created)
        self.assertEqual(first['estructura_id'], second['estructura_id'])
        self.assertEqual(second['perfil'], 'observacional')
        self.assertEqual(second['estado_revision'], 'revisado')
        connection = open_database(self.database, readonly=True)
        try:
            self.assertEqual(ids, [item['bloque_id'] for item in list_blocks(connection, second['estructura_id'])])
            self.assertEqual(source_before, connection.execute('SELECT contenido FROM Papers WHERE id = ?', (paper_id,)).fetchone()[0])
        finally:
            connection.close()

    def test_new_source_creates_version_without_removing_previous_blocks(self):
        paper_id = self.add_paper()
        first, _ = generate_for_paper(self.database, paper_id)
        self.update_source(paper_id, source_payload('second'))
        second, created = generate_for_paper(self.database, paper_id)
        self.assertTrue(created)
        self.assertEqual(second['version'], 2)
        connection = open_database(self.database, readonly=True)
        try:
            old = get_structure(connection, paper_id, first['estructura_id'])
            self.assertEqual(old['activa'], 0)
            self.assertEqual(second['activa'], 1)
            self.assertTrue(list_blocks(connection, old['estructura_id']))
            self.assertEqual(json.loads(old['fuente_json'])['sha256'], source_payload()['sha256'])
            self.assertEqual(len(list_structures(connection, paper_id)), 2)
        finally:
            connection.close()

    def test_section_and_block_foreign_keys_cannot_cross_structures(self):
        first_paper = self.add_paper()
        second_paper = self.add_paper(source_payload('other'))
        first, _ = generate_for_paper(self.database, first_paper)
        second, _ = generate_for_paper(self.database, second_paper)
        connection = open_database(self.database)
        try:
            foreign_section = list_sections(connection, second['estructura_id'])[0]['seccion_id']
            local_section = list_sections(connection, first['estructura_id'])[0]['seccion_id']
            local_block = list_blocks(connection, first['estructura_id'])[0]['bloque_id']
            with self.assertRaises(sqlite3.IntegrityError), connection:
                connection.execute('UPDATE Secciones SET padre_id = ? WHERE seccion_id = ?', (foreign_section, local_section))
            with self.assertRaises(sqlite3.IntegrityError), connection:
                connection.execute('UPDATE Bloques SET seccion_id = ? WHERE bloque_id = ?', (foreign_section, local_block))
            self.assertEqual(connection.execute('PRAGMA foreign_key_check').fetchall(), [])
        finally:
            connection.close()

    def test_failed_save_rolls_back_new_version_and_keeps_old_active(self):
        paper_id = self.add_paper()
        first, _ = generate_for_paper(self.database, paper_id)
        changed = source_payload('changed')
        invalid = build_structure(changed)
        invalid['bloques'][0]['seccion'] = 'nonexistent-section'
        connection = open_database(self.database)
        try:
            before = connection.execute('SELECT COUNT(*) FROM Bloques').fetchone()[0]
            with self.assertRaises(ValueError):
                save_structure(connection, paper_id, changed, invalid)
            self.assertEqual(get_structure(connection, paper_id)['estructura_id'], first['estructura_id'])
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM EstructurasPaper').fetchone()[0], 1)
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM Bloques').fetchone()[0], before)
        finally:
            connection.close()

    def test_section_query_includes_descendants(self):
        paper_id = self.add_paper()
        structure, _ = generate_for_paper(self.database, paper_id)
        connection = open_database(self.database, readonly=True)
        try:
            abstract = next(item for item in list_sections(connection, structure['estructura_id']) if item['categoria'] == 'resumen')
            selected = list_blocks(connection, structure['estructura_id'], abstract['seccion_id'])
            self.assertTrue(any('Background' in item['texto'] for item in selected))
            self.assertTrue(any('Conclusions' in item['texto'] for item in selected))
            self.assertFalse(any('Unlabelled' in item['texto'] for item in selected))
            self.assertTrue(list_blocks(connection, structure['estructura_id'], unassigned=True))
        finally:
            connection.close()

    def test_menu_explores_sections_and_unassigned_blocks(self):
        self.add_paper()
        with patch('builtins.input', side_effect=['1', '2', 'b', '0']), patch.object(structure_viewer, '_print_paginated', return_value=True) as pager:
            structure_viewer.show_structure_menu(self.database)
        displays = [call.args[0] for call in pager.call_args_list]
        self.assertIn('ESTRUCTURA INTERNA', displays[0])
        self.assertIn('ÍNDICE DEL DOCUMENTO', displays[0])
        self.assertIn('Resumen', displays[0])
        self.assertIn('Vista de lectura', displays[1])
        self.assertIn('original evidence', displays[1])
        self.assertNotIn('B000', displays[1])
        self.assertIn('Unlabelled introduction', displays[2])

    def test_clean_view_keeps_traceability_behind_details_toggle(self):
        paper_id = self.add_paper()
        generate_for_paper(self.database, paper_id)
        original_database = self.database.read_bytes()
        with patch('builtins.input', side_effect=['1', 'd', '1', '0']), patch.object(
            structure_viewer, '_print_paginated', return_value=True
        ) as pager:
            structure_viewer.show_structure_menu(self.database)
        displays = [call.args[0] for call in pager.call_args_list]
        self.assertNotIn('Fuente SHA-256:', displays[0])
        self.assertNotIn('Secciones.seccion_id=', displays[0])
        self.assertIn('Secciones.seccion_id=', displays[1])
        self.assertIn('SHA-256:', displays[1])
        self.assertIn('Bloques.bloque_id=', displays[2])
        self.assertIn('Coordenadas PDF:', displays[2])
        self.assertEqual(self.database.read_bytes(), original_database)

    def test_search_finds_text_across_sections_without_changing_database(self):
        paper_id = self.add_paper()
        generate_for_paper(self.database, paper_id)
        original_database = self.database.read_bytes()
        with patch('builtins.input', side_effect=['1', 'f', 'ORIGINAL EVIDENCE', '0']), patch.object(
            structure_viewer, '_print_paginated', return_value=True
        ) as pager:
            structure_viewer.show_structure_menu(self.database)
        results = pager.call_args_list[-1].args[0]
        self.assertIn('BÚSQUEDA', results)
        self.assertIn('original evidence', results)
        self.assertNotIn('Unlabelled introduction', results)
        self.assertEqual(self.database.read_bytes(), original_database)

    def test_type_filter_keeps_all_matching_blocks(self):
        blocks = [{'tipo': 'parrafo', 'texto': 'first'}, {'tipo': 'tabla', 'texto': 'table'}, {'tipo': 'parrafo', 'texto': 'second'}]
        # Párrafo precede a Tabla en la lista ordenada por etiquetas visibles.
        with patch('builtins.input', return_value='1'):
            selected, label = structure_viewer._filter_by_type(blocks)
        self.assertEqual([block['texto'] for block in selected], ['first', 'second'])
        self.assertEqual(label, 'Párrafo')

    def test_search_matches_phrases_split_across_pdf_lines(self):
        payload = source_payload()
        payload['datos']['paginas'][1]['bloques'].append(block(['A phrase split', 'across lines in the PDF.'], y=500))
        self.add_paper(payload)
        with patch('builtins.input', side_effect=['1', 'f', 'SPLIT  across lines', '0']), patch.object(
            structure_viewer, '_print_paginated', return_value=True
        ) as pager:
            structure_viewer.show_structure_menu(self.database)
        self.assertIn('A phrase split across lines in the PDF.', pager.call_args_list[-1].args[0])

    def test_section_totals_include_children_without_counting_unassigned_blocks(self):
        sections = [{'seccion_id': 10, 'padre_id': None}, {'seccion_id': 11, 'padre_id': 10}, {'seccion_id': 12, 'padre_id': None}]
        totals = structure_viewer._section_counts(sections, [
            {'seccion_id': 10}, {'seccion_id': 11}, {'seccion_id': 11}, {'seccion_id': 12}, {'seccion_id': None},
        ])
        self.assertEqual(dict(totals), {10: 3, 11: 2, 12: 1})

    def test_cards_and_outline_fit_narrow_and_wide_consoles(self):
        paper_id = self.add_paper()
        structure, _ = generate_for_paper(self.database, paper_id)
        document, stored, sections, blocks = structure_viewer._load_view(self.database, paper_id, structure['estructura_id'])
        for columns in (32, 44, 80, 120):
            with self.subTest(columns=columns), patch.object(
                console_formatting.shutil, 'get_terminal_size', return_value=os.terminal_size((columns, 30))
            ):
                width = console_formatting.terminal_width()
                for detailed in (False, True):
                    tree = structure_viewer._tree_text(document, stored, sections, blocks, detailed)
                    cards = structure_viewer._blocks_text(blocks, detailed=detailed)
                    self.assertTrue(all(len(line) <= width for line in tree.splitlines()), tree)
                    self.assertTrue(all(len(line) <= width for line in cards.splitlines()), cards)

    def test_empty_search_results_are_presented_without_erasing_structure(self):
        self.add_paper()
        with patch('builtins.input', side_effect=['1', 'f', 'text-that-does-not-exist', '0']), patch.object(
            structure_viewer, '_print_paginated', return_value=True
        ) as pager:
            structure_viewer.show_structure_menu(self.database)
        self.assertIn('No hay bloques', pager.call_args_list[-1].args[0])

    def test_profile_can_be_selected_manually_from_menu(self):
        paper_id = self.add_paper()
        with patch('builtins.input', side_effect=['1', 'p', '3', '0']), patch.object(structure_viewer, '_print_paginated', return_value=True):
            structure_viewer.show_structure_menu(self.database)
        connection = open_database(self.database, readonly=True)
        try:
            self.assertEqual(get_structure(connection, paper_id)['perfil'], 'observacional')
            self.assertEqual(get_structure(connection, paper_id)['perfil_origen'], 'manual')
        finally:
            connection.close()

    def test_main_menu_opens_structure_option(self):
        self.add_paper()
        with patch.object(initialize, 'DATABASE_PATH', self.database), patch.object(initialize, 'load_dataset_root', return_value=None), patch(
            'builtins.input', side_effect=['6', '1', '0', '0']
        ), patch.object(structure_viewer, '_print_paginated', return_value=True):
            initialize.main()
        self.assertIn('6. Explorar estructura interna', self.output.getvalue())


if __name__ == '__main__':
    unittest.main()
