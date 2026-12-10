"""Autorreferencia, reformulación, fundamento independiente y veredictos consistentes."""

from contextlib import closing
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from ia_integration import analysis,client,logical_verification as logical
from services.review_report import build_dossier
from storage.repository import open_database
from verification_fixtures import with_logic
import test_ia_phase2 as phase2_tests


class LogicalVerificationTests(unittest.TestCase):
    def setUp(self):
        self.original='Treatment X lowers systolic pressure.'
        self.support='A randomized comparison measured a 10 mmHg fall with X and 2 mmHg with placebo.'
        self.paraphrase='Patients given X had lower systolic blood pressure.'
        self.contradiction='A blinded comparison measured identical systolic pressure with X and placebo.'
        self.context={'afirmacion_id':'claim-1','afirmacion':'El tratamiento X reduce la presión sistólica.',
            'fragmento_original':self.original,
            'origen_fragmento':{'bloque_id':1,'inicio_caracter':0,'fin_caracter':len(self.original)},
            'fuentes_originales':[{'bloque_id':1,'fragmento_original':self.original,'inicio_caracter':0,'fin_caracter':len(self.original)}],
            'bloques':[{'bloque_id':1,'texto':self.original+' '+self.support},
                       {'bloque_id':2,'texto':self.original},
                       {'bloque_id':3,'texto':self.paraphrase},
                       {'bloque_id':4,'texto':self.contradiction}]}
        self.response=with_logic({'afirmacion_id':'claim-1','veredicto':'Verified','justificacion':'El contraste aleatorizado fundamenta el efecto.',
            'bloques_consultados':[1],'evidencias':[{'bloque_id':1,'fragmento_original':self.context['bloques'][0]['texto']}],
            'limitaciones':[],'informacion_faltante':[]})
        self.response['evidencias'][0]['fundamento_adicional']=self.support

    def validate(self,response=None):
        return analysis.validate_verification(response or self.response,self.context)

    def test_same_original_block_is_allowed_with_a_distinct_literal_foundation(self):
        citations=self.validate()
        self.assertEqual(citations[0]['clasificacion'],'Supporting')
        self.assertEqual(citations[0]['fundamento_adicional'],self.support)
        self.assertGreaterEqual(citations[0]['inicio_fundamento'],len(self.original))
        self.assertEqual(citations[0]['fin_fundamento'],len(self.context['bloques'][0]['texto']))

    def test_repeating_original_claim_in_same_or_other_block_cannot_support_it(self):
        for identifier in (1,2):
            response=deepcopy(self.response)
            response['bloques_consultados']=[identifier]
            response['evidencias'][0].update(bloque_id=identifier,fragmento_original=self.original,fundamento_adicional=self.original)
            with self.subTest(block=identifier),self.assertRaisesRegex(ValueError,'circular'):
                self.validate(response)

    def test_substring_of_original_is_not_a_new_foundation(self):
        response=deepcopy(self.response)
        response['evidencias'][0]['fundamento_adicional']='lowers systolic pressure.'
        with self.assertRaisesRegex(ValueError,'circular'):
            self.validate(response)

    def test_literal_repetition_is_detected_despite_case_and_linebreaks(self):
        response=deepcopy(self.response)
        self.context['bloques'][1]['texto']='TREATMENT X lowers\n systolic pressure.'
        response['bloques_consultados']=[2]
        response['evidencias'][0].update(bloque_id=2,fragmento_original=self.context['bloques'][1]['texto'],
            fundamento_adicional=self.context['bloques'][1]['texto'])
        with self.assertRaisesRegex(ValueError,'circular'):
            self.validate(response)

    def test_paraphrase_declared_in_reformulations_cannot_be_used_as_foundation(self):
        response=deepcopy(self.response)
        response['bloques_consultados']=[3]
        response['evidencias'][0].update(bloque_id=3,fragmento_original=self.paraphrase,fundamento_adicional=self.paraphrase)
        response['evaluacion_logica']['reformulaciones']=[{'bloque_id':3,'fragmento_original':self.paraphrase}]
        with self.assertRaisesRegex(ValueError,'circular'):
            self.validate(response)

    def test_restatement_is_valid_for_inconclusive_result_but_not_verified(self):
        response=with_logic({'afirmacion_id':'claim-1','veredicto':'Cannot be assessed','justificacion':'Solo repite el enunciado.',
            'bloques_consultados':[3],'evidencias':[{'bloque_id':3,'fragmento_original':self.paraphrase}],
            'limitaciones':['Falta respaldo independiente.'],'informacion_faltante':[]})
        response['evidencias'][0]['clasificacion']='Restatement'
        self.assertEqual(self.validate(response)[0]['clasificacion'],'Restatement')
        response['veredicto']='Verified'
        with self.assertRaises(ValueError):
            self.validate(response)

    def test_contextual_and_insufficient_citations_do_not_allow_conclusive_verdict(self):
        for role in ('Restatement','Contextual','Insufficient'):
            response=deepcopy(self.response)
            response['evidencias'][0].update(clasificacion=role,fundamento_adicional='')
            with self.subTest(role=role),self.assertRaises(ValueError):
                self.validate(response)

    def test_foundation_outside_citation_or_invented_text_is_rejected(self):
        for quote in (self.original,'Invented external data.'):
            response=deepcopy(self.response)
            if quote==self.original:
                response['evidencias'][0]['fragmento_original']=self.original
            else:
                response['evidencias'][0]['fundamento_adicional']=quote
            with self.subTest(quote=quote),self.assertRaises(ValueError):
                self.validate(response)

    def test_partial_support_or_mismatched_conditions_cannot_be_verified(self):
        for key,value in [('suficiencia','Parcial'),('pertinencia','Parcial'),('pertinencia','No corresponde')]:
            response=deepcopy(self.response); response['evaluacion_logica'][key]=value
            with self.subTest(key=key,value=value),self.assertRaises(ValueError):
                self.validate(response)

    def test_partial_support_is_allowed_as_cannot_be_assessed(self):
        response=deepcopy(self.response)
        response.update(veredicto='Cannot be assessed',limitaciones=['El respaldo cubre solo parte del alcance.'])
        response['evaluacion_logica']['suficiencia']='Parcial'
        response['evidencias'][0]['suficiencia']='Parcial'
        self.assertEqual(self.validate(response)[0]['clasificacion'],'Supporting')

    def test_boolean_circularity_result_requires_additional_evidence_and_explanation(self):
        for value in (False,'true',1,None):
            response=deepcopy(self.response)
            response['evaluacion_logica']['prueba_circularidad']['superada']=value
            with self.subTest(value=value),self.assertRaises(ValueError):
                self.validate(response)
        response=deepcopy(self.response)
        response['evaluacion_logica']['prueba_circularidad']['conclusion_sin_afirmacion']=' '
        with self.assertRaises(ValueError):
            self.validate(response)

    def test_incompatible_evidence_supports_contradicted_only_with_matching_class(self):
        response=with_logic({'afirmacion_id':'claim-1','veredicto':'Contradicted','justificacion':'El resultado es incompatible.',
            'bloques_consultados':[4],'evidencias':[{'bloque_id':4,'fragmento_original':self.contradiction}],
            'limitaciones':[],'informacion_faltante':[]})
        self.assertEqual(self.validate(response)[0]['clasificacion'],'Contradicting')
        response['evidencias'][0]['clasificacion']='Supporting'
        with self.assertRaises(ValueError):
            self.validate(response)

    def test_conflicting_total_evidence_requires_inconclusive_verdict(self):
        response=deepcopy(self.response)
        response['bloques_consultados'].append(4)
        other=with_logic({'afirmacion_id':'claim-1','veredicto':'Contradicted','evidencias':[{'bloque_id':4,'fragmento_original':self.contradiction}]})['evidencias'][0]
        response['evidencias'].append(other)
        with self.assertRaisesRegex(ValueError,'sin resolver'):
            self.validate(response)
        response.update(veredicto='Cannot be assessed',limitaciones=['Conflicto de evidencia no resuelto.'])
        self.assertEqual(len(self.validate(response)),2)

    def test_circularity_cannot_pass_on_an_empty_or_restatement_only_response(self):
        response=deepcopy(self.response)
        response.update(veredicto='Cannot be assessed',evidencias=[],limitaciones=['Faltan datos.'])
        with self.assertRaises(ValueError):
            self.validate(response)

    def test_duplicate_or_foreign_reformulation_ids_and_quotes_are_rejected(self):
        valid={'bloque_id':1,'fragmento_original':self.original}
        for reformulations in ([valid,valid],[{'bloque_id':999,'fragmento_original':self.original}],
                                [{'bloque_id':1,'fragmento_original':'Invented quote.'}]):
            response=deepcopy(self.response); response['evaluacion_logica']['reformulaciones']=reformulations
            with self.subTest(reformulations=reformulations),self.assertRaises(ValueError):
                self.validate(response)

    def test_unknown_labels_missing_logic_and_extra_fields_are_rejected(self):
        for change in (lambda r:r.pop('evaluacion_logica'),
                       lambda r:r['evidencias'][0].update(clasificacion='verified'),
                       lambda r:r['evidencias'][0].update(inferencia=''),
                       lambda r:r['evaluacion_logica'].update(extra='unknown')):
            response=deepcopy(self.response);change(response)
            with self.assertRaises(ValueError):
                self.validate(response)


