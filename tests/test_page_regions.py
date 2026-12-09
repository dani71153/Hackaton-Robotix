"""Separadores, regiones geométricas y conservación de la extracción original."""

from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pymupdf

from extractors.dispatcher import extract_file, file_hash
from extractors.pdf_layout import extract_layout
from extractors.pdf_page_layout import analyze_page_layout
from services.page_layout_service import export_page_layout, get_page_layout
from structure.page_regions import overlap, partition_page
from ui import database_viewer, page_layout_viewer


def mask_image(document):
    """Máscara PDF con un trazo central; el resto del recurso es transparente."""
    xref = document.get_new_xref()
    document.update_object(xref, '<< /Type /XObject /Subtype /Image /Width 40 /Height 400 /BitsPerComponent 1 /ImageMask true /Decode [0 1] >>')
    row = bytearray([255] * 5)
    for x in (19, 20):
        row[x // 8] &= ~(1 << (7 - x % 8))
    document.update_stream(xref, bytes(row) * 400)
    return xref


def source_page(page, tables=()):
    return {'pagina': page.number + 1, 'texto': page.get_text('text', sort=True),
            'bloques': extract_layout(page, pymupdf.TEXTFLAGS_TEXT), 'tablas': list(tables)}


def analyze(page, data=None):
    return analyze_page_layout(page, data or source_page(page), page.get_image_info(hashes=True, xrefs=True))


class PageRegionTests(unittest.TestCase):
    def test_six_panels_are_identified_without_losing_or_duplicating_lines(self):
        with pymupdf.open() as document:
            page = document.new_page(width=600, height=800)
            page.draw_line((300, 40), (300, 730))
            for y in (250, 480):
                page.draw_line((40, y), (560, y))
            for column, x in enumerate((50, 350)):
                for row, y in enumerate((100, 330, 560)):
                    page.insert_text((x, y), f'Panel {column + 1}-{row + 1}\nOriginal values 001\n120 plus 14.7', fontsize=10)
            data = source_page(page)
            before = deepcopy(data)
            layout = analyze(page, data)
            self.assertEqual(len(layout['separadores']), 3)
            self.assertEqual(len(layout['regiones']), 6)
            expected = [(bi, li) for bi, block in enumerate(data['bloques']) for li, line in enumerate(block['lineas']) if line['texto'].strip()]
            found = [(f['bloque'], f['linea']) for region in layout['regiones'] for f in region['fragmentos']]
            self.assertEqual(Counter(found), Counter(expected))
            for region in layout['regiones']:
                self.assertEqual(region['texto'].count('Panel'), 1)
                for fragment in region['fragmentos']:
                    original = data['bloques'][fragment['bloque']]['texto']
                    self.assertEqual(original[fragment['inicio_caracter']:fragment['fin_caracter']].rstrip('\n'), fragment['texto'])
            for i, first in enumerate(layout['regiones']):
                self.assertTrue(all(overlap(first['bbox'], second['bbox']) == 0 for second in layout['regiones'][i + 1:]))
            self.assertEqual(data, before)

    def test_whitespace_can_separate_columns_without_any_rules(self):
        with pymupdf.open() as document:
            page = document.new_page()
            for x in (50, 330):
                page.insert_text((x, 100), 'First line of text\nSecond line of text', fontsize=10)
            layout = analyze(page)
            self.assertEqual(layout['separadores'], [])
            self.assertEqual(len(layout['regiones']), 2)

    def test_single_paragraph_is_not_forced_into_a_fixed_number_of_regions(self):
        with pymupdf.open() as document:
            page = document.new_page()
            page.insert_text((50, 100), 'First line\nSecond line\nThird line', fontsize=10)
            self.assertEqual(len(analyze(page)['regiones']), 1)

    def test_reused_stencil_images_are_classified_per_occurrence(self):
        with pymupdf.open() as document:
            page = document.new_page(width=600, height=800)
            xref = mask_image(document)
            for x in (200, 400):
                page.insert_image(pymupdf.Rect(x - 10, 50, x + 10, 750), xref=xref)
            layout = analyze(page)
            self.assertEqual(layout['imagenes']['apariciones'], 2)
            self.assertEqual(layout['imagenes']['recursos_unicos'], 1)
            self.assertEqual(layout['imagenes']['separadores'], 2)
            self.assertEqual(layout['imagenes']['sin_clasificar'], 0)
            self.assertEqual(len(layout['separadores']), 2)
            self.assertTrue(all(s['grosor'] <= 2 for s in layout['separadores']))

    def test_only_visible_part_of_mask_is_used_as_separator(self):
        with pymupdf.open() as document:
            page = document.new_page(width=600, height=800)
            page.insert_image(pymupdf.Rect(190, 50, 210, 750), xref=mask_image(document))
            page.draw_rect(pymupdf.Rect(180, 50, 220, 400), color=(1, 1, 1), fill=(1, 1, 1))
            layout = analyze(page)
            self.assertEqual(len(layout['separadores']), 1)
            self.assertGreaterEqual(layout['separadores'][0]['inicio'], 399)

    def test_fully_covered_mask_is_not_used_to_cut_the_page(self):
        with pymupdf.open() as document:
            page = document.new_page()
            page.insert_image(pymupdf.Rect(190, 50, 210, 750), xref=mask_image(document))
            page.draw_rect(pymupdf.Rect(180, 40, 220, 760), color=(1, 1, 1), fill=(1, 1, 1))
            layout = analyze(page)
            self.assertEqual(layout['separadores'], [])
            self.assertEqual(layout['imagenes']['separadores_no_visibles'], 1)

    def test_ordinary_raster_rule_is_recognized(self):
        with pymupdf.open() as document:
            page = document.new_page()
            pixels = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 40, 400), 0)
            pixels.clear_with(255)
            pixels.set_rect(pymupdf.IRect(19, 0, 21, 400), (0,))
            page.insert_image(pymupdf.Rect(190, 50, 210, 750), pixmap=pixels)
            layout = analyze(page)
            self.assertEqual(layout['imagenes']['separadores'], 1)

    def test_chart_axes_and_table_grid_are_protected(self):
        with pymupdf.open() as document:
            page = document.new_page()
            page.draw_polyline([(100, 300), (100, 100), (300, 100)])
            page.draw_polyline([(100, 250), (150, 180), (210, 220), (280, 130)])
            page.insert_text((120, 150), 'Chart label')
            layout = analyze(page)
            self.assertEqual(layout['separadores'], [])
            self.assertTrue(any(item['tipo'] == 'grafico_vectorial' for region in layout['regiones'] for item in region['objetos']))
            for x in (350, 420, 490):
                page.draw_line((x, 100), (x, 300))
            for y in (100, 150, 200, 250, 300):
                page.draw_line((350, y), (490, y))
            data = source_page(page, [{'bbox': [350, 100, 490, 300], 'numero_filas': 4, 'numero_columnas': 2}])
            layout = analyze(page, data)
            self.assertFalse(any(s['posicion'] in (350, 420, 490) for s in layout['separadores']))

    def test_spanning_header_is_not_cut_by_a_partial_column_separator(self):
        with pymupdf.open() as document:
            page = document.new_page(width=600, height=800)
            page.insert_text((50, 80), 'A long title spanning both columns of this page', fontsize=18)
            page.draw_line((300, 160), (300, 700))
            for x in (50, 350):
                page.insert_text((x, 200), 'Paragraph\nSecond line', fontsize=10)
            layout = analyze(page)
            title = [region for region in layout['regiones'] if 'spanning' in region['texto']]
            self.assertEqual(len(title), 1)
            self.assertGreater(title[0]['bbox'][2], 300)

    def test_text_without_geometry_is_preserved_separately(self):
        data = {'bloques': [{'texto': 'No coordinates', 'bbox': None}], 'tablas': []}
        regions, unpositioned = partition_page(data, [0, 0, 600, 800], [])
        self.assertEqual(regions, [])
        self.assertEqual(unpositioned[0]['texto'], 'No coordinates')

    def test_rotation_is_restored_after_analysis(self):
        with pymupdf.open() as document:
            page = document.new_page(width=600, height=800)
            page.insert_text((50, 100), 'Rotated text')
            page.set_rotation(90)
            layout = analyze(page)
            self.assertEqual(page.rotation, 90)
            self.assertEqual(layout['bbox'], [0, 0, 600, 800])


class PageLayoutIntegrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.pdf = self.root / 'paper.pdf'
        with pymupdf.open() as document:
            page = document.new_page()
            page.insert_text((50, 100), 'Original 001 values\nSecond line', fontsize=10)
            page.draw_line((290, 60), (290, 400))
            page.insert_text((350, 100), 'Another region\nKept exactly', fontsize=10)
            document.save(self.pdf)
        self.document = {'id': 1, 'archivo': 'paper.pdf', 'ruta': str(self.pdf)}

    def test_first_pass_saves_map_and_preserves_text_words_and_index(self):
        with pymupdf.open(self.pdf) as original:
            expected = original[0].get_text('text', sort=True)
        messages = []
        payload = extract_file(self.pdf, messages.append)
        self.assertEqual(payload['version_extractor'], 7)
        page = payload['datos']['paginas'][0]
        self.assertEqual(page['texto_original'], expected)
        self.assertLess(page['texto'].index('Second line'), page['texto'].index('Another region'))
        self.assertIn('maquetacion', page)
        self.assertEqual(page['conteo_palabras']['extraidas_texto'], len(expected.split()))
        self.assertTrue(any('regiones' in message and 'separadores' in message for message in messages))
        full = extract_file(self.pdf, defer_pdf_tables=False)
        self.assertEqual(full['version_extractor'], 3)
        self.assertNotIn('maquetacion', full['datos']['paginas'][0])

    def test_old_payload_can_be_analyzed_without_table_redetection_or_source_changes(self):
        payload = extract_file(self.pdf)
        page = payload['datos']['paginas'][0]
        page.pop('maquetacion')
        before = deepcopy(payload)
        with patch.object(pymupdf.Page, 'find_tables', side_effect=AssertionError('No debe detectar tablas otra vez')):
            layout = get_page_layout(self.document, payload, page)
        self.assertEqual(len(layout['regiones']), 2)
        self.assertEqual(payload, before)

    def test_cached_layout_is_readable_without_original_and_exports_verify_source(self):
        payload = extract_file(self.pdf)
        page = payload['datos']['paginas'][0]
        self.pdf.write_bytes(b'Changed PDF')
        self.assertEqual(get_page_layout(self.document, payload, page), page['maquetacion'])
        with self.assertRaisesRegex(ValueError, 'cambió'):
            export_page_layout(self.document, payload, page, page['maquetacion'], self.root / 'exports')

    def test_map_and_individual_region_export_keep_provenance_and_pdf_unchanged(self):
        payload = extract_file(self.pdf)
        page = payload['datos']['paginas'][0]
        layout = page['maquetacion']
        digest = file_hash(self.pdf)
        for identifier in (None, 'R001'):
            image, metadata = export_page_layout(self.document, payload, page, layout, self.root / 'exports', identifier)
            self.assertTrue(image.is_file())
            pixmap = pymupdf.Pixmap(image)
            self.assertGreater(pixmap.width, 0)
            saved = json.loads(metadata.read_text(encoding='utf-8'))
            self.assertEqual(saved['procedencia']['sha256_pdf'], digest)
            if identifier:
                self.assertIn('Original 001', saved['region']['texto'])
            else:
                self.assertEqual(saved['maquetacion'], layout)
        self.assertEqual(file_hash(self.pdf), digest)

    def test_viewer_reads_and_exports_a_region_and_database_menu_exposes_map(self):
        payload = extract_file(self.pdf)
        page = payload['datos']['paginas'][0]
        with patch('builtins.input', side_effect=['1', '', '0']), patch.object(page_layout_viewer, 'clear_screen'), patch.object(
            database_viewer, '_print_paginated', return_value=True
        ) as reader:
            page_layout_viewer.show_page_layout(self.document, payload, page)
        self.assertIn('Original 001', reader.call_args.args[0])
        with patch('builtins.input', side_effect=['m', '0']), patch.object(database_viewer, '_print_paginated', return_value=True), patch.object(
            page_layout_viewer, 'show_page_layout'
        ) as viewer:
            database_viewer._show_pdf(self.document, payload)
        viewer.assert_called_once()


if __name__ == '__main__':
    unittest.main()
