"""Mapa de separadores y lectura de subpartes de una página PDF."""

import webbrowser

from services.page_layout_service import export_page_layout, get_page_layout
from .console_formatting import clear_screen, format_table, panel, pause_screen, print_wrapped, terminal_width, wrap_text


def layout_text(page, layout):
    images = layout['imagenes']
    intro = (f"Página {page['pagina']} · {len(layout['regiones'])} regiones propuestas · {len(layout['separadores'])} trazos separadores visibles\n"
             f"Imágenes internas: {images['apariciones']} apariciones · {images['recursos_unicos']} recursos distintos\n"
             f"Elementos lineales: {images['separadores']} · imágenes sin clasificar: {images['sin_clasificar']}\n"
             'Los números identifican áreas geométricas; puedes abrir cada una para leer su contenido.')
    output = [panel('REGIONES Y SEPARADORES DE LA PÁGINA', intro)]
    output.append(format_table(['Región', 'Tipo', 'Líneas', 'Tablas', 'Inicio del contenido'], [
        [region['region_id'], ', '.join(region.get('roles_lectura', [])) or region['tipo'], len(region['fragmentos']), len(region['tablas']), ' '.join(region['texto'].split())[:95]]
        for region in layout['regiones']
    ]))
    if layout['fragmentos_sin_posicion']:
        output.append(wrap_text(f"{len(layout['fragmentos_sin_posicion'])} fragmentos sin posición: se conservan al seleccionar u."))
    if layout['incidencias']:
        output.extend(wrap_text(message) for message in layout['incidencias'])
    output.append(wrap_text('División automática pendiente de revisión; el mapa conserva las tablas y gráficos protegidos.'))
    return '\n\n'.join(output)


def show_page_layout(document, payload, page):
    from .database_viewer import _print_paginated
    clear_screen()
    try:
        layout = get_page_layout(document, payload, page)
    except (ValueError, OSError, RuntimeError) as error:
        print_wrapped(str(error))
        pause_screen()
        return
    while True:
        clear_screen()
        print(layout_text(page, layout))
        print_wrapped('\nnúmero/R001: leer región | v: abrir mapa visual | e: exportar mapa y JSON | u: sin posición | 0: volver')
        choice = input('Región o acción: ').strip().lower()
        if choice in ('0', 'q'):
            return
        try:
            if choice in ('v', 'e'):
                image, metadata = export_page_layout(document, payload, page, layout)
                print_wrapped(f"Mapa: {image}\nRegiones y procedencia: {metadata}")
                if choice == 'v':
                    webbrowser.open(image.as_uri())
                pause_screen()
                continue
            if choice == 'u':
                _print_paginated('\n\n'.join(wrap_text(item['texto']) for item in layout['fragmentos_sin_posicion']) or 'No hay fragmentos sin posición.',
                                 heading=f"Página {page['pagina']} · sin posición")
                pause_screen()
                continue
            identifier = f'R{int(choice):03d}' if choice.isdecimal() else choice.upper()
            region = next((region for region in layout['regiones'] if region['region_id'] == identifier), None)
            if region is None:
                print_wrapped('Selecciona una región de la lista.')
                pause_screen()
                continue
            while True:
                text = region['texto'] or 'Esta región contiene elementos gráficos sin texto extraíble.'
                _print_paginated(wrap_text(text, terminal_width()), heading=f"{region['region_id']} · página {page['pagina']} · {region['tipo']}")
                command = input('i: abrir recorte y guardar JSON | Enter: volver a regiones: ').strip().lower()
                if command != 'i':
                    break
                image, metadata = export_page_layout(document, payload, page, layout, region_id=region['region_id'])
                webbrowser.open(image.as_uri())
                print_wrapped(f"Recorte: {image}\nContenido: {metadata}")
                pause_screen()
        except (ValueError, OSError, RuntimeError) as error:
            print_wrapped(str(error))
            pause_screen()
