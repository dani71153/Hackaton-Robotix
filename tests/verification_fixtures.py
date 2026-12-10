"""Respuestas estructuradas para pruebas sin modelos remotos."""

from copy import deepcopy


def logic(verdict='Verified'):
    conclusive=verdict in ('Verified','Contradicted')
    return {'reformulaciones':[],'pertinencia':'Total','condiciones_variables':'Coinciden población, variables y condiciones de prueba.',
            'suficiencia':'Total' if conclusive else 'Insuficiente','inferencia':'Los datos citados permiten la evaluación indicada.',
            'prueba_circularidad':{'superada':conclusive,'conclusion_sin_afirmacion':
                'El resultado se obtiene de los fundamentos adicionales citados.' if conclusive else 'No queda evidencia suficiente para concluir.'}}


def with_logic(response):
    result=deepcopy(response)
    verdict=result['veredicto']
    result['evaluacion_logica']=logic(verdict)
    role={'Verified':'Supporting','Contradicted':'Contradicting'}.get(verdict,'Insufficient')
    for evidence in result['evidencias']:
        evidence.update(clasificacion=role,fundamento_adicional=evidence['fragmento_original'] if role in ('Supporting','Contradicting') else '',
                        pertinencia='Total',suficiencia='Total' if verdict!='Cannot be assessed' else 'Insuficiente',
                        inferencia='El fundamento adicional citado aporta información para esta evaluación.')
    return result
