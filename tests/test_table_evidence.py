"""Matrices en fase 2: selección local, contrato lógico y trazabilidad sin llamadas reales."""

from contextlib import closing
from copy import deepcopy
import hashlib
import json
import unittest
from unittest.mock import patch

from ia_integration import analysis, client, table_evidence as tables
from services import review_report as reports, table_service
from storage.repository import open_database
from storage.table_repository import create_archive_record, save_table_extraction, table_context
import test_ia_phase2 as phase2_tests
from verification_fixtures import with_logic


class TableEvidenceTests(unittest.TestCase):
    setUp=phase2_tests.VerificationTests.setUp
    rows=phase2_tests.VerificationTests.rows
    run_fake=phase2_tests.VerificationTests.run_fake
    cannot_assess=phase2_tests.VerificationTests.cannot_assess

    def add_table(self, rows=None, title='Table 3. Genotype score prediction', *, structure=None, data=None):
        rows=rows if rows is not None else [[title,None,None],['Model','Without genotype score','With genotype score'],
            ['C statistic','0.900','0.901'],['P value',None,'0.49']]
        with closing(open_database(self.database)) as conn,conn:
            structure=structure or self.context['estructura_id']
            order=conn.execute('SELECT MAX(orden)+1 FROM Bloques WHERE estructura_id=?',(structure,)).fetchone()[0]
            return conn.execute('''INSERT INTO Bloques(estructura_id,clave,tipo,texto,pagina,bbox,orden,origen,datos,metadatos)
                VALUES (?,?,'tabla',?,2,'[20,80,500,400]',?,'tabla_guardada',?,'{}')''',
                (structure,f'T{order}',title,order,json.dumps(data if data is not None else {'filas':rows}))).lastrowid

    def claim(self, text='The genotype score changed the C statistic from 0.900 to 0.901.'):
        with closing(open_database(self.database)) as conn,conn:
            conn.execute('UPDATE Afirmaciones SET afirmacion=? WHERE afirmacion_id=?',(text,self.ids['A1']))

    def context_for_table(self):
        self.claim()
        identifier=self.add_table()
        context=analysis.prepare_verification_context(self.database,self.ids['A1'])
        return context,next(b for b in context['bloques'] if b['bloque_id']==identifier)

    def table_response(self, block, quote='F3C2 = "0.900"\nF3C3 = "0.901"'):
        response=deepcopy(self.response)
        response['bloques_consultados']=[block['bloque_id']]
        response['evidencias']=[{'bloque_id':block['bloque_id'],'fragmento_original':quote}]
        return with_logic(response)

    def archive(self, block_id, mutate=None):
        with closing(open_database(self.database)) as conn,conn:
            candidate=table_service._saved_candidate(conn,table_context(conn,block_id))
            if mutate:
                mutate(candidate)
            digest=hashlib.sha256(table_service._json(candidate).encode('utf-8')).hexdigest()
            archive_id,_=create_archive_record(conn,block_id,candidate,digest)
        return archive_id

    def indexed(self):
        identifier=self.add_table(data={'version_indice':1,'celdas':[], 'bbox':[20,80,500,400]})
        return identifier

    def extract(self, identifier, **options):
        with closing(open_database(self.database)) as conn,conn:
            save_table_extraction(conn,table_context(conn,identifier),**(options or {'data':{
                'filas':[['Variable','Result'],['Genotype score','0.901']],
                'bbox':[20,80,500,400],'extractor':'fixture'}}))

    def inventory(self, structure=None):
        with closing(open_database(self.database,readonly=True)) as conn:
            return tables.available_tables(conn,structure or self.context['estructura_id'])

    def test_selection_includes_full_matrix_with_headers_and_original_database_unchanged(self):
        self.claim(); identifier=self.add_table()
        before=self.database.read_bytes()
        with patch.object(client,'request_claims',side_effect=AssertionError('No IA')),patch(
                'pymupdf.open',side_effect=AssertionError('No PDF')):
            context=analysis.prepare_verification_context(self.database,self.ids['A1'])
        self.assertEqual(before,self.database.read_bytes())
        block=next(b for b in context['bloques'] if b['bloque_id']==identifier)
        self.assertEqual(block['origen'],'matriz_tabla_canonica')
        self.assertIn('F4C3 = "0.49"',block['texto'])
        self.assertEqual(block['tabla']['encabezados'][2]['texto'],'With genotype score')
        self.assertEqual(block['tabla']['filas_cuerpo'],[3,4])
        self.assertEqual(context['evidencia_tabular']['bloques_matriz'],[identifier])
        self.assertEqual(len({b['bloque_id'] for b in context['bloques']}),len(context['bloques']))

    def test_unrelated_matrix_does_not_change_text_context_or_cached_verdict(self):
        (run_id,_),_=self.run_fake()
        self.add_table([['Table 7. Weather'],['City','Temperature'],['Madrid',23]])
        current=analysis.prepare_verification_context(self.database,self.ids['A1'])
        self.assertEqual(current,self.context)
        (cached,created),send=self.run_fake()
        self.assertEqual(cached,run_id); self.assertFalse(created); send.assert_not_called()

    def test_explicit_table_candidate_replaces_raw_block_and_manual_rejection_excludes_matrix(self):
        identifier=self.add_table()
        with closing(open_database(self.database)) as conn,conn:
            conn.execute('INSERT INTO BloquesCandidatosAfirmacion(afirmacion_id,estructura_id,bloque_id) VALUES (?,?,?)',
                (self.ids['A1'],self.context['estructura_id'],identifier))
        context=analysis.prepare_verification_context(self.database,self.ids['A1'])
        selected=[b for b in context['bloques'] if b['bloque_id']==identifier]
        self.assertEqual(len(selected),1); self.assertIn('tabla',selected[0])
        with closing(open_database(self.database)) as conn,conn:
            conn.execute("UPDATE BloquesCandidatosAfirmacion SET pertinencia='no_pertinente' WHERE bloque_id=?",(identifier,))
        self.assertEqual(analysis.prepare_verification_context(self.database,self.ids['A1']),self.context)

    def test_table_reference_finds_matrix_even_without_shared_lexical_terms(self):
        self.claim('See Table 9.'); identifier=self.add_table(title='Table 9. Weather')
        context=analysis.prepare_verification_context(self.database,self.ids['A1'])
        self.assertIn(identifier,context['evidencia_tabular']['bloques_matriz'])

    def test_specific_decimal_results_rank_before_generic_title_matches(self):
        self.claim('Sex-adjusted odds ratio 1.12, confidence interval 1.07 to 1.17.')
        for i in range(4):
            self.add_table([['Odds ratio confidence interval sex adjusted','Value'],['Other',f'2.{i}0']])
        identifier=self.add_table([['Model','Without score','With score'],['Odds ratio',None,'1.12'],['95% CI',None,'1.07–1.17']])
        context=analysis.prepare_verification_context(self.database,self.ids['A1'])
        self.assertEqual(context['evidencia_tabular']['bloques_matriz'][0],identifier)

    def test_matrices_from_another_paper_or_structure_are_never_selected(self):
        from services.structure_service import generate_for_paper
        self.claim(); before=analysis.prepare_verification_context(self.database,self.ids['A1'])
        with closing(open_database(self.database)) as conn,conn:
            conn.execute("INSERT INTO Papers(project_id,archivo,ruta,contenido) SELECT project_id,'other.pdf',ruta,contenido FROM Papers WHERE id=1")
        generate_for_paper(self.database,2)
        other=self.rows('SELECT estructura_id FROM EstructurasPaper WHERE paper_id=2')[0]['estructura_id']
        self.add_table(structure=other)
        self.assertEqual(before,analysis.prepare_verification_context(self.database,self.ids['A1']))

    def test_selection_caps_matrices_and_keeps_each_independent(self):
        self.claim()
        identifiers=[self.add_table(title=f'Table {i}. Genotype score prediction') for i in range(1,6)]
        context=analysis.prepare_verification_context(self.database,self.ids['A1'])
        matrices=[b for b in context['bloques'] if b.get('tabla')]
        self.assertEqual(len(matrices),tables.MAX_TABLES)
        self.assertTrue({b['bloque_id'] for b in matrices}<set(identifiers))
        self.assertTrue(all(b['texto'].count('Matriz de tabla:')==1 for b in matrices))

    def test_newest_valid_archive_is_preferred_and_records_revision(self):
        identifier=self.add_table(); first=self.archive(identifier)
        second=self.archive(identifier,lambda c:c['ficha']['encabezados'].update(estado='revisado'))
        matrices,errors=self.inventory()
        self.assertFalse(errors)
        self.assertEqual(matrices[0]['tabla']['tabla_registro'],'TablasArchivadas')
        self.assertEqual(matrices[0]['tabla']['registro_id'],second)
        self.assertEqual(matrices[0]['tabla']['revision'],2)
        self.assertNotEqual(first,second)

    def test_wrong_archive_digest_source_and_malformed_payload_are_skipped(self):
        identifier=self.add_table(); original=self.archive(identifier)
        self.archive(identifier,lambda c:c.update(sha256_fuente='wrong source'))
        invalid=self.archive(identifier)
        with closing(open_database(self.database)) as conn,conn:
            conn.execute("UPDATE TablasArchivadas SET datos_json='[]' WHERE tabla_id=?",(invalid,))
        matrices,errors=self.inventory()
        self.assertFalse(errors); self.assertEqual(matrices[0]['tabla']['registro_id'],original)

    def test_reviewed_archive_does_not_replace_a_changed_matrix_in_the_same_block(self):
        identifier=self.add_table()
        archived=self.archive(identifier)
        with closing(open_database(self.database)) as conn,conn:
            conn.execute("UPDATE TablasArchivadas SET estado_revision='revisado' WHERE tabla_id=?",(archived,))
            conn.execute("UPDATE Bloques SET datos=json_set(datos,'$.filas[2][1]','999.5') WHERE bloque_id=?",(identifier,))
        matrices,errors=self.inventory()
        self.assertFalse(errors)
        self.assertIn('999.5',matrices[0]['texto'])
        self.assertEqual(matrices[0]['tabla']['estado_revision'],'pendiente')

    def test_second_pass_pending_error_and_stale_index_are_never_sent_as_matrices(self):
        identifier=self.indexed()
        matrices,errors=self.inventory(); self.assertEqual(matrices,[]); self.assertEqual(len(errors),1)
        self.extract(identifier,error='Unreadable')
        self.assertEqual(self.inventory()[0],[])
        self.extract(identifier)
        archive=self.archive(identifier)
        matrices,errors=self.inventory(); self.assertFalse(errors)
        self.assertEqual(matrices[0]['tabla']['registro_id'],archive)
        with closing(open_database(self.database)) as conn,conn:
            conn.execute("UPDATE Bloques SET datos=json_set(datos,'$.new_index',1) WHERE bloque_id=?",(identifier,))
        matrices,errors=self.inventory(); self.assertEqual(matrices,[]); self.assertEqual(len(errors),1)

    def test_second_pass_used_without_archiving_and_wrong_source_version_are_ignored(self):
        identifier=self.indexed(); self.extract(identifier)
        matrices,errors=self.inventory(); self.assertFalse(errors)
        self.assertEqual(matrices[0]['tabla']['tabla_registro'],'ExtraccionesTabla')
        for field in ('sha256_pdf','version_extractor'):
            with self.subTest(field=field),closing(open_database(self.database)) as conn,conn:
                previous=conn.execute(f'SELECT {field} FROM ExtraccionesTabla').fetchone()[0]
                conn.execute(f'UPDATE ExtraccionesTabla SET {field}=?',('stale',))
                self.assertEqual(tables.available_tables(conn,self.context['estructura_id'])[0],[])
                conn.execute(f'UPDATE ExtraccionesTabla SET {field}=?',(previous,))

    def test_matrix_preserves_zero_false_null_empty_strings_symbols_and_ragged_rows(self):
        matrix=[['Metric','Value','Other'],['Zero',0,False],['Null',None,''],['Unicode','β ± 0.01\n001'],['End',12.5]]
        self.add_table(matrix)
        block=self.inventory()[0][0]
        recovered={}
        for match in tables.CELL_LINE.finditer(block['texto']):
            recovered[int(match[1]),int(match[2])]=json.loads(match[3])
        self.assertEqual([[recovered[r,c] for c in range(1,len(row)+1)] for r,row in enumerate(matrix,1)],matrix)
        self.assertIs(recovered[2,3],False)
        self.assertNotIn((4,3),recovered)
        self.assertTrue(block['tabla']['incidencias'])

    def test_zero_and_false_are_valid_nonempty_body_values_including_first_column(self):
        self.claim('Numerical endpoint measured after treatment.')
        identifier=self.add_table([['Endpoint','Result'],[0,False]])
        block=self.inventory()[0][0]
        context={**self.context,'bloques':[block]}
        quote='F2C1 = 0\nF2C2 = false'
        citation=analysis.validate_verification(self.table_response(block,quote),context)[0]
        self.assertEqual(citation['tabla']['bloque_id'],identifier)
        self.assertIs(citation['celdas_fundamento'][1]['valor'],False)
        self.assertTrue(all(c['es_dato'] for c in citation['celdas_fundamento']))

    def test_valid_table_evidence_tracks_cell_coordinates_typed_values_and_row_labels(self):
        context,block=self.context_for_table()
        citations=analysis.validate_verification(self.table_response(block),context)
        citation=citations[0]
        self.assertEqual([(c['fila'],c['columna'],c['valor']) for c in citation['tabla']['celdas']],[(3,2,'0.900'),(3,3,'0.901')])
        self.assertEqual(citation['tabla']['celdas'][0]['etiqueta_fila'],'C statistic')
        self.assertTrue(all(c['es_dato'] for c in citation['celdas_fundamento']))

    def test_title_header_row_labels_and_empty_values_cannot_supply_probative_foundation(self):
        context,block=self.context_for_table()
        for quote in ['F1C1 = "Table 3. Genotype score prediction"','F2C2 = "Without genotype score"',
                      'F3C1 = "C statistic"','F4C2 = null']:
            with self.subTest(quote=quote),self.assertRaisesRegex(ValueError,'cuerpo de datos'):
                analysis.validate_verification(self.table_response(block,quote),context)

    def test_contextual_headers_are_permitted_but_partial_numeric_and_changed_values_rejected(self):
        context,block=self.context_for_table()
        response=self.table_response(block,'F2C2 = "Without genotype score"')
        response['veredicto']='Cannot be assessed'
        response=with_logic(response)
        response['evidencias'][0]['clasificacion']='Contextual'
        self.assertEqual(analysis.validate_verification(response,context)[0]['clasificacion'],'Contextual')
        for quote in ['0.901','F3C3 = "0.90','F3C3 = "0.902"']:
            with self.subTest(quote=quote),self.assertRaises(ValueError):
                analysis.validate_verification(self.table_response(block,quote),context)

    def sparse_response(self, block):
        response=self.table_response(block,'F2C2 = "Without genotype score"\nF3C2 = "0.900"\nF3C3 = "0.901"\nF4C3 = "0.49"')
        response['evidencias'][0]['fundamento_adicional']='F3C2 = "0.900"\nF3C3 = "0.901"'
        return response

    def test_sparse_citation_matches_individual_cells_without_using_intermediate_context(self):
        context,block=self.context_for_table()
        response=self.sparse_response(block)
        citation=analysis.validate_verification(response,context)[0]
        self.assertEqual(citation['localizacion'],'celdas_tabulares_no_contiguas')
        info=citation['tabla']
        self.assertEqual([(c['fila'],c['columna']) for c in info['celdas']],[(2,2),(3,2),(3,3),(4,3)])
        self.assertEqual(len(info['tramos']),3)
        self.assertTrue(info['intervalo_incluye_celdas_no_citadas'])
        self.assertEqual(block['texto'][citation['inicio_caracter']:citation['fin_caracter']],citation['fragmento_original'])
        for part in info['tramos']:
            self.assertEqual(block['texto'][part['inicio_caracter']:part['fin_caracter']],part['fragmento_original'])
        self.assertIn('F3C1',citation['fragmento_original'])
        self.assertNotIn('F3C1','\n'.join(p['fragmento_original'] for p in info['tramos']))
        self.assertEqual(citation['fragmento_recibido'],response['evidencias'][0]['fragmento_original'])

    def test_sparse_foundation_preserves_each_source_span_and_only_selected_cells(self):
        context,block=self.context_for_table(); response=self.sparse_response(block)
        response['evidencias'][0]['fundamento_adicional']='F3C2 = "0.900"\nF4C3 = "0.49"'
        citation=analysis.validate_verification(response,context)[0]
        self.assertEqual([(c['fila'],c['columna']) for c in citation['celdas_fundamento']],[(3,2),(4,3)])
        self.assertEqual(citation['localizacion_fundamento'],'celdas_tabulares_no_contiguas')
        self.assertEqual(len(citation['tramos_fundamento']),2)
        self.assertEqual(citation['fundamento_adicional'],response['evidencias'][0]['fundamento_adicional'])

    def test_foundation_cannot_borrow_an_omitted_cell_inside_citation_bounding_interval(self):
        context,block=self.context_for_table()
        response=self.table_response(block,'F3C1 = "C statistic"\nF4C3 = "0.49"')
        response['evidencias'][0]['fundamento_adicional']='F3C2 = "0.900"'
        with self.assertRaisesRegex(ValueError,'celdas no incluidas'):
            analysis.validate_verification(response,context)

    def test_sparse_restatements_exclude_only_their_actual_cells_from_foundation(self):
        context,block=self.context_for_table(); response=self.sparse_response(block)
        restatement=deepcopy(response['evidencias'][0])
        restatement.update(fragmento_original='F3C1 = "C statistic"\nF4C1 = "P value"',
            fundamento_adicional='',clasificacion='Restatement',suficiencia='Insuficiente')
        response['evidencias'].insert(0,restatement)
        analysis.validate_verification(response,context)
        restatement['fragmento_original']='F3C2 = "0.900"\nF4C1 = "P value"'
        with self.assertRaisesRegex(ValueError,'circular'):
            analysis.validate_verification(response,context)

    def test_sparse_reformulations_cannot_overlap_selected_foundation_cells(self):
        context,block=self.context_for_table(); response=self.sparse_response(block)
        response['evaluacion_logica']['reformulaciones']=[{'bloque_id':block['bloque_id'],
            'fragmento_original':'F3C1 = "C statistic"\nF4C1 = "P value"'}]
        analysis.validate_verification(response,context)
        response['evaluacion_logica']['reformulaciones'][0]['fragmento_original']='F3C2 = "0.900"\nF4C1 = "P value"'
        with self.assertRaisesRegex(ValueError,'circular'):
            analysis.validate_verification(response,context)

    def test_coordinate_matching_rejects_changed_values_types_symbols_duplicates_order_and_unknown_cells(self):
        context,block=self.context_for_table()
        wrong=['F3C2 = "0.90"\nF4C3 = "0.49"','F3C2 = 0.900\nF4C3 = "0.49"',
            'F3C2 = "0.900"\nF3C2 = "0.900"','F4C3 = "0.49"\nF3C2 = "0.900"',
            'F3C2 = "0.900"\nF99C1 = null','F3C2 = "0.900"\n...\nF4C3 = "0.49"',
            'F3C2 = "0.900 "\nF4C3 = "0.49"']
        for quote in wrong:
            with self.subTest(quote=quote),self.assertRaises(ValueError):
                analysis.validate_verification(self.table_response(block,quote),context)
        copy=deepcopy(block); copy['texto']=copy['texto'].replace('0.901','β±0.901')
        with self.assertRaisesRegex(ValueError,'valor citado'):
            tables.locate_quote(copy,'F3C3 = "β+0.901"')

    def test_layout_spaces_outside_cell_value_can_differ_without_changing_its_value(self):
        context,block=self.context_for_table()
        response=self.table_response(block,' F3C2\t=\t"0.900"  \n\n F3C3 = "0.901" ')
        citation=analysis.validate_verification(response,context)[0]
        self.assertEqual(citation['localizacion'],'coordenadas_tabulares')
        self.assertEqual(citation['tabla']['celdas'][0]['valor'],'0.900')

    def test_saved_sparse_response_revalidates_without_api_new_pass_or_duplicate_usage(self):
        context,block=self.context_for_table(); response=self.sparse_response(block)
        with patch.object(tables,'locate_quote',side_effect=ValueError('Legacy contiguous citation error')):
            with self.assertRaises(ValueError):
                self.run_fake(response=response)
        before=analysis.verification_history(self.database,self.ids['A1'])[0]
        with patch.object(client,'request_claims',side_effect=AssertionError('No IA')),patch.object(
                client,'count_tokens',side_effect=AssertionError('No token request')):
            analysis.revalidate_verification(self.database,before['verificacion_id'],self.ids['A1'])
        after=analysis.verification_history(self.database,self.ids['A1'])[0]
        for field in ('verificacion_id','solicitud_id','pasada','entrada_json','respuesta_json','creado_en','finalizado_en'):
            self.assertEqual(before[field],after[field])
        self.assertEqual(after['estado'],'completado')
        self.assertEqual(analysis._account_for_run(after)['tokens']['total'],1150)
        metadata=json.loads(after['metadatos_json'])
        self.assertEqual(metadata['revalidaciones_locales'][0]['error_anterior'],before['error'])
        self.assertEqual(metadata['uso'],json.loads(before['metadatos_json'])['uso'])
        self.assertEqual(len(metadata['validacion_citas']['localizaciones'][0]['tabla']['celdas']),4)
        (_,created),send=self.run_fake(response=response)
        self.assertFalse(created); send.assert_not_called()
        report=reports.build_dossier(self.database,1)
        citation=report['afirmaciones'][0]['evidencias']['favorables'][0]
        self.assertEqual(len(citation['tabla']['tramos']),3)
        self.assertEqual(report['afirmaciones'][0]['historial'][0]['alertas_trazabilidad'],[])
        html=reports._citations_html([citation])
        self.assertIn('celdas no contiguas',html)
        self.assertNotIn('F3C1',html)
        self.assertIn('celdas no contiguas',analysis._verification_text(self.database,after['verificacion_id'],self.ids['A1']))

    def test_local_revalidation_of_sparse_quote_still_requires_unchanged_source_context(self):
        _,block=self.context_for_table(); response=self.sparse_response(block)
        with patch.object(tables,'locate_quote',side_effect=ValueError('Legacy contiguous citation error')),self.assertRaises(ValueError):
            self.run_fake(response=response)
        before=analysis.verification_history(self.database,self.ids['A1'])[0]
        with closing(open_database(self.database)) as conn,conn:
            conn.execute("UPDATE Bloques SET datos=json_set(datos,'$.filas[3][2]','0.50') WHERE bloque_id=?",(block['bloque_id'],))
        with self.assertRaisesRegex(ValueError,'cambiaron'):
            analysis.revalidate_verification(self.database,before['verificacion_id'],self.ids['A1'])
        self.assertEqual(before,analysis.verification_history(self.database,self.ids['A1'])[0])

    def test_original_raw_text_offsets_do_not_hide_independent_cells_but_reformulations_do(self):
        context,block=self.context_for_table()
        response=self.table_response(block)
        context['origen_fragmento'].update(bloque_id=block['bloque_id'],inicio_caracter=0,fin_caracter=10000)
        analysis.validate_verification(response,context)
        response['evaluacion_logica']['reformulaciones']=[{'bloque_id':block['bloque_id'],
            'fragmento_original':response['evidencias'][0]['fragmento_original']}]
        with self.assertRaisesRegex(ValueError,'circular'):
            analysis.validate_verification(response,context)

    def test_new_matrix_changes_context_only_for_relevant_claim_and_preserves_history(self):
        self.claim(); first=analysis.prepare_verification_context(self.database,self.ids['A1'])
        self.run_fake(response=self.cannot_assess())
        self.add_table()
        current=analysis.prepare_verification_context(self.database,self.ids['A1'])
        self.assertNotEqual(analysis.verification_fingerprint(first),analysis.verification_fingerprint(current))
        self.assertEqual(len(analysis.verification_history(self.database,self.ids['A1'])),1)
        self.assertNotIn(self.ids['A1'],analysis.verification_coverage(self.database,self.analysis_id)['ultimas'])
        self.assertNotIn('evidencia_tabular',analysis.prepare_verification_context(self.database,self.ids['A2']))

    def test_single_request_saves_matrix_snapshot_citation_metadata_usage_and_report(self):
        context,block=self.context_for_table(); response=self.table_response(block)
        (run_id,created),send=self.run_fake(response=response)
        self.assertTrue(created); send.assert_called_once()
        self.assertEqual(send.call_args.args[0],context)
        run=analysis.verification_history(self.database,self.ids['A1'])[0]
        self.assertEqual(json.loads(run['respuesta_json']),response)
        self.assertEqual(json.loads(run['entrada_json']),context)
        self.assertEqual(analysis._account_for_run(run)['tokens']['total'],1150)
        meta=json.loads(run['metadatos_json'])['validacion_citas']['localizaciones'][0]
        self.assertEqual(meta['tabla']['bloque_id'],block['bloque_id'])
        self.assertEqual(len(meta['celdas_fundamento']),2)
        self.assertFalse(self.rows('PRAGMA foreign_key_check'))
        view=analysis._verification_text(self.database,run_id,self.ids['A1'])
        self.assertIn('F3C2',view); self.assertIn('matriz canónica',view)
        self.assertIn('Matriz de tabla:',analysis._verification_blocks_text(context))
        report=reports.build_dossier(self.database,1)
        citation=report['afirmaciones'][0]['evidencias']['favorables'][0]
        self.assertEqual(citation['tabla']['celdas'][1]['valor'],'0.901')
        self.assertIn('matriz canónica',citation['ubicacion']['referencia_offsets'])
        self.assertIn('Celda fuente',reports.render_html(report)); self.assertIn('F3C3',reports.render_html(report))
        self.assertEqual(report['afirmaciones'][0]['historial'][0]['alertas_trazabilidad'],[])

    def test_changed_matrix_in_flight_cancels_save_and_keeps_paid_response_for_audit(self):
        context,block=self.context_for_table(); response=self.table_response(block)
        def changed(*args):
            with closing(open_database(self.database)) as conn,conn:
                conn.execute("UPDATE Bloques SET datos=json_set(datos,'$.filas[2][2]','0.902') WHERE bloque_id=?",(block['bloque_id'],))
            return response,{'uso':{'totalTokenCount':1150}}
        with patch.object(client,'request_claims',side_effect=changed),self.assertRaisesRegex(ValueError,'cambiaron'):
            analysis.run_verification(self.database,self.ids['A1'],progress=lambda m:None)
        run=analysis.verification_history(self.database,self.ids['A1'])[0]
        self.assertEqual(run['estado'],'error'); self.assertEqual(json.loads(run['respuesta_json']),response)
        self.assertFalse(self.rows('SELECT * FROM CitasVerificacion'))

    def test_changed_archive_revision_invalidates_cache_without_changing_global_text_protocol(self):
        context,block=self.context_for_table()
        self.run_fake(response=self.table_response(block))
        self.archive(block['bloque_id'])
        self.assertNotEqual(context,analysis.prepare_verification_context(self.database,self.ids['A1']))
        self.assertNotIn(self.ids['A1'],analysis.verification_coverage(self.database,self.analysis_id)['ultimas'])

    def test_invalid_matrix_is_reported_unavailable_without_crashing_other_tables(self):
        self.add_table(data={'filas':[['Model'],[{}]]}); good=self.add_table()
        matrices,errors=self.inventory()
        self.assertEqual([b['bloque_id'] for b in matrices],[good]); self.assertEqual(len(errors),1)


if __name__=='__main__':
    unittest.main()
