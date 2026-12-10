"""Consulta de las tablas, aislamiento por proyecto y lectura sin escrituras."""

from contextlib import closing, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import initialize
from ia_integration import analysis, client, complementary
from services.structure_service import generate_for_paper
from storage.repository import open_database
from storage.project_repository import (get_project_record, list_project_records, project_related_tables,
                                        project_summary, project_table_info)
from ui import database_viewer, project_manager
from test_structure import source_payload
from verification_fixtures import with_logic


class ProjectBrowserTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name)
        self.database=self.root/'database.db'
        self.output=io.StringIO()
        output=redirect_stdout(self.output)
        output.__enter__(); self.addCleanup(output.__exit__,None,None,None)
        with patch.object(initialize,'DATABASE_PATH',self.database):
            initialize.initialize_database()
        for number,name in ((1,'Alpha'),(2,'Beta')):
            payload=source_payload(name)
            payload['datos']['paginas'][1]['tablas']=[{'tabla':1,'bbox':[20,500,220,560],
                'filas':[['ID','Value'],['001','12.50']]}]
            with closing(open_database(self.database)) as connection,connection:
                connection.execute('INSERT INTO Proyectos(nombre,ruta) VALUES (?,?)',(name,str(self.root/name)))
                connection.execute("INSERT INTO Papers(project_id,archivo,ruta,contenido) VALUES (?,'paper.pdf',?,?)",
                                   (number,str(self.root/name/'paper.pdf'),json.dumps(payload)))
                connection.execute("INSERT INTO Data(project_id,archivo,ruta,contenido) VALUES (?,'values.csv',?,?)",
                                   (number,str(self.root/name/'values.csv'),json.dumps({'rows':[['001','12.50']], 'long':'KEEP_ALL_'*120})))
                connection.execute("INSERT INTO Supplements(project_id,archivo,ruta,contenido) VALUES (?,'readme.txt',?,'Saved text')",
                                   (number,str(self.root/name/'readme.txt')))
            first,_=generate_for_paper(self.database,number)
            with closing(open_database(self.database)) as connection,connection:
                table=connection.execute("SELECT bloque_id FROM Bloques WHERE estructura_id=? AND tipo='tabla'",
                                         (first['estructura_id'],)).fetchone()[0]
                connection.execute('''INSERT INTO AnalisisSemanticos
                    (solicitud_id,estructura_id,proveedor,modelo,version_prompt,huella_entrada,estado,entrada_json)
                    VALUES (?,?,'gemini','gemini-test','1.2','fixture','completado','{}')''',
                    (uuid4().hex,first['estructura_id']))
                connection.execute('''INSERT INTO ExtraccionesTabla
                    (bloque_id,sha256_pdf,huella_indice,version_extractor,estado,datos_json)
                    VALUES (?,'fixture','fixture','fixture','extraida','{"filas":[["001","12.50"]]}')''',(table,))
                connection.execute('''INSERT INTO TablasArchivadas
                    (bloque_id,revision,metodo,huella_datos,datos_json) VALUES (?,1,'guardado','fixture','{"filas":[["001"]]}')''',(table,))
            if number==1:
                payload['sha256']='a'*64
                with closing(open_database(self.database)) as connection,connection:
                    connection.execute('UPDATE Papers SET contenido=? WHERE id=1',(json.dumps(payload),))
                generate_for_paper(self.database,number)
            context=analysis.prepare_context(self.database,number)
            with closing(open_database(self.database)) as connection:
                evidence=dict(connection.execute("SELECT bloque_id,texto FROM Bloques WHERE estructura_id=? AND texto<>'' ORDER BY orden LIMIT 1",
                                                 (context['estructura_id'],)).fetchone())
            response={'afirmaciones':[{'id':'A1','afirmacion':name+' principal claim. '+('Long statement. '*15),
                'fragmento_original':'source page one',
                'bloques_relacionados':[evidence['bloque_id']]}]}
            with patch.object(client,'check_configuration',return_value='not-real'),patch.object(
                    client,'configured_timeout',return_value=300),patch.object(client,'request_claims',return_value=(response,{})):
                analysis.run_analysis(self.database,number,model=client.DEFAULT_MODEL,progress=lambda message:None)
            with closing(open_database(self.database)) as connection:
                claim=connection.execute('SELECT afirmacion_id FROM Afirmaciones WHERE estructura_id=?',
                                         (context['estructura_id'],)).fetchone()[0]
            verified={'afirmacion_id':claim,'veredicto':'Verified','justificacion':'Fixture con cita literal.',
                'bloques_consultados':[evidence['bloque_id']],
                'evidencias':[{'bloque_id':evidence['bloque_id'],'fragmento_original':evidence['texto']}],
                'limitaciones':['Veredicto provisional de prueba.'],'informacion_faltante':[]}
            verified=with_logic(verified)
            with patch.object(client,'check_configuration',return_value='not-real'),patch.object(
                    client,'configured_timeout',return_value=300),patch.object(client,'request_claims',return_value=(verified,{})):
                analysis.run_verification(self.database,claim,model=client.DEFAULT_MODEL,progress=lambda message:None)
            scoped={'afirmaciones':[{'id':'A1','afirmacion':name+' scoped claim.',
                'fragmento_original':evidence['texto'],'bloques_relacionados':[evidence['bloque_id']]}]}
            with patch.object(client,'check_configuration',return_value='not-real'),patch.object(
                    client,'configured_timeout',return_value=300),patch.object(client,'request_claims',return_value=(scoped,{})):
                scoped_id,_=analysis.run_analysis(self.database,number,configuration={'selecciones':['manual'],
                    'bloques_manuales':[evidence['bloque_id']]},model=client.DEFAULT_MODEL,progress=lambda message:None)
            with closing(open_database(self.database)) as connection:
                additional=dict(connection.execute("SELECT bloque_id,texto FROM Bloques WHERE estructura_id=? AND bloque_id!=? AND texto<>'' ORDER BY orden DESC LIMIT 1",
                    (context['estructura_id'],evidence['bloque_id'])).fetchone())
            extra={'bloques':[{'bloque_id':additional['bloque_id'],'hallazgos':[{'id':'H1','tipo':'afirmacion',
                'contenido':name+' scoped claim.','fragmento_original':additional['texto']}]}]}
            with patch.object(client,'check_configuration',return_value='not-real'),patch.object(
                    client,'configured_timeout',return_value=300),patch.object(client,'request_claims',return_value=(extra,{})):
                complementary.run_pending(self.database,scoped_id,block_ids=[additional['bloque_id']],model=client.DEFAULT_MODEL,progress=lambda message:None)

    def test_catalog_covers_every_related_table_and_historical_versions(self):
        with closing(open_database(self.database,readonly=True)) as connection:
            catalog=project_related_tables(connection,1)
            counts={row['tabla']:row['cantidad'] for row in catalog}
            self.assertEqual(len(counts),22)
            self.assertTrue(all(count>0 for count in counts.values()))
            self.assertEqual(counts['EstructurasPaper'],2)
            self.assertEqual(counts,project_summary(connection,1)['registros'])
            self.assertEqual(project_summary(connection,2)['registros']['EstructurasPaper'],1)

    def test_all_record_scopes_exclude_other_projects_for_both_listing_and_direct_access(self):
        before=self.database.read_bytes()
        with closing(open_database(self.database,readonly=True)) as connection:
            for item in project_related_tables(connection,1):
                with self.subTest(table=item['tabla']):
                    records=list_project_records(connection,1,item['tabla'],limit=50)
                    self.assertTrue(records)
                    for record in records:
                        self.assertIsNone(get_project_record(connection,2,item['tabla'],rowid=record['_rowid']))
                    info=project_table_info(connection,item['tabla'])
                    keys=[column['name'] for column in sorted(info['columnas'],key=lambda column:column['pk']) if column['pk']]
                    full=get_project_record(connection,1,item['tabla'],rowid=records[0]['_rowid'])
                    self.assertEqual(get_project_record(connection,1,item['tabla'],key=[full[key] for key in keys]),full)
        self.assertEqual(self.database.read_bytes(),before)

    def test_listing_does_not_fetch_large_json_and_complete_record_keeps_zeros_and_full_text(self):
        with closing(open_database(self.database,readonly=True)) as connection:
            record=list_project_records(connection,1,'Data')[0]
            self.assertNotIn('contenido',record)
            full=get_project_record(connection,1,'Data',rowid=record['_rowid'])
            parsed=json.loads(full['contenido'])
            self.assertEqual(parsed['rows'][0],['001','12.50'])
            self.assertEqual(parsed['long'],'KEEP_ALL_'*120)
            preview=list_project_records(connection,1,'Afirmaciones')[0]
            self.assertEqual(len(preview['afirmacion']),120)
            self.assertTrue(preview['afirmacion'].endswith('...'))
            complete=get_project_record(connection,1,'Afirmaciones',rowid=preview['_rowid'])
            self.assertGreater(len(complete['afirmacion']),120)

    def test_unknown_tables_keys_and_bad_pagination_are_rejected_without_writes(self):
        before=self.database.read_bytes()
        with closing(open_database(self.database,readonly=True)) as connection:
            with self.assertRaises(ValueError):
                list_project_records(connection,1,'Papers; DROP TABLE Proyectos')
            for options in ({'offset':-1},{'limit':0},{'limit':51},{'offset':True}):
                with self.subTest(options=options),self.assertRaises(ValueError):
                    list_project_records(connection,1,'Bloques',**options)
            with self.assertRaises(ValueError):
                get_project_record(connection,1,'BloquesCandidatosAfirmacion',key=['missing second key'])
        self.assertEqual(self.database.read_bytes(),before)

    def test_option5_opens_related_tables_and_complete_fields_without_changing_database(self):
        with closing(open_database(self.database,readonly=True)) as connection:
            row=list_project_records(connection,1,'Afirmaciones')[0]
            record=get_project_record(connection,1,'Afirmaciones',rowid=row['_rowid'])
        field=str(list(record).index('fragmento_original')+1)
        before=self.database.read_bytes()
        with patch('builtins.input',side_effect=['1','t','Afirmaciones','1',field,'0','0','0','0']),patch.object(
                database_viewer,'_print_paginated',return_value=True) as display,patch.object(database_viewer,'pause_screen'):
            database_viewer.show_database(self.database)
        self.assertTrue(any(call.args[0]=='source page one' for call in display.call_args_list))
        self.assertIn('TABLAS RELACIONADAS DEL PROYECTO',self.output.getvalue())
        self.assertEqual(self.database.read_bytes(),before)

    def test_record_pagination_direct_id_and_foreign_record_rejection(self):
        with closing(open_database(self.database,readonly=True)) as connection:
            first=list_project_records(connection,1,'Bloques',limit=50)
            sixth=first[5]['_rowid']
            last=first[-1]['bloque_id']
            foreign=list_project_records(connection,2,'Bloques')[0]['bloque_id']
        before=self.database.read_bytes()
        with patch('builtins.input',side_effect=['n','1',f'ID{last}',f'ID {foreign}','0']),patch.object(
                database_viewer,'_show_project_record') as display,patch.object(database_viewer,'pause_screen'):
            database_viewer._show_project_table(self.database,1,'Bloques')
        self.assertEqual(display.call_count,2)
        self.assertEqual(display.call_args_list[0].args[3]['bloque_id'],sixth)
        self.assertEqual(display.call_args_list[1].args[3]['bloque_id'],last)
        self.assertIn('no existe dentro de este proyecto',self.output.getvalue())
        self.assertEqual(self.database.read_bytes(),before)

    def test_empty_tables_remain_visible_and_schema_shows_composite_relationships(self):
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("INSERT INTO Proyectos(nombre,ruta) VALUES ('Empty',?)",(str(self.root/'empty'),))
        with closing(open_database(self.database,readonly=True)) as connection:
            catalog=project_related_tables(connection,3)
        self.assertEqual(len(catalog),22)
        self.assertEqual(next(row['cantidad'] for row in catalog if row['tabla']=='Afirmaciones'),0)
        before=self.database.read_bytes()
        with patch('builtins.input',side_effect=['c','0']),patch.object(database_viewer,'_print_paginated',return_value=True) as display,patch.object(
                database_viewer,'pause_screen'):
            database_viewer._show_project_table(self.database,3,'BloquesCandidatosAfirmacion')
        self.assertIn('Afirmaciones',display.call_args.args[0])
        self.assertIn('estructura_id, bloque_id',display.call_args.args[0])
        self.assertIn('todavía no tiene registros',self.output.getvalue())
        self.assertEqual(self.database.read_bytes(),before)

    def test_project_management_shortcut_opens_the_same_project_browser(self):
        with patch('builtins.input',side_effect=['1','3','0']),patch.object(database_viewer,'show_project_tables') as display:
            project_manager.show_project_manager(self.database)
        display.assert_called_once_with(self.database,1)

    def test_field_formatting_keeps_complete_data_and_raw_mode_preserves_exact_json(self):
        original='{"rows":[["001","12.50",null]],"text":"'+'KEEP_ALL_'*120+'"}'
        self.assertEqual(json.loads(database_viewer._database_field_text(original)),json.loads(original))
        self.assertEqual(database_viewer._database_field_text(original,raw=True),original)
        duplicate='{"x":"first","x":"second"}'
        formatted=database_viewer._database_field_text(duplicate)
        self.assertIn('first',formatted)
        self.assertIn('second',formatted)

    def test_older_database_only_lists_existing_tables_without_automatically_migrating(self):
        older=self.root/'older.db'
        with closing(sqlite3.connect(self.database)) as source,closing(sqlite3.connect(older)) as destination:
            source.backup(destination)
        base={'Proyectos','Papers','Data','Supplements'}
        with closing(sqlite3.connect(older)) as connection,connection:
            tables=[row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            for name in tables:
                if name not in base:
                    connection.execute('DROP TABLE "'+name.replace('"','""')+'"')
        before=older.read_bytes()
        with closing(open_database(older,readonly=True)) as connection:
            self.assertEqual({item['tabla'] for item in project_related_tables(connection,1)},base)
        self.assertEqual(older.read_bytes(),before)


if __name__=='__main__':
    unittest.main()
