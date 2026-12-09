"""Vocabulario compartido por el orden de lectura y el detector de secciones."""

import unicodedata


SECTION_NAMES = {
    "resumen": ("abstract", "resumen", "summary"),
    "introduccion": ("introduction", "introduccion", "background", "antecedentes"),
    "metodos": ("methods", "methodology", "materials and methods", "experimental procedures", "metodos", "metodologia", "materiales y metodos"),
    "resultados": ("results", "resultados", "findings"),
    "discusion": ("discussion", "discusion"),
    "resultados_discusion": ("results and discussion", "resultados y discusion"),
    "conclusiones": ("conclusion", "conclusions", "conclusiones", "concluding remarks"),
    "referencias": ("references", "referencias", "bibliography", "bibliografia"),
    "agradecimientos": ("acknowledgments", "acknowledgements", "agradecimientos"),
    "financiacion": ("funding", "financiacion", "financial support"),
    "disponibilidad_datos": ("data availability", "data availability statement", "disponibilidad de datos"),
    "conflictos_interes": ("competing interests", "conflict of interest", "conflicts of interest", "conflictos de interes"),
    "suplementos": ("supplementary information", "supplementary material", "supporting information"),
}


def section_key(text):
    text = unicodedata.normalize("NFKD", text).casefold()
    return "".join(character for character in text if character.isalpha() and not unicodedata.combining(character))


ALIASES = {section_key(name): category for category, names in SECTION_NAMES.items() for name in names}
