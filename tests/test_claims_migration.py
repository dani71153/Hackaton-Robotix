"""Consolidación respaldada de afirmaciones y conservación de resultados pagados."""

from contextlib import closing, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import initialize
from ia_integration import analysis, client
from services.project_service import delete_project
from services.structure_service import generate_for_paper
from storage.project_repository import project_related_tables
from storage.repository import open_database
from test_structure import source_payload


class ClaimsMigrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = self.root / 'database.db'
        with redirect_stdout(io.StringIO()), patch.object(initialize, 'DATABASE_PATH', self.database):
            initialize.initialize_database()
        with closing(open_database(self.database)) as connection, connection:
            connection.execute("INSERT INTO Proyectos(nombre,ruta) VALUES ('Project',?)", (str(self.root),))
            connection.execute("INSERT INTO Papers(project_id,archivo,ruta,contenido) VALUES (1,'paper.pdf',?,?)",
                               (str(self.root/'paper.pdf'), json.dumps(source_payload())))
        generate_for_paper(self.database, 1)
        self.context = analysis.prepare_context(self.database, 1)
        self.structure = self.context['estructura_id']
        with closing(self.raw()) as connection, connection:
            self.block = dict(connection.execute("SELECT * FROM Bloques WHERE texto<>'' LIMIT 1").fetchone())
            connection.execute('DROP TABLE BloquesCandidatosAfirmacion')
            connection.execute('DROP TABLE Afirmaciones')
            connection.execute('''CREATE TABLE Afirmaciones (
                afirmacion_id INTEGER PRIMARY KEY, analisis_id INTEGER, estructura_id INTEGER,
                numero INTEGER, enunciado TEXT, tipo TEXT, condiciones TEXT,
                estado_revision TEXT, titulo TEXT, evidencia TEXT,
                UNIQUE(afirmacion_id,estructura_id), FOREIGN KEY(analisis_id,estructura_id)
                    REFERENCES AnalisisSemanticos(analisis_id,estructura_id))''')
            connection.execute('''CREATE TABLE FuentesAfirmacion (
                fuente_id INTEGER PRIMARY KEY, afirmacion_id INTEGER, estructura_id INTEGER, bloque_id INTEGER,
                tipo TEXT, cita_literal TEXT, inicio_caracter INTEGER, fin_caracter INTEGER,
                extraccion_id INTEGER, fila INTEGER, columna INTEGER, valor_json TEXT,
                FOREIGN KEY(afirmacion_id,estructura_id) REFERENCES Afirmaciones(afirmacion_id,estructura_id),
                FOREIGN KEY(estructura_id,bloque_id) REFERENCES Bloques(estructura_id,bloque_id))''')
            connection.execute('''CREATE TABLE AfirmacionesIniciales (
                afirmacion_id TEXT PRIMARY KEY NOT NULL, analisis_id INTEGER, estructura_id INTEGER,
                id_respuesta TEXT, numero INTEGER, afirmacion TEXT, fragmento_original TEXT,
                inicio_caracter INTEGER, fin_caracter INTEGER, utilidad TEXT,
                UNIQUE(afirmacion_id,estructura_id), FOREIGN KEY(analisis_id,estructura_id)
                    REFERENCES AnalisisSemanticos(analisis_id,estructura_id))''')
            connection.execute(analysis.CANDIDATES_SQL.format(table='BloquesCandidatosAfirmacion', parent='AfirmacionesIniciales'))
            for identifier, context in ((1, {}), (2, self.context)):
                connection.execute('''INSERT INTO AnalisisSemanticos
                    (analisis_id,solicitud_id,estructura_id,proveedor,modelo,version_prompt,huella_entrada,
                     estado,entrada_json,respuesta_json,metadatos_json)
                    VALUES (?,?,?,'gemini',?,?,?,'completado',?,? ,?)''',
                    (identifier, 'ticket'+str(identifier), self.structure, client.DEFAULT_MODEL,
                     analysis.PROMPT_VERSION, analysis.input_fingerprint(context), json.dumps(context),
                     json.dumps({'afirmaciones': [], 'original': 'conservar β 001'}),
                     json.dumps({'uso': {'totalTokenCount': 1200}, 'custom': 'unchanged'})))
            connection.execute("INSERT INTO Afirmaciones VALUES (42,1,?,1,'Historical claim','conclusion',?,'revisado','Title','Evidence')",
                               (self.structure, 'Sample β 001'))
            connection.execute("INSERT INTO FuentesAfirmacion VALUES (57,42,?,?,'texto',?,0,?,NULL,NULL,NULL,NULL)",
                               (self.structure, self.block['bloque_id'], self.block['texto'], len(self.block['texto'])))
            # An archived cell source keeps types and indices, without being converted to a phase-1 candidate.
            connection.execute("INSERT INTO FuentesAfirmacion VALUES (58,42,?,?,'celda_tabla',NULL,NULL,NULL,NULL,3,2,?)",
                               (self.structure, self.block['bloque_id'], json.dumps('001')))
            fragment = self.context['primera_pagina']['texto']
            connection.execute("INSERT INTO AfirmacionesIniciales VALUES (?,2,?,'A1',1,'Current claim',?,0,?,'util')",
                               ('a'*32, self.structure, fragment, len(fragment)))
            connection.execute('INSERT INTO BloquesCandidatosAfirmacion VALUES (?,?,?,?)',
                               ('a'*32, self.structure, self.block['bloque_id'], 'pertinente'))
        self.before = self.snapshot()

    def raw(self):
        connection = sqlite3.connect(self.database)
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys=ON')
        return connection

    def snapshot(self):
        with closing(self.raw()) as connection:
            return {table: [dict(row) for row in connection.execute(f'SELECT * FROM "{table}" ORDER BY rowid')]
                    for table, in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def migrate(self):
        with patch.object(client, 'urlopen') as network, closing(open_database(self.database)) as connection:
            self.assertFalse(connection.execute('PRAGMA foreign_key_check').fetchall())
            self.assertEqual(connection.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
        network.assert_not_called()

    def test_mixed_schema_preserves_ids_quotes_reviews_candidates_snapshots_and_usage(self):
        self.migrate()
        after = self.snapshot()
        self.assertEqual(len(after), 22)
        self.assertNotIn('AfirmacionesIniciales', after)
        self.assertNotIn('FuentesAfirmacion', after)
        for name, records in self.before.items():
            if name not in ('Afirmaciones','AfirmacionesIniciales','FuentesAfirmacion'):
                self.assertEqual(after[name], records, name)
        current = next(row for row in after['Afirmaciones'] if row['formato']=='fase1')
        self.assertEqual({key: current[key] for key in self.before['AfirmacionesIniciales'][0]}, self.before['AfirmacionesIniciales'][0])
        historic = next(row for row in after['Afirmaciones'] if row['formato']=='historico')
        self.assertIsNone(historic['fragmento_original'])
        self.assertEqual(json.loads(historic['datos_historicos']),
                         {'afirmacion': self.before['Afirmaciones'][0], 'fuentes': self.before['FuentesAfirmacion']})
        self.assertEqual([run['afirmaciones'] for run in analysis.list_analyses(self.database,1)], [1,1])
        with closing(self.raw()) as connection:
            self.assertEqual(len(project_related_tables(connection,1)), 22)

    def test_backup_contains_the_complete_previous_schema(self):
        self.migrate()
        backups = list(self.root.glob('backups/claims_schema_*/database.db'))
        self.assertEqual(len(backups), 1)
        with closing(sqlite3.connect(backups[0])) as connection:
            connection.row_factory = sqlite3.Row
            for name, records in self.before.items():
                self.assertEqual([dict(row) for row in connection.execute(f'SELECT * FROM "{name}" ORDER BY rowid')], records)

    def test_reopening_is_idempotent_and_cached_phase1_requires_no_key_or_generation(self):
        self.migrate()
        before = self.snapshot()
        with patch.object(client,'request_claims') as send, patch.dict('os.environ', {'GEMINI_API_KEY': ''}):
            self.assertEqual(analysis.run_analysis(self.database,1,progress=lambda message:None), (2,False))
        send.assert_not_called()
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(len(list(self.root.glob('backups/claims_schema_*'))), 1)

    def test_backup_failure_leaves_every_original_table_and_row_untouched(self):
        with patch.object(Path,'write_text',side_effect=OSError('Backup unavailable')):
            with self.assertRaises(OSError):
                with closing(open_database(self.database)):
                    pass
        self.assertEqual(self.snapshot(), self.before)

    def test_copy_failure_rolls_back_schema_and_data(self):
        consolidate = analysis._consolidate_claims
        def fail_after_copy(connection, available):
            consolidate(connection, available)
            raise RuntimeError('Simulated failure after rename')
        with patch.object(analysis,'_consolidate_claims',side_effect=fail_after_copy):
            with self.assertRaises(RuntimeError):
                with closing(open_database(self.database)):
                    pass
        self.assertEqual(self.snapshot(), self.before)

    def test_legacy_reader_uses_archived_quotes_and_phase1_reader_uses_canonical_rows(self):
        self.migrate()
        view = analysis._analysis_text(self.database,1)
        self.assertIn('Historical claim', view)
        self.assertIn('Title', view)
        self.assertIn('celda', view.lower())
        self.assertIn('Current claim', analysis._analysis_text(self.database,2))
        with self.assertRaises(ValueError):
            analysis.review_initial_claim(self.database,1,'H42',usefulness='util')

    def test_history_deletion_keeps_other_run_and_backs_up_archived_sources(self):
        self.migrate()
        before = self.snapshot()
        result = analysis.delete_analyses(self.database,1,1)
        after = self.snapshot()
        self.assertEqual([row['analisis_id'] for row in after['AnalisisSemanticos']], [2])
        self.assertEqual(after['BloquesCandidatosAfirmacion'], before['BloquesCandidatosAfirmacion'])
        with closing(sqlite3.connect(Path(result['respaldo'])/'database.db')) as connection:
            archived = json.loads(connection.execute("SELECT datos_historicos FROM Afirmaciones WHERE formato='historico'").fetchone()[0])
            self.assertEqual(archived['fuentes'], self.before['FuentesAfirmacion'])

    def test_project_deletion_removes_canonical_dependencies_and_preserves_them_in_backup(self):
        self.migrate()
        result = delete_project(self.database,1)
        after = self.snapshot()
        self.assertTrue(all(not rows for rows in after.values()))
        with closing(sqlite3.connect(Path(result['respaldo'])/'database.db')) as connection:
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM Afirmaciones').fetchone()[0], 2)
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM BloquesCandidatosAfirmacion').fetchone()[0], 1)

    def test_early_schema_without_title_or_source_type_is_preserved(self):
        with closing(self.raw()) as connection, connection:
            connection.execute('ALTER TABLE Afirmaciones DROP COLUMN titulo')
            connection.execute('ALTER TABLE Afirmaciones DROP COLUMN evidencia')
            connection.execute('ALTER TABLE FuentesAfirmacion DROP COLUMN tipo')
        self.before = self.snapshot()
        self.migrate()
        historic = next(row for row in self.snapshot()['Afirmaciones'] if row['formato']=='historico')
        self.assertEqual(json.loads(historic['datos_historicos']),
                         {'afirmacion': self.before['Afirmaciones'][0], 'fuentes': self.before['FuentesAfirmacion']})

    def test_migration_accepts_a_plain_sqlite_connection_without_row_factory(self):
        with closing(sqlite3.connect(self.database)) as connection:
            connection.execute('PRAGMA foreign_keys=ON')
            analysis.ensure_ai_schema(connection)
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM Afirmaciones').fetchone()[0],2)
            self.assertFalse(connection.execute('PRAGMA foreign_key_check').fetchall())
        self.assertEqual(self.snapshot()['AnalisisSemanticos'],self.before['AnalisisSemanticos'])


if __name__=='__main__':
    unittest.main()
