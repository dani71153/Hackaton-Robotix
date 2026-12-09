"""Pruebas de extracción, persistencia y consulta con bases temporales."""

from contextlib import redirect_stdout
from datetime import date
from decimal import Decimal
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import openpyxl
import pymupdf

from ui import database_viewer, console_formatting
from extractors import extract_file
from extractors.common import normalize
from services import ingestion
import initialize
from storage import repository


def make_pdf(path, blank_page=False):
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((50, 50), "Research results: 12 samples.")
        if blank_page:
            document.new_page()
        document.save(path)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.output = io.StringIO()
        context = redirect_stdout(self.output)
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        self.database = self.root / "database.db"
        with patch.object(initialize, "DATABASE_PATH", self.database):
            initialize.initialize_database()

    def project(self):
        project = self.root / "dataset" / "collection" / "01_Project"
        (project / "data" / "nested").mkdir(parents=True)
        make_pdf(project / "paper.pdf")
        (project / "README.md").write_text("Project documentation", encoding="utf-8")
        (project / "data" / "nested" / "a'\u00f1.csv").write_text("id,value\n001,3.50\n", encoding="utf-8")
        (project / "data" / "unknown.bin").write_bytes(b"\x00\xff")
        return project

    def query(self, sql, parameters=()):
        connection = sqlite3.connect(self.database)
        try:
            return connection.execute(sql, parameters).fetchall()
        finally:
            connection.close()

    def test_csv_preserves_strings_duplicate_headers_and_quoted_delimiters(self):
        path = self.root / "DATA.CSV"
        path.write_text('id;value;value\n001;3.50;"a;b"\n', encoding="utf-8-sig")
        payload = extract_file(path)
        self.assertEqual(payload["estado_extraccion"], "correcto")
        self.assertEqual(payload["datos"]["filas"], [["id", "value", "value"], ["001", "3.50", "a;b"]])
        json.dumps(payload, allow_nan=False)

    def test_csv_reports_encoding_and_preserves_uneven_rows(self):
        path = self.root / "data.csv"
        path.write_bytes('name,value\nPe\u00f1a,2,extra\n'.encode("cp1252"))
        payload = extract_file(path)
        self.assertEqual(payload["estado_extraccion"], "parcial")
        self.assertEqual(payload["datos"]["filas"][1], ["Pe\u00f1a", "2", "extra"])
        self.assertEqual(len(payload["incidencias"]), 2)

    def test_csv_preserves_leading_spaces_in_original_values(self):
        path = self.root / "spaces.csv"
        path.write_text("id, value\n001,  original\n", encoding="utf-8")
        payload = extract_file(path)
        self.assertEqual(payload["datos"]["filas"], [["id", " value"], ["001", "  original"]])

    def test_empty_csv_is_reported(self):
        path = self.root / "empty.csv"
        path.touch()
        payload = extract_file(path)
        self.assertEqual(payload["estado_extraccion"], "parcial")
        self.assertEqual(payload["datos"]["filas"], [])

    def test_pdf_extracts_text_and_reports_blank_pages(self):
        path = self.root / "paper.pdf"
        make_pdf(path, blank_page=True)
        payload = extract_file(path)
        self.assertEqual(payload["estado_extraccion"], "parcial")
        self.assertEqual(payload["datos"]["numero_paginas"], 2)
        self.assertIn("12 samples", payload["datos"]["paginas"][0]["texto"])
        self.assertTrue(any(item["ubicacion"] == "p\u00e1gina 2" for item in payload["incidencias"]))

    def test_pdf_counts_words_per_page_and_totals_without_duplicating_blocks(self):
        path = self.root / "counts.pdf"
        make_pdf(path, blank_page=True)
        messages = []
        payload = extract_file(path, progress=messages.append)
        pages = payload["datos"]["paginas"]
        self.assertEqual(pages[0]["conteo_palabras"], {
            "original_capa_texto": 4, "extraidas_texto": 4, "diferencia": 0
        })
        self.assertEqual(pages[1]["conteo_palabras"], {
            "original_capa_texto": 0, "extraidas_texto": 0, "diferencia": 0
        })
        self.assertEqual(payload["datos"]["conteo_palabras"]["extraidas_texto"], 4)
        self.assertEqual(payload["datos"]["conteo_palabras"]["original_capa_texto"], 4)
        self.assertTrue(any("Original" in item or "originales" in item for item in messages))

    def test_pdf_image_only_page_has_unknown_original_count(self):
        path = self.root / "scan.pdf"
        with pymupdf.open() as source:
            page = source.new_page()
            page.insert_text((50, 50), "Visible words stored as an image")
            image = page.get_pixmap().tobytes("png")
        with pymupdf.open() as document:
            page = document.new_page()
            page.insert_image(page.rect, stream=image)
            document.save(path)
        payload = extract_file(path)
        counts = payload["datos"]["paginas"][0]["conteo_palabras"]
        self.assertIsNone(counts["original_capa_texto"])
        self.assertIsNone(counts["diferencia"])
        self.assertEqual(counts["extraidas_texto"], 0)
        self.assertIsNone(payload["datos"]["conteo_palabras"]["original_capa_texto"])
        self.assertEqual(payload["datos"]["conteo_palabras"]["paginas_sin_conteo_original"], [1])

    def test_pdf_word_count_difference_is_reported_for_review(self):
        path = self.root / "difference.pdf"
        make_pdf(path)
        original_get_text = pymupdf.Page.get_text
        def get_text_with_different_word_count(page, option="text", *args, **kwargs):
            result = original_get_text(page, option, *args, **kwargs)
            if option == "words":
                return result + [result[0]]
            return result
        with patch.object(pymupdf.Page, "get_text", new=get_text_with_different_word_count):
            payload = extract_file(path)
        self.assertEqual(payload["datos"]["paginas"][0]["conteo_palabras"]["diferencia"], -1)
        self.assertEqual(payload["estado_extraccion"], "parcial")
        self.assertTrue(any("Conteo de palabras" in item["mensaje"] for item in payload["incidencias"]))

    def test_first_pass_indexes_cells_without_storing_table_values(self):
        path = self.root / "table.pdf"
        with pymupdf.open() as document:
            page = document.new_page()
            for x in (50, 150, 250):
                page.draw_line((x, 100), (x, 190))
            for y in (100, 130, 160, 190):
                page.draw_line((50, y), (250, y))
            for row, values in enumerate((("id", "value"), ("001", "12"), ("002", "24"))):
                for column, value in enumerate(values):
                    page.insert_text((60 + column * 100, 120 + row * 30), value)
            document.save(path)
        payload = extract_file(path)
        index = payload['datos']['paginas'][0]['tablas'][0]
        self.assertNotIn('filas', index)
        self.assertEqual(index['estado_extraccion'], 'pendiente')
        self.assertEqual(len(index['celdas']), 3)
        self.assertEqual(len(index['celdas'][0]), 2)
        self.assertEqual(index['bbox'], [50, 100, 250, 190])

    def test_xlsx_keeps_all_sheets_dates_formats_and_formulas(self):
        path = self.root / "book.xlsx"
        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.title = "Original"
        sheet.append(["001", 1.25, date(2026, 12, 8)])
        sheet.append([None, "=SUM(B1:B1)"])
        sheet["B1"].number_format = "0.00"
        hidden = workbook.create_sheet("Hidden")
        hidden.sheet_state = "hidden"
        hidden.append(["preserved"])
        workbook.save(path)
        workbook.close()
        original = path.read_bytes()
        payload = extract_file(path)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(payload["estado_extraccion"], "parcial")
        self.assertEqual(payload["datos"]["numero_hojas"], 2)
        first = payload["datos"]["hojas"][0]
        self.assertEqual(first["filas"][0][0], "001")
        self.assertEqual(first["filas"][0][2]["valor"], "2026-12-08T00:00:00")
        self.assertEqual(first["formatos_celdas"]["B1"], "0.00")
        self.assertEqual(first["formulas"][0]["formula"], "=SUM(B1:B1)")
        self.assertIsNone(first["formulas"][0]["valor_guardado"])
        self.assertEqual(payload["datos"]["hojas"][1]["visibilidad"], "hidden")

    def test_unknown_format_and_invalid_pdf_are_explicit_failures(self):
        path = self.root / "unknown.bin"
        path.write_bytes(b"unknown")
        self.assertEqual(extract_file(path)["estado_extraccion"], "no_compatible")
        path = self.root / "broken.pdf"
        path.write_bytes(b"not a PDF")
        payload = extract_file(path)
        self.assertEqual(payload["estado_extraccion"], "error")
        self.assertTrue(payload["incidencias"])

    def test_missing_optional_dependency_is_reported(self):
        path = self.root / "book.xls"
        path.write_bytes(b"placeholder")
        with patch("extractors.dispatcher.import_module", side_effect=ImportError("xlrd")):
            payload = extract_file(path)
        self.assertEqual(payload["estado_extraccion"], "error")
        self.assertEqual(payload["incidencias"][0]["ubicacion"], "dependencias")

    def test_serialization_preserves_special_values_and_reports_unknown_types(self):
        issues = []
        data = normalize([date(2026, 12, 8), Decimal("3.500"), float("nan"), object()], issues)
        json.dumps(data, allow_nan=False)
        self.assertEqual(data[0]["valor"], "2026-12-08")
        self.assertEqual(data[1]["valor"], "3.500")
        self.assertEqual(data[2]["__tipo__"], "float")
        self.assertEqual(data[3]["__tipo_no_serializable__"], "object")
        self.assertEqual(len(issues), 1)

    def test_discovery_accepts_collection_dataset_and_project_roots(self):
        project = self.project()
        for root in (project, project.parent, project.parent.parent):
            self.assertEqual(ingestion.discover_projects(root), [project])

    def test_ingestion_routes_every_file_and_keeps_foreign_keys_valid(self):
        project = self.project()
        report = ingestion.ingest_project(project, self.database, progress=lambda message: None)
        self.assertEqual(report["recuento"]["insertado"], 4)
        self.assertEqual(self.query("SELECT COUNT(*) FROM Proyectos"), [(1,)])
        self.assertEqual(self.query("SELECT COUNT(*) FROM Papers"), [(1,)])
        self.assertEqual(self.query("SELECT COUNT(*) FROM Data"), [(2,)])
        self.assertEqual(self.query("SELECT COUNT(*) FROM Supplements"), [(1,)])
        self.assertEqual(self.query("SELECT COUNT(*) FROM EstructurasPaper"), [(1,)])
        self.assertGreater(self.query("SELECT COUNT(*) FROM Bloques")[0][0], 0)
        self.assertEqual(self.query("PRAGMA foreign_key_check"), [])
        content = json.loads(self.query("SELECT contenido FROM Data WHERE archivo LIKE 'a%'")[0][0])
        self.assertEqual(content["datos"]["filas"][1], ["001", "3.50"])
        self.assertTrue(Path(report["informe"]).is_file())
        self.assertIn("unknown.bin", json.dumps(report["incidencias"]))

    def test_rerun_does_not_duplicate_files_or_projects(self):
        project = self.project()
        ingestion.ingest_project(project, self.database, progress=lambda message: None)
        report = ingestion.ingest_project(project, self.database, progress=lambda message: None)
        self.assertEqual(report["recuento"]["reutilizado"], 3)
        self.assertEqual(report["recuento"]["actualizado"], 1)
        self.assertEqual(report["recuento"]["insertado"], 0)
        self.assertEqual(self.query("SELECT COUNT(*) FROM Proyectos"), [(1,)])
        self.assertEqual(self.query("SELECT COUNT(*) FROM Data"), [(2,)])

    def test_legacy_pdf_is_refreshed_without_reextracting_unchanged_csv(self):
        project = self.project()
        ingestion.ingest_project(project, self.database, progress=lambda message: None)
        pdf = json.loads(self.query("SELECT contenido FROM Papers")[0][0])
        pdf.pop("version_extractor")
        pdf["datos"].pop("conteo_palabras")
        for page in pdf["datos"]["paginas"]:
            page.pop("conteo_palabras")
        csv_payload = json.loads(self.query("SELECT contenido FROM Data WHERE archivo LIKE 'a%'")[0][0])
        csv_payload.pop("version_extractor")
        connection = sqlite3.connect(self.database)
        try:
            connection.execute("UPDATE Papers SET contenido = ?", (json.dumps(pdf),))
            connection.execute("UPDATE Data SET contenido = ? WHERE archivo LIKE 'a%'", (json.dumps(csv_payload),))
            connection.commit()
        finally:
            connection.close()
        report = ingestion.ingest_project(project, self.database, progress=lambda message: None)
        pdf_record = next(item for item in report["archivos"] if item["tabla"] == "Papers")
        csv_record = next(item for item in report["archivos"] if item["archivo"].endswith(".csv"))
        self.assertEqual(pdf_record["operacion"], "actualizado")
        self.assertEqual(csv_record["operacion"], "reutilizado")
        self.assertIn("conteo_palabras", json.loads(self.query("SELECT contenido FROM Papers")[0][0])["datos"])

    def test_unchanged_pdf_with_warnings_is_reused_but_errors_are_retried(self):
        project = self.project()
        (project / "paper.pdf").unlink()
        make_pdf(project / "paper.pdf", blank_page=True)
        ingestion.ingest_project(project, self.database, progress=lambda message: None)
        report = ingestion.ingest_project(project, self.database, progress=lambda message: None)
        self.assertEqual(next(item for item in report["archivos"] if item["tabla"] == "Papers")["operacion"], "reutilizado")
        content = json.loads(self.query("SELECT contenido FROM Papers")[0][0])
        content["incidencias"].append({"ubicacion": "test", "nivel": "error", "mensaje": "retry"})
        connection = sqlite3.connect(self.database)
        try:
            connection.execute("UPDATE Papers SET contenido = ?", (json.dumps(content),))
            connection.commit()
        finally:
            connection.close()
        report = ingestion.ingest_project(project, self.database, progress=lambda message: None)
        self.assertEqual(next(item for item in report["archivos"] if item["tabla"] == "Papers")["operacion"], "actualizado")

    def test_changed_source_updates_same_record_and_preserves_review_fields(self):
        project = self.project()
        ingestion.ingest_project(project, self.database, progress=lambda message: None)
        document_id = self.query("SELECT id FROM Data WHERE archivo LIKE 'a%'")[0][0]
        connection = sqlite3.connect(self.database)
        try:
            connection.execute("UPDATE Data SET estado = 7, resultados = 'review' WHERE id = ?", (document_id,))
            connection.commit()
        finally:
            connection.close()
        (project / "data" / "nested" / "a'\u00f1.csv").write_text("id,value\n001,9.25\n", encoding="utf-8")
        ingestion.ingest_project(project, self.database, progress=lambda message: None)
        record = self.query("SELECT id, estado, resultados, contenido FROM Data WHERE id = ?", (document_id,))[0]
        self.assertEqual(record[:3], (document_id, 7, "review"))
        self.assertEqual(json.loads(record[3])["datos"]["filas"][1][1], "9.25")

    def test_failed_reextraction_preserves_previous_successful_content(self):
        project = self.project()
        ingestion.ingest_project(project, self.database, progress=lambda message: None)
        original = self.query("SELECT contenido FROM Papers")[0][0]
        (project / "paper.pdf").write_bytes(b"corrupt PDF")
        report = ingestion.ingest_project(project, self.database, progress=lambda message: None)
        self.assertEqual(report["recuento"]["conservado"], 1)
        self.assertEqual(self.query("SELECT contenido FROM Papers")[0][0], original)
        self.assertTrue(any(item["estado"] == "error" for item in report["archivos"]))

    def test_database_write_failure_does_not_stop_other_files(self):
        project = self.project()
        original_save = ingestion.save_document
        def selective_save(connection, table, project_id, path, payload):
            if path.suffix == ".csv":
                raise sqlite3.OperationalError("simulated failure")
            return original_save(connection, table, project_id, path, payload)
        with patch.object(ingestion, "save_document", side_effect=selective_save):
            report = ingestion.ingest_project(project, self.database, progress=lambda message: None)
        self.assertEqual(report["recuento"]["fallido"], 1)
        self.assertEqual(self.query("SELECT COUNT(*) FROM Papers"), [(1,)])
        self.assertEqual(self.query("SELECT COUNT(*) FROM Supplements"), [(1,)])

    def test_missing_database_is_not_created_by_extraction(self):
        missing = self.root / "missing.db"
        with self.assertRaises(ValueError):
            ingestion.ingest_project(self.project(), missing, progress=lambda message: None)
        self.assertFalse(missing.exists())

    def test_viewer_fetches_full_json_only_for_selected_file_and_does_not_modify_database(self):
        project = self.project()
        ingestion.ingest_project(project, self.database, progress=lambda message: None)
        original = self.database.read_bytes()
        connection = repository.open_database(self.database, readonly=True)
        try:
            documents = repository.list_documents(connection, 1)
            self.assertTrue(all("contenido" not in item for _, item in documents))
        finally:
            connection.close()
        with patch("builtins.input", side_effect=["1", "2", "0"]), patch.object(database_viewer, "_print_paginated") as pager:
            database_viewer.show_database(self.database)
        payload = json.loads(pager.call_args.args[0])
        self.assertEqual(payload["datos"]["filas"][1], ["001", "3.50"])
        self.assertEqual(self.database.read_bytes(), original)

    def test_viewer_shows_pdf_text_counts_and_optional_json(self):
        ingestion.ingest_project(self.project(), self.database, progress=lambda message: None)
        original = self.database.read_bytes()
        with patch("builtins.input", side_effect=["1", "1", "c", "j", "0", "0"]), patch.object(database_viewer, "_print_paginated", return_value=True) as pager:
            database_viewer.show_database(self.database)
        displays = [call.args[0] for call in pager.call_args_list]
        page = displays[0]
        self.assertIn("Research results: 12 samples.", page)
        self.assertIn("EXTRA", page)
        self.assertIn("Palabras originales (capa PDF): 4", page)
        summary = next(text for text in displays if text.startswith("Comparaci"))
        self.assertIn("Original (capa PDF)", summary)
        self.assertIn("TOTAL", summary)
        payload = json.loads(next(text for text in displays if text.startswith("{")))
        self.assertEqual(payload["datos"]["paginas"][0]["conteo_palabras"]["extraidas_texto"], 4)
        self.assertEqual(self.database.read_bytes(), original)

    def test_pdf_viewer_navigates_original_page_numbers(self):
        path = self.root / "pages.pdf"
        make_pdf(path, blank_page=True)
        payload = extract_file(path)
        document = {"archivo": path.name, "ruta": str(path)}
        with patch("builtins.input", side_effect=["n", "p", "2", "0"]), patch.object(
            database_viewer, "_print_paginated", return_value=True
        ) as pager:
            database_viewer._show_pdf(document, payload)
        displays = [call.args[0] for call in pager.call_args_list]
        self.assertEqual(len(displays), 4)
        for text, page_number in zip(displays, (1, 2, 1, 2)):
            self.assertIn(f"{page_number}/2", text)
        self.assertIn("Research results: 12 samples.", displays[0])
        self.assertIn("No hay texto", displays[1])

    def test_pdf_page_display_preserves_lines_table_cells_and_page_issues(self):
        page = {
            "pagina": 1,
            "texto": "First line\nSecond line",
            "conteo_palabras": {"original_capa_texto": 4, "extraidas_texto": 4, "diferencia": 0},
            "tablas": [{"tabla": 1, "bbox": [1, 2, 3, 4], "filas": [["001", "12.50"], [None, "multiple\nlines"]]}],
        }
        payload = {"incidencias": [
            {"ubicacion": "p\u00e1gina 1", "nivel": "advertencia", "mensaje": "Review first page"},
            {"ubicacion": "p\u00e1gina 2", "nivel": "advertencia", "mensaje": "Other page only"},
        ]}
        original = json.dumps(page)
        result = database_viewer._format_pdf_page({"archivo": "paper.pdf", "ruta": "original.pdf"}, payload, page, 0, 2)
        self.assertIn("First line Second line", result)
        self.assertNotIn("First line\\nSecond line", result)
        self.assertIn("001", result)
        self.assertIn("12.50", result)
        self.assertIn("NULL", result)
        self.assertIn("multiple lines", result)
        self.assertIn("Review first page", result)
        self.assertNotIn("Other page only", result)
        self.assertEqual(json.dumps(page), original)

    def test_reading_view_orders_columns_and_keeps_all_blocks_once(self):
        page = {"bloques": [
            {"bbox": [0, 0, 100, 10], "texto": "Full-width title"},
            {"bbox": [0, 20, 40, 40], "texto": "Left-column first"},
            {"bbox": [60, 20, 100, 40], "texto": "Right-column first"},
            {"bbox": [0, 45, 40, 65], "texto": "Left-column second"},
            {"bbox": [60, 45, 100, 65], "texto": "Right-column second"},
            {"bbox": [0, 80, 100, 90], "texto": "Full-width footer"},
        ]}
        result = console_formatting.pdf_reading_text(page, width=42)
        expected = ["Full-width title", "Left-column first", "Left-column second", "Right-column first", "Right-column second", "Full-width footer"]
        positions = [result.index(text) for text in expected]
        self.assertEqual(positions, sorted(positions))
        self.assertTrue(all(result.count(text) == 1 for text in expected))

    def test_reading_view_reflows_without_discarding_nonwhitespace_characters(self):
        text = "                         A title\n\n     First paragraph with a very long " + "identifier" * 10 + "\n      continued here."
        page = {"texto": text}
        original = json.dumps(page)
        result = console_formatting.pdf_reading_text(page, width=42)
        self.assertTrue(all(len(line) <= 42 for line in result.splitlines()))
        self.assertTrue(all(not line.startswith(" ") for line in result.splitlines() if line))
        self.assertEqual(re.sub(r"\s", "", result), re.sub(r"\s", "", text))
        self.assertEqual(json.dumps(page), original)

    def test_reading_view_joins_drop_cap_from_same_column(self):
        page = {"bloques": [
            {"bbox": [10, 10, 20, 40], "texto": "T\n"},
            {"bbox": [10, 20, 100, 60], "texto": "ype 2 diabetes\nstarts here."},
        ]}
        original = json.dumps(page)
        result = console_formatting.pdf_reading_text(page, width=60)
        self.assertIn("Type 2 diabetes starts here.", result)
        self.assertEqual(json.dumps(page), original)

    def test_adaptive_tables_fit_narrow_and_wide_terminals(self):
        for width in (30, 42, 80, 120):
            with self.subTest(width=width):
                result = console_formatting.format_table(
                    ["Fila", "C1", "C2"], [[1, "001", "12.50"], [2, "long text " * 8, None]], width=width
                )
                self.assertTrue(all(len(line) <= width for line in result.splitlines()), result)
                self.assertIn("001", result)
                self.assertIn("12.50", result)
                self.assertIn("NULL", result)

    def test_wide_tables_use_readable_rows_instead_of_overflowing(self):
        result = console_formatting.format_table(
            [f"C{index}" for index in range(12)], [[f"value{index}" for index in range(12)]], width=40
        )
        self.assertTrue(all(len(line) <= 40 for line in result.splitlines()))
        self.assertTrue(all(f"value{index}" in result for index in range(12)))

    def test_formatted_pdf_page_fits_terminal_width(self):
        page = {"pagina": 1, "texto": "                  Content " * 30, "tablas": []}
        with patch.object(console_formatting.shutil, "get_terminal_size", return_value=os.terminal_size((44, 20))):
            result = database_viewer._format_pdf_page(
                {"archivo": "long-name.pdf", "ruta": "C:/" + "long-directory/" * 15},
                {"incidencias": []}, page, 0, 1,
            )
        self.assertTrue(all(len(line) <= 42 for line in result.splitlines()), result)

    def test_raw_text_command_returns_exact_saved_text(self):
        ingestion.ingest_project(self.project(), self.database, progress=lambda message: None)
        original_database = self.database.read_bytes()
        saved = json.loads(self.query("SELECT contenido FROM Papers")[0][0])["datos"]["paginas"][0]["texto"]
        with patch("builtins.input", side_effect=["1", "1", "r", "0", "0"]), patch.object(
            database_viewer, "_print_paginated", return_value=True
        ) as pager:
            database_viewer.show_database(self.database)
        self.assertEqual(pager.call_args_list[1].args[0], saved)
        self.assertEqual(self.database.read_bytes(), original_database)

    def test_pager_uses_terminal_height_after_wrapping(self):
        with patch.object(database_viewer.shutil, "get_terminal_size", return_value=os.terminal_size((80, 12))), patch(
            "builtins.input", return_value="q"
        ):
            self.assertFalse(database_viewer._print_paginated("\n".join(f"unique-line-{number}" for number in range(7))))
        self.assertIn("unique-line-5", self.output.getvalue())
        self.assertNotIn("unique-line-6", self.output.getvalue())

    def test_pdf_viewer_checks_boundaries_without_reprinting_current_page(self):
        path = self.root / "pages.pdf"
        make_pdf(path, blank_page=True)
        with patch("builtins.input", side_effect=["p", "99", "invalid", "n", "n", "0"]), patch.object(
            database_viewer, "_print_paginated", return_value=True
        ) as pager:
            database_viewer._show_pdf({"archivo": path.name, "ruta": str(path)}, extract_file(path))
        self.assertEqual(pager.call_count, 2)
        self.assertIn("primera p\u00e1gina", self.output.getvalue())
        self.assertIn("\u00faltima p\u00e1gina", self.output.getvalue())

    def test_pdf_viewer_warns_if_original_changed_and_keeps_stored_text(self):
        path = self.root / "changed.pdf"
        make_pdf(path)
        payload = extract_file(path)
        path.write_bytes(b"changed after extraction")
        with patch("builtins.input", return_value="0"), patch.object(
            database_viewer, "_print_paginated", return_value=True
        ) as pager:
            database_viewer._show_pdf({"archivo": path.name, "ruta": str(path)}, payload)
        self.assertIn("cambi\u00f3 desde la extracci\u00f3n", pager.call_args.kwargs['heading'])
        self.assertIn("Research results: 12 samples.", pager.call_args.args[0])

    def test_open_original_uses_current_page_and_does_not_open_during_tests(self):
        path = self.root / "original with spaces.pdf"
        make_pdf(path, blank_page=True)
        with patch("builtins.input", side_effect=["2", "o", "0"]), patch.object(
            database_viewer, "_print_paginated", return_value=True
        ), patch.object(database_viewer.webbrowser, "open", return_value=True) as browser:
            database_viewer._show_pdf({"archivo": path.name, "ruta": str(path)}, extract_file(path))
        browser.assert_called_once_with(path.resolve().as_uri() + "#page=2", new=2)

    def test_quitting_text_pager_returns_to_file_list(self):
        ingestion.ingest_project(self.project(), self.database, progress=lambda message: None)
        with patch("builtins.input", side_effect=["1", "1", "0"]) as user_input, patch.object(
            database_viewer, "_print_paginated", return_value=False
        ):
            database_viewer.show_database(self.database)
        self.assertEqual(user_input.call_count, 3)

    def test_pager_reports_when_user_stops_reading(self):
        with patch("builtins.input", return_value="q"):
            self.assertFalse(database_viewer._print_paginated("one\ntwo\nthree", page_lines=1))
        self.assertTrue(database_viewer._print_paginated("complete", page_lines=1))

    def test_main_menu_processes_one_project_and_returns_from_viewer(self):
        project = self.project()
        with patch.object(initialize, "DATABASE_PATH", self.database), patch.object(
            initialize, "load_dataset_root", return_value=str(project.parent.parent)
        ), patch("builtins.input", side_effect=["4", "1", "5", "1", "0", "0"]):
            initialize.main()
        self.assertEqual(self.query("SELECT COUNT(*) FROM Proyectos"), [(1,)])
        self.assertIn("Proyecto activo:", self.output.getvalue())
        self.assertIn("unknown.bin", self.output.getvalue())


if __name__ == "__main__":
    unittest.main()
