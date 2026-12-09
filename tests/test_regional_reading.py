"""Las regiones guían realmente el texto y los bloques de la estructura."""

from collections import Counter
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from services.page_layout_service import get_page_layout
from structure.page_reading import apply_region_reading, reading_chunks
from structure.paper_structure import build_structure
from ui.console_formatting import pdf_reading_text
from ui.structure_reading import reading_selection


def source(records):
    lines, text = [], ''
    for value, box, size, bold in records:
        start = len(text)
        text += value + '\n'
        lines.append({'texto': value, 'bbox': box, 'tamano': size, 'negrita': bold,
                      'inicio_caracter': start, 'fin_caracter': len(text), 'fuentes': ['Example']})
    return {'texto': text, 'bbox': [min(l['bbox'][0] for l in lines), min(l['bbox'][1] for l in lines),
                                   max(l['bbox'][2] for l in lines), max(l['bbox'][3] for l in lines)], 'lineas': lines}


def reading_fixture():
    blocks = [
        source([('CANCER', [40, 50, 100, 60], 8, True),
                ('A regional reading example', [40, 75, 360, 95], 20, True),
                ('First Author, Second Author, Third Author', [40, 115, 360, 125], 8, True)]),
        source([('Summary observations complete.', [40, 155, 360, 166], 10, False),
                ('T', [40, 240, 55, 280], 40, False)]),
        source([('apy continues in the right column.', [330, 242, 550, 253], 10, False),
                ('The right column ends here.', [330, 258, 550, 269], 10, False)]),
        source([('he majority of samples were studied.', [60, 242, 270, 253], 10, False),
                ('The left column ends in ther-', [40, 258, 270, 269], 10, False)]),
        source([('METHODS', [40, 560, 160, 574], 12, True),
                ('We measured 001 original values.', [40, 590, 360, 602], 10, False)]),
        source([('1 of 1', [530, 765, 570, 775], 7, False)]),
    ]
    selections = [[(0, 0)], [(0, 1), (0, 2)], [(1, 0)], [(1, 1), (3, 0), (3, 1)], [(2, 0), (2, 1)], [(4, 0), (4, 1)], [(5, 0)]]
    regions = []
    for number, keys in enumerate(selections, 1):
        fragments = [{**blocks[bi]['lineas'][li], 'bloque': bi, 'linea': li} for bi, li in keys]
        regions.append({'region_id': f'R{number:03d}', 'orden': number, 'tipo': 'texto',
                        'bbox': [0, 0, 600, 800], 'fragmentos': fragments,
                        'texto': '\n'.join(f['texto'] for f in fragments), 'tablas': [], 'objetos': []})
    page = {'pagina': 1, 'ancho': 600, 'alto': 800, 'texto': '\n'.join(b['texto'] for b in blocks),
            'bloques': blocks, 'tablas': [], 'maquetacion': {'version': '1.0', 'bbox': [0, 0, 600, 800],
                'separadores': [], 'regiones': regions, 'fragmentos_sin_posicion': []}}
    return {'formato': '.pdf', 'version_extractor': 6, 'sha256': 'example-hash',
            'datos': {'metadatos_pdf': {}, 'marcadores': [], 'paginas': [page]}}


