"""Extrae texto, posiciones y tablas de PDF mediante PyMuPDF."""

from .common import ExtractedData, issue
from .pdf_layout import extract_layout


def extract_pdf(path, progress=None):
    import pymupdf

    pages = []
    issues = []
    with pymupdf.open(path) as document:
        if document.needs_pass:
            raise ValueError("El PDF está protegido por contraseña.")
        metadata = document.metadata
        bookmarks = [
            {"nivel": level, "titulo": title, "pagina": page_number}
            for level, title, page_number in document.get_toc()
            if 1 <= page_number <= len(document)
        ]
        for page_number, page in enumerate(document, start=1):
            if progress:
                progress(f"PDF: página {page_number}/{len(document)}.")
            location = f"página {page_number}"
            page_data = {"pagina": page_number, "ancho": page.rect.width, "alto": page.rect.height, "texto": "", "bloques": [], "tablas": []}
            original_words = None
            try:
                original_words = len(page.get_text("words"))
            except Exception as error:
                issues.append(issue(location, f"No se pudo contar la capa de texto original: {error}.", "error"))
            try:
                page_data["texto"] = page.get_text("text", sort=True)
                page_data["bloques"] = extract_layout(page, pymupdf.TEXTFLAGS_TEXT)
                if not page_data["texto"].strip():
                    issues.append(issue(location, "Sin texto extraíble: página vacía o escaneada; puede requerir OCR."))
            except Exception as error:
                issues.append(issue(location, f"No se pudo extraer el texto: {error}.", "error"))

            try:
                for table_number, table in enumerate(page.find_tables().tables, start=1):
                    page_data["tablas"].append({
                        "tabla": table_number,
                        "bbox": list(table.bbox),
                        "filas": table.extract(),
                        "numero_filas": table.row_count,
                        "numero_columnas": table.col_count,
                    })
            except Exception as error:
                issues.append(issue(location, f"No se pudieron interpretar las tablas: {error}.", "error"))

            try:
                images = len(page.get_image_info())
                page_data["imagenes_sin_interpretar"] = images
                if images and original_words == 0:
                    original_words = None
                if images:
                    issues.append(issue(location, f"{images} imágenes sin interpretar; permanecen en el PDF original."))
            except Exception as error:
                issues.append(issue(location, f"No se pudieron inspeccionar las imágenes: {error}."))

            extracted_words = len(page_data["texto"].split())
            difference = extracted_words - original_words if original_words is not None else None
            page_data["conteo_palabras"] = {
                "original_capa_texto": original_words,
                "extraidas_texto": extracted_words,
                "diferencia": difference,
            }
            if difference is not None and difference != 0:
                issues.append(issue(
                    location,
                    f"Conteo de palabras: {original_words} en la capa original y {extracted_words} en el texto extraído "
                    f"(diferencia {difference:+d}). La separación de palabras puede variar; revisa la página.",
                ))
            if progress:
                original_label = str(original_words) if original_words is not None else "no disponible"
                difference_label = f"{difference:+d}" if difference is not None else "no disponible"
                progress(
                    f"PDF: página {page_number}/{len(document)} | Palabras originales (capa de texto): {original_label} "
                    f"| Extraídas (texto): {extracted_words} | Diferencia: {difference_label}."
                )
            pages.append(page_data)

    unavailable_pages = [page["pagina"] for page in pages if page["conteo_palabras"]["original_capa_texto"] is None]
    original_total = None if unavailable_pages else sum(page["conteo_palabras"]["original_capa_texto"] for page in pages)
    extracted_total = sum(page["conteo_palabras"]["extraidas_texto"] for page in pages)
    return ExtractedData(
        {
            "metadatos_pdf": metadata,
            "marcadores": bookmarks,
            "numero_paginas": len(pages),
            "conteo_palabras": {
                "original_capa_texto": original_total,
                "extraidas_texto": extracted_total,
                "diferencia": extracted_total - original_total if original_total is not None else None,
                "paginas_sin_conteo_original": unavailable_pages,
                "metodo": "Original: palabras detectadas en la capa de texto del PDF. Extraídas: palabras separadas por espacios "
                "en el campo texto, sin sumar las copias de bloques y tablas. Las imágenes requieren OCR; "
                "la igualdad de conteos no garantiza una extracción completa.",
            },
            "paginas": pages,
            "limitaciones": "Las figuras no se convierten en datos numéricos. El orden del texto y las tablas detectadas requieren revisión.",
        },
        f"PyMuPDF {pymupdf.__version__}",
        issues,
    )