class LogicalHistoryTests(unittest.TestCase):
    setUp=phase2_tests.VerificationTests.setUp
    rows=phase2_tests.VerificationTests.rows
    run_fake=phase2_tests.VerificationTests.run_fake

    def legacy_run(self):
        self.run_fake()
        row=self.rows('SELECT * FROM VerificacionesAfirmacion')[0]
        response=json.loads(row['respuesta_json']); response.pop('evaluacion_logica')
        response['evidencias']=[{k:c[k] for k in ('bloque_id','fragmento_original')} for c in response['evidencias']]
        with closing(open_database(self.database)) as connection,connection:
            connection.execute("UPDATE VerificacionesAfirmacion SET version_prompt='fase2.0',respuesta_json=?",(json.dumps(response),))
        return self.rows('SELECT * FROM VerificacionesAfirmacion')[0]

    def test_previous_protocol_is_historical_even_if_the_input_hash_matches(self):
        before=self.legacy_run()
        with patch.object(client,'request_claims') as send:
            state=analysis.verification_coverage(self.database,self.analysis_id)
            report=build_dossier(self.database,1)
        send.assert_not_called()
        self.assertEqual(state['evaluadas'],0)
        self.assertEqual(report['afirmaciones'][0]['estado'],'pendiente_actualizacion')
        self.assertIsNone(report['afirmaciones'][0]['veredicto_final'])
        self.assertEqual(report['afirmaciones'][0]['historial'][0]['veredicto'],'Verified')
        self.assertEqual(report['afirmaciones'][0]['historial'][0]['evaluacion_logica']['estado'],'protocolo_anterior')
        self.assertEqual(self.rows('SELECT * FROM VerificacionesAfirmacion')[0],before)

    def test_legacy_literal_reader_keeps_quotes_but_new_requests_require_logic(self):
        self.legacy_run()
        row=self.rows('SELECT * FROM VerificacionesAfirmacion')[0]
        response=json.loads(row['respuesta_json']); context=json.loads(row['entrada_json'])
        self.assertTrue(analysis.validate_verification(response,context,legacy=True))
        with self.assertRaises(ValueError):
            analysis.validate_verification(response,context)

    def test_classification_foundation_offsets_and_logic_are_archived(self):
        self.run_fake()
        row=self.rows('SELECT * FROM VerificacionesAfirmacion')[0]
        metadata=json.loads(row['metadatos_json'])
        self.assertEqual(metadata['evaluacion_logica']['version'],logical.VERSION)
        self.assertEqual(metadata['validacion_citas']['localizaciones'][0]['clasificacion'],'Supporting')
        citation=build_dossier(self.database,1)['afirmaciones'][0]['evidencias']['favorables'][0]
        self.assertEqual(citation['fundamento_adicional'],self.block['texto'])


if __name__=='__main__':
    unittest.main()