def ocr_abstract_fixture():
    """Rótulo lateral, cajas OCR solapadas y continuación en otro bloque fuente."""
    payload = reading_fixture()
    page = payload['datos']['paginas'][0]
    page['bloques'] = [
        source([('Apolipoprotein E and increased', [53, 79, 545, 104], 16.09, False),
                ('frequency of type 4 allele in Alzheimer disease', [53, 95, 536, 120], 15.26, False)]),
        source([('ABSTRACT', [53.1, 200.8, 101.9, 215.4], 10.9, False),
                ('Apolipoprotein E is immunochemically local-', [120.4, 200.4, 292.9, 215.4], 9.43, False),
                ('ized to the plaques; the original text is preserved.', [53.2, 210.4, 292.6, 225.7], 8.8, False),
                ('Analysis demonstrated that there was a highiy', [53.2, 220.6, 292.6, 236.3], 8.8, False),
                ('significant assocition of apolipoprotein E type 4 alele (APOE-', [53.2, 230.6, 292.6, 247.3], 8.8, False)]),
        source([('e4) and late-onset familial Alzheimer disease.', [54.2, 241.2, 293.5, 257.1], 8.43, False),
                ('The role of the original isoform is suggested.', [53.8, 252.4, 293.8, 267.3], 8.37, False)]),
        source([('MATERIALS AND METHODS', [53, 300, 250, 317], 11.5, False)]),
        source([('Protein samples were prepared as follows and', [53, 330, 293, 347], 8.8, False),
                ('were transferred to Immobilon P by standard Western', [53, 341, 293, 357], 10.43, False),
                ('assays to preserve all the original measurements.', [53, 352, 293, 367], 8.8, False)]),
        source([('RESULTS', [53, 400, 200, 417], 11.5, False)]),
        source([('Study Design', [53, 450, 240, 466], 12, False)]),
        source([('Sample Selection', [53, 500, 240, 512], 9, True),
                ('All original sample values are still present.', [53, 520, 293, 535], 8.8, False)]),
    ]
    region = page['maquetacion']['regiones'][0]
    region['fragmentos'] = [{**line, 'bloque': bi, 'linea': li} for bi, block in enumerate(page['bloques'])
                            for li, line in enumerate(block['lineas'])]
    region['texto'] = '\n'.join(fragment['texto'] for fragment in region['fragmentos'])
    page['maquetacion']['regiones'] = [region]
    page['texto'] = '\n'.join(block['texto'] for block in page['bloques'])
    return payload


