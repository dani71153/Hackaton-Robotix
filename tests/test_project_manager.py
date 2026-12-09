"""Relectura forzada, eliminación respaldada y aislamiento entre proyectos."""

from contextlib import closing, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import pymupdf

import initialize
from extractors.dispatcher import file_hash
from services import ingestion, project_service
from services.table_extraction_service import run_second_pass
from services.table_service import archive_table, verify_archive
from storage.repository import open_database
from storage.table_repository import list_table_blocks
from ui import project_manager


def make_project(root, name):
    directory = root / 'dataset' / name
    (directory / 'data').mkdir(parents=True)
    (directory / 'README.md').write_text('Project description', encoding='utf-8')
    (directory / 'data' / 'values.csv').write_text('id,value\n001,12.50\n', encoding='utf-8')
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((50, 60), 'METHODS', fontsize=14, fontname='hebo')
        page.insert_text((50, 90), 'Study Sample', fontsize=11, fontname='hebo')
        page.insert_text((50, 120), 'Original evidence for the project.', fontsize=10)
        page.insert_text((50, 160), 'Table 1. Measurements', fontsize=10)
        for x in (50, 150, 250):
            page.draw_line((x, 180), (x, 270))
        for y in (180, 210, 240, 270):
            page.draw_line((50, y), (250, y))
        for row, values in enumerate((('ID', 'Value'), ('001', '12.50'), ('002', '24.00'))):
            for column, value in enumerate(values):
                page.insert_text((60 + column * 100, 200 + row * 30), value, fontsize=10)
        document.save(directory / 'paper.pdf')
    return directory


class ProjectManagerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = self.root / 'database.db'
        self.output = io.StringIO()
        context = redirect_stdout(self.output)
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        with patch.object(initialize, 'DATABASE_PATH', self.database):
            initialize.initialize_database()
        self.project = make_project(self.root, '01_Project')
        self.other = make_project(self.root, '02_Other')
        for path in (self.project, self.other):
            ingestion.ingest_project(path, self.database, progress=lambda message: None)
        run_second_pass(self.database, 1, progress=lambda message: None)
        connection = open_database(self.database, readonly=True)
        try:
            self.block_id = list_table_blocks(connection, 1)[0]['bloque_id']
        finally:
            connection.close()
        self.archive, _ = archive_table(self.database, self.block_id)
        self.exports = self.root / 'exports' / 'proyecto_1'
        other_exports = self.root / 'exports' / 'proyecto_2'
        other_exports.mkdir(parents=True)
        (other_exports / 'other.txt').write_text('Other project', encoding='utf-8')

    def rows(self, sql, args=()):
        connection = sqlite3.connect(self.database)
        try:
            return connection.execute(sql, args).fetchall()
        finally:
            connection.close()

    def snapshot(self):
        return {name: self.rows(f'SELECT * FROM {name} ORDER BY rowid') for name in (
            'Proyectos', 'Papers', 'Data', 'Supplements', 'EstructurasPaper', 'Secciones',
            'Bloques', 'ExtraccionesTabla', 'TablasArchivadas')}

    def test_force_rereads_every_file_and_keeps_ids_reviews_structure_and_archives(self):
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("UPDATE Papers SET estado=7,resultados='Reviewed' WHERE project_id=1")
            connection.execute("UPDATE Proyectos SET estado=9,conclusiones='Notes' WHERE project_id=1")
        before = self.snapshot()
        with patch.object(ingestion, 'extract_file', wraps=ingestion.extract_file) as extractor:
            report = project_service.reread_project(self.database, 1, progress=lambda message: None)
        self.assertEqual(extractor.call_count, 3)
        self.assertEqual(report['recuento']['reutilizado'], 0)
        self.assertEqual(report['recuento']['actualizado'], 3)
        self.assertTrue(report['relectura_forzada'])
        self.assertEqual(self.rows('SELECT id,estado,resultados FROM Papers WHERE project_id=1'), [(1, 7, 'Reviewed')])
        for table in ('Proyectos', 'EstructurasPaper', 'Secciones', 'Bloques', 'ExtraccionesTabla', 'TablasArchivadas'):
            self.assertEqual(self.snapshot()[table], before[table], table)
        verify_archive(self.archive)

    def test_reread_changed_csv_updates_existing_document_and_preserves_review(self):
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("UPDATE Data SET estado=3,resultados='Validated' WHERE project_id=1")
        identifier = self.rows('SELECT id FROM Data WHERE project_id=1')[0][0]
        (self.project / 'data' / 'values.csv').write_text('id,value\n001,9.25\n', encoding='utf-8')
        project_service.reread_project(self.database, 1, progress=lambda message: None)
        row = self.rows('SELECT id,estado,resultados,contenido FROM Data WHERE project_id=1')[0]
        self.assertEqual(row[:3], (identifier, 3, 'Validated'))
        self.assertEqual(json.loads(row[3])['datos']['filas'][1], ['001', '9.25'])

    def test_failed_forced_read_preserves_the_previous_successful_paper(self):
        previous = self.rows('SELECT contenido FROM Papers WHERE project_id=1')[0][0]
        extract = ingestion.extract_file
        def fail_pdf(path, *args, **kwargs):
            if Path(path).suffix == '.pdf':
                return {'datos': None, 'estado_extraccion': 'error', 'incidencias': [
                    {'ubicacion': 'archivo', 'nivel': 'error', 'mensaje': 'Test failure'}]}
            return extract(path, *args, **kwargs)
        with patch.object(ingestion, 'extract_file', side_effect=fail_pdf):
            report = project_service.reread_project(self.database, 1, progress=lambda message: None)
        self.assertEqual(report['recuento']['conservado'], 1)
        self.assertEqual(self.rows('SELECT contenido FROM Papers WHERE project_id=1')[0][0], previous)
        verify_archive(self.archive)

    def test_delete_removes_only_selected_project_and_preserves_dataset_in_backup(self):
        source_files = {str(path): file_hash(path) for path in self.project.rglob('*') if path.is_file()}
        other = project_service.get_project_summary(self.database, 2)
        summary = project_service.get_project_summary(self.database, 1)
        self.assertGreater(summary['registros']['Secciones'], 1)
        result = project_service.delete_project(self.database, 1, expected=summary)
        self.assertFalse(self.rows('SELECT * FROM Proyectos WHERE project_id=1'))
        self.assertEqual(project_service.get_project_summary(self.database, 2), other)
        self.assertEqual(self.rows('PRAGMA foreign_key_check'), [])
        self.assertEqual(self.rows('PRAGMA integrity_check'), [('ok',)])
        self.assertFalse(self.rows('SELECT * FROM TablasArchivadas'))
        self.assertFalse(self.rows('SELECT * FROM ExtraccionesTabla'))
        for path, digest in source_files.items():
            self.assertEqual(file_hash(path), digest)
        backup = Path(result['respaldo'])
        self.assertTrue((backup / 'database.db').is_file())
        self.assertTrue((backup / 'informe.json').is_file())
        self.assertTrue((backup / 'respaldo.json').is_file())
        with closing(sqlite3.connect(backup / 'database.db')) as saved:
            self.assertEqual(saved.execute('SELECT COUNT(*) FROM Proyectos WHERE project_id=1').fetchone()[0], 1)
            self.assertEqual(saved.execute('SELECT COUNT(*) FROM TablasArchivadas').fetchone()[0], 1)
        relocated = dict(self.archive)
        relocated['ruta_archivo'] = str(backup / 'exports' / Path(self.archive['ruta_archivo']).relative_to(self.exports))
        verify_archive(relocated)
        self.assertFalse(self.exports.exists())
        self.assertEqual((self.root / 'exports' / 'proyecto_2' / 'other.txt').read_text(encoding='utf-8'), 'Other project')

    def test_sql_failure_rolls_back_all_child_deletions(self):
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("CREATE TRIGGER prevent_delete BEFORE DELETE ON Proyectos WHEN OLD.project_id=1 BEGIN SELECT RAISE(ABORT,'blocked for test'); END")
        before = self.snapshot()
        with self.assertRaises(sqlite3.IntegrityError):
            project_service.delete_project(self.database, 1)
        self.assertEqual(self.snapshot(), before)
        verify_archive(self.archive)

    def test_export_move_failure_restores_files_and_database(self):
        before = self.snapshot()
        rename = Path.rename
        def fail_report(source, destination):
            if source == self.root / 'reports' / 'project_1_last.json':
                raise OSError('Test report move failure')
            return rename(source, destination)
        with patch.object(Path, 'rename', new=fail_report), self.assertRaises(OSError):
            project_service.delete_project(self.database, 1)
        self.assertEqual(self.snapshot(), before)
        self.assertTrue((self.root / 'reports' / 'project_1_last.json').is_file())
        verify_archive(self.archive)

    def test_backup_failure_prevents_deletion(self):
        (self.root / 'backups').write_text('Not a directory', encoding='utf-8')
        before = self.snapshot()
        with self.assertRaises(OSError):
            project_service.delete_project(self.database, 1)
        self.assertEqual(self.snapshot(), before)
        verify_archive(self.archive)

    def test_changed_preview_is_rejected_before_deleting_anything(self):
        summary = project_service.get_project_summary(self.database, 1)
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("UPDATE Proyectos SET nombre='Changed' WHERE project_id=1")
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, 'cambiaron'):
            project_service.delete_project(self.database, 1, expected=summary)
        self.assertEqual(self.snapshot(), before)

    def test_missing_original_prevents_reread_but_allows_database_deletion(self):
        (self.project / 'paper.pdf').unlink()
        with self.assertRaisesRegex(ValueError, 'paper.pdf'):
            project_service.reread_project(self.database, 1)
        project_service.delete_project(self.database, 1)
        self.assertFalse(self.rows('SELECT * FROM Proyectos WHERE project_id=1'))

    def test_delete_then_import_can_archive_again_without_folder_collisions(self):
        project_service.delete_project(self.database, 2)
        project_service.delete_project(self.database, 1)
        ingestion.ingest_project(self.project, self.database, progress=lambda message: None)
        self.assertEqual(self.rows('SELECT project_id FROM Proyectos'), [(1,)])
        run_second_pass(self.database, 1, progress=lambda message: None)
        connection = open_database(self.database, readonly=True)
        try:
            block_id = list_table_blocks(connection, 1)[0]['bloque_id']
        finally:
            connection.close()
        record, created = archive_table(self.database, block_id)
        self.assertTrue(created)
        verify_archive(record)

    def test_cancelled_delete_leaves_project_and_files_untouched(self):
        before = self.snapshot()
        with patch('builtins.input', side_effect=['1', '2', '', '0']) as reader, patch.object(project_manager, 'delete_project') as remove:
            result = project_manager.show_project_manager(self.database)
        self.assertIsNone(result)
        remove.assert_not_called()
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(any('ELIMINAR 1' in call.args[0] for call in reader.call_args_list))
        verify_archive(self.archive)

    def test_menu_deletes_only_after_exact_confirmation(self):
        with patch('builtins.input', side_effect=['1', '2', 'ELIMINAR 1']):
            result = project_manager.show_project_manager(self.database)
        self.assertEqual(result['accion'], 'eliminado')
        self.assertTrue(Path(result['respaldo']).is_dir())
        self.assertEqual(self.rows('SELECT project_id FROM Proyectos'), [(2,)])

    def test_main_exposes_manager_and_updates_active_project(self):
        replies = [{'accion': 'releido', 'ruta': str(self.project)}, {'accion': 'eliminado', 'ruta': str(self.project)}]
        with patch.object(initialize, 'DATABASE_PATH', self.database), patch.object(initialize, 'load_dataset_root', return_value=None), patch.object(
            initialize, 'show_project_manager', side_effect=replies
        ) as manager, patch('builtins.input', side_effect=['8', '8', '0']):
            initialize.main()
        self.assertEqual(manager.call_count, 2)
        self.assertIn('8. Administrar proyectos', self.output.getvalue())
        self.assertIn('Proyecto activo:', self.output.getvalue())


if __name__ == '__main__':
    unittest.main()