class RegionalReadingTests(unittest.TestCase):
    def test_cached_region_uses_corrected_order_without_rereading_or_mutating_source(self):
        payload = ocr_abstract_fixture()
        page = payload['datos']['paginas'][0]
        page['lectura'] = {'version': '1.0', 'fragmentos': []}
        page['maquetacion']['regiones'][0]['texto'] = 'Wrong old order\nABSTRACT'
        before = deepcopy(payload)
        with patch('services.page_layout_service.analyze_page_layout', side_effect=AssertionError('Sin analizar el PDF')), patch(
                'services.page_layout_service.file_hash', side_effect=AssertionError('Sin abrir el PDF')):
            layout = get_page_layout({'ruta': 'missing.pdf'}, payload, page)
        text = layout['regiones'][0]['texto']
        self.assertLess(text.index('ABSTRACT'), text.index('Apolipoprotein E is'))
        self.assertLess(text.index('(APOE-'), text.index('e4)'))
        self.assertEqual(payload, before)

    def test_inline_abstract_label_precedes_its_body_despite_ocr_vertical_jitter(self):
        payload = ocr_abstract_fixture()
        page = payload['datos']['paginas'][0]
        original = deepcopy(page['bloques'])
        raw = page['texto']
        apply_region_reading(page)
        for text in (page['texto'], pdf_reading_text(page, 100)):
            self.assertLess(text.index('ABSTRACT'), text.index('Apolipoprotein E is'))
            self.assertLess(text.index('(APOE-'), text.index('e4)'))
            self.assertLess(text.index('e4)'), text.index('MATERIALS AND METHODS'))
        self.assertEqual(page['bloques'], original)
        self.assertEqual(page['texto_original'], raw)

    def test_split_ocr_abstract_has_one_section_and_main_methods_starts_a_root(self):
        # También corrige un JSON antiguo sin volver a abrir o interpretar el PDF.
        structure = build_structure(ocr_abstract_fixture())
        sections = structure['secciones']
        abstract = next(section for section in sections if section['categoria'] == 'resumen')
        self.assertEqual(len([section for section in sections if section['categoria'] == 'resumen']), 1)
        for fragment in ('Apolipoprotein E is', '(APOE-', 'e4)', 'is suggested.'):
            found = next(block for block in structure['bloques'] if fragment in block['texto'])
            self.assertEqual(found['seccion'], abstract['clave'])
            self.assertEqual(found['tipo'], 'parrafo')
        methods = next(section for section in sections if section['categoria'] == 'metodos')
        self.assertIsNone(methods['padre'])
        self.assertEqual(methods['nivel'], 1)

    def test_ocr_font_fluctuations_and_second_title_line_are_not_sections(self):
        payload = ocr_abstract_fixture()
        structure = build_structure(payload)
        titles = [section['titulo_original'] for section in structure['secciones']]
        self.assertEqual(titles, ['ABSTRACT', 'MATERIALS AND METHODS', 'RESULTS', 'Study Design', 'Sample Selection'])
        self.assertEqual(structure['titulo_documento'],
                         'Apolipoprotein E and increased frequency of type 4 allele in Alzheimer disease')
        first = [block for block in structure['bloques'] if block['origen'].endswith('.bloques[0]')]
        self.assertTrue(all(block['tipo'] == 'titulo' for block in first))
        coverage = {}
        for block in structure['bloques']:
            index = int(block['origen'].split('.bloques[')[1][:-1])
            original = payload['datos']['paginas'][0]['bloques'][index]['texto']
            start, end = block['inicio_caracter'], block['fin_caracter']
            self.assertEqual(original[start:end], block['texto'])
            coverage.setdefault(index, Counter()).update(range(start, end))
        for index, original in enumerate(payload['datos']['paginas'][0]['bloques']):
            self.assertTrue(all(coverage[index][position] == 1 for position, char in enumerate(original['texto']) if not char.isspace()))

    def test_regions_reorder_columns_and_split_a_block_shared_by_summary_and_drop_cap(self):
        payload = reading_fixture()
        page = payload['datos']['paginas'][0]
        before = deepcopy(page['bloques'])
        raw = page['texto']
        apply_region_reading(page)
        text = page['texto']
        expected = ['A regional reading example', 'First Author', 'Summary observations', 'The majority',
                    'The left column ends', 'apy continues', 'METHODS']
        positions = [text.index(value) for value in expected]
        self.assertEqual(positions, sorted(positions))
        self.assertEqual(page['texto_original'], raw)
        self.assertEqual(page['bloques'], before)
        fragments = page['lectura']['fragmentos']
        shared = [chunk for chunk in fragments if chunk['bloque'] == 1]
        self.assertEqual([chunk['region_id'] for chunk in shared], ['R003', 'R004'])
        self.assertEqual(page['maquetacion']['regiones'][3]['texto'].splitlines()[0], 'The majority of samples were studied.')

    def test_authors_footer_and_editorial_label_do_not_become_scientific_sections(self):
        payload = reading_fixture()
        page = payload['datos']['paginas'][0]
        apply_region_reading(page)
        structure = build_structure(payload)
        self.assertEqual(structure['titulo_documento'], 'A regional reading example')
        self.assertEqual([section['titulo_original'] for section in structure['secciones']], ['METHODS'])
        author = next(block for block in structure['bloques'] if 'First Author' in block['texto'])
        self.assertEqual(author['tipo'], 'metadatos')
        self.assertEqual(author['metadatos']['rol_region'], 'autores')
        footer = next(block for block in structure['bloques'] if '1 of 1' in block['texto'])
        self.assertEqual(footer['tipo'], 'pie_pagina')
        self.assertEqual(structure['metadatos']['paginas_con_lectura_regional'], [1])

    def test_structural_fragments_cover_original_text_once_with_region_provenance(self):
        payload = reading_fixture()
        page = payload['datos']['paginas'][0]
        apply_region_reading(page)
        structure = build_structure(payload)
        coverage = {}
        for block in structure['bloques']:
            index = int(block['origen'].split('.bloques[')[1][:-1])
            original = page['bloques'][index]['texto']
            start, end = block['inicio_caracter'], block['fin_caracter']
            self.assertEqual(original[start:end], block['texto'])
            coverage.setdefault(index, Counter()).update(range(start, end))
            self.assertIn('region_id', block['metadatos'])
        for index, original in enumerate(page['bloques']):
            self.assertTrue(all(coverage[index][position] == 1 for position, char in enumerate(original['texto']) if not char.isspace()))

    def test_pdf_console_and_section_reader_use_the_same_order_and_join_capital(self):
        payload = reading_fixture()
        page = payload['datos']['paginas'][0]
        apply_region_reading(page)
        console = pdf_reading_text(page, 100)
        self.assertIn('The majority', console)
        self.assertLess(console.index('The majority'), console.index('apy continues'))
        structure = build_structure(payload)
        blocks = [{**block, 'bloque_id': index, 'seccion_id': block['seccion'],
                   'datos': json.dumps(block.get('datos', {})), 'metadatos': json.dumps(block['metadatos'])}
                  for index, block in enumerate(structure['bloques'])]
        reading = reading_selection(blocks, 'Paper', 100)
        self.assertIn('The majority', reading)
        self.assertLess(reading.index('The majority'), reading.index('apy continues'))

    def test_incomplete_duplicate_or_inaccurate_map_falls_back_without_losing_source(self):
        for mutation in ('missing', 'duplicate', 'offset'):
            with self.subTest(mutation=mutation):
                payload = reading_fixture()
                page = payload['datos']['paginas'][0]
                fragments = page['maquetacion']['regiones'][0]['fragmentos']
                if mutation == 'missing':
                    fragments.clear()
                elif mutation == 'duplicate':
                    fragments.append(deepcopy(fragments[0]))
                else:
                    fragments[0]['inicio_caracter'] += 1
                before = deepcopy(page)
                self.assertIsNone(apply_region_reading(page))
                self.assertEqual(page, before)
                structure = build_structure(payload)
                self.assertEqual(structure['metadatos']['paginas_con_lectura_regional'], [])

    def test_regular_single_letter_is_not_joined_as_a_drop_cap(self):
        payload = reading_fixture()
        page = payload['datos']['paginas'][0]
        page['bloques'][1]['lineas'][1]['tamano'] = 10
        apply_region_reading(page)
        self.assertNotIn('The majority', page['texto'])
        self.assertIn('T\n\nhe majority', page['texto'])

    def test_multiline_heading_survives_interleaved_lines_in_a_coarse_region(self):
        payload = reading_fixture()
        page = payload['datos']['paginas'][0]
        block = page['bloques'][4]
        start = len(block['texto'])
        block['texto'] += 'Selection of risk factors\nand score construction\n'
        for value, top in (('Selection of risk factors', 640), ('and score construction', 654)):
            end = start + len(value) + 1
            line = {'texto': value, 'bbox': [40, top, 250, top + 10], 'tamano': 11, 'negrita': True,
                    'inicio_caracter': start, 'fin_caracter': end, 'fuentes': ['Example']}
            block['lineas'].append(line)
            page['maquetacion']['regiones'][5]['fragmentos'].append({**line, 'bloque': 4, 'linea': len(block['lineas']) - 1})
            start = end
        apply_region_reading(page)
        titles = [section['titulo_original'] for section in build_structure(payload)['secciones']]
        self.assertIn('Selection of risk factors\nand score construction', titles)

    def test_one_source_block_with_interleaved_columns_is_split_and_reordered(self):
        page = reading_fixture()['datos']['paginas'][0]
        lines, text = [], ''
        for value, box in [('Left first', [40, 100, 220, 112]), ('Right first', [330, 100, 550, 112]),
                           ('Left second', [40, 120, 220, 132]), ('Right second', [330, 120, 550, 132])]:
            start = len(text)
            text += value + '\n'
            lines.append({'texto': value, 'bbox': box, 'tamano': 10, 'negrita': False,
                          'inicio_caracter': start, 'fin_caracter': len(text)})
        page['bloques'] = [{'texto': text, 'bbox': [40, 100, 550, 132], 'lineas': lines}]
        region = page['maquetacion']['regiones'][0]
        region['fragmentos'] = [{**line, 'bloque': 0, 'linea': index} for index, line in enumerate(lines)]
        page['maquetacion']['regiones'] = [region]
        apply_region_reading(page)
        expected = ['Left first', 'Left second', 'Right first', 'Right second']
        positions = [page['texto'].index(value) for value in expected]
        self.assertEqual(positions, sorted(positions))
        self.assertEqual(page['bloques'][0]['texto'], text)


if __name__ == '__main__':
    unittest.main()
