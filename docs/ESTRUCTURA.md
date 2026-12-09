# Estructura del proyecto y decisiones de organización

Actualizado: 8 de diciembre de 2026.

El proyecto permite seleccionar un dataset, extraer un proyecto científico a la vez, guardar sus archivos en SQLite y explorar la estructura interna de sus papers. Los PDF registrados en `Papers` se procesan en dos pasadas: primero se extraen el texto y las ubicaciones de tablas; después se leen las celdas de esas regiones. Cada tabla se consulta y archiva por separado. El código está separado por responsabilidades para incorporar nuevos formatos, mejorar la detección documental y ampliar las consultas de consola de forma independiente.

El repositorio versiona el código, las pruebas, la documentación y el dataset de ejemplo existente. `database.db`, sus archivos auxiliares, `backups/`, `reports/` y `exports/` son datos de ejecución local y quedan excluidos mediante `.gitignore`. La aplicación crea la base de datos desde la opción `1` del menú; los informes y exportaciones se generan al utilizar sus opciones. Esta separación permite publicar el MVP sin incorporar nuevas copias de la base de datos ni resultados de pruebas. Los archivos locales existentes se conservan al retirarlos del índice de Git.

## Árbol actual

```text
Robotix Hackathon/
├── initialize.py
├── requirements.txt
├── .gitignore
├── config.json
├── database.db
├── docs/
│   └── ESTRUCTURA.md
├── extractors/
│   ├── __init__.py
│   ├── dispatcher.py
│   ├── common.py
│   ├── pdf_extractor.py
│   ├── pdf_layout.py
│   ├── pdf_page_layout.py
│   ├── pdf_table_extractor.py
│   ├── csv_extractor.py
│   ├── xlsx_extractor.py
│   ├── xls_extractor.py
│   ├── rda_extractor.py
│   └── text_extractor.py
├── services/
│   ├── __init__.py
│   ├── ingestion.py
│   ├── project_service.py
│   ├── structure_service.py
│   ├── page_layout_service.py
│   ├── table_extraction_service.py
│   └── table_service.py
├── storage/
│   ├── __init__.py
│   ├── repository.py
│   ├── project_repository.py
│   ├── structure_repository.py
│   └── table_repository.py
├── structure/
│   ├── __init__.py
│   ├── paper_structure.py
│   ├── heading_rules.py
│   ├── document_layout.py
│   ├── document_index.py
│   ├── page_regions.py
│   ├── page_reading.py
│   ├── table_grid.py
│   ├── table_headers.py
│   ├── table_segments.py
│   └── table_structure.py
├── ui/
│   ├── __init__.py
│   ├── console_formatting.py
│   ├── database_viewer.py
│   ├── page_layout_viewer.py
│   ├── dataset_structure.py
│   ├── project_manager.py
│   ├── structure_viewer.py
│   ├── structure_reading.py
│   └── table_viewer.py
├── tests/
│   ├── test_console_navigation.py
│   ├── test_pipeline.py
│   ├── test_project_manager.py
│   ├── test_page_regions.py
│   ├── test_regional_reading.py
│   ├── test_structure.py
│   ├── test_document_index.py
│   ├── test_structure_reading.py
│   ├── test_table_structure.py
│   ├── test_table_grid.py
│   ├── test_table_headers.py
│   ├── test_table_segments.py
│   ├── test_two_pass.py
│   └── test_tables.py
├── dataset/
├── reports/
├── backups/
├── exports/
├── .venv/
└── __pycache__/
```

`dataset/`, `reports/`, `backups/` y `exports/` contienen las fuentes, informes, respaldos y tablas archivadas. `.venv/` contiene el entorno Python. Los directorios `__pycache__/` se generan automáticamente y también pueden aparecer dentro de los paquetes.

## Responsabilidades y razones

| Ubicación | Responsabilidad | Por qué está separada |
| --- | --- | --- |
| `initialize.py` | Entrada del programa, menú principal, inicialización de SQLite y selección de la carpeta raíz. | Mantiene un comando de ejecución reconocible. Las rutas de la base y la configuración se calculan desde este archivo. |
| `extractors/` | Lectura de cada formato y conversión a una salida JSON común. | Cada biblioteca tiene reglas y limitaciones distintas; un lector puede ampliarse sin mezclarlo con SQL o menús. |
| `services/` | Coordinación del recorrido, extracción, guardado y generación de estructuras. | Reúne el flujo de trabajo y permite reutilizarlo desde otra interfaz en el futuro. |
| `storage/` | Esquema, consultas, transacciones y persistencia. | Centraliza las reglas de integridad, la identificación de archivos y la conservación de versiones. |
| `structure/` | Detección de secciones, organización de bloques y orden de lectura. | La organización del documento constituye una capa propia, que puede mejorar conservando la procedencia del contenido. |
| `ui/` | Presentación e interacción en consola. | El ajuste de párrafos, columnas y tablas se aplica a la visualización; los datos fuente siguen disponibles para comparación. |
| `tests/` | Pruebas de extracción, almacenamiento, migración, navegación y trazabilidad. | Permite comprobar los cambios con bases temporales y casos controlados. |
| `docs/` | Documentación de la organización y sus decisiones. | Conserva dentro del proyecto el contexto necesario para mantenerlo. |

### Función de los módulos

En `extractors/`:

- `dispatcher.py` selecciona el lector por extensión, calcula la huella SHA-256 y prepara el resultado uniforme.
- `common.py` define resultados e incidencias y normaliza valores para JSON. Los tipos no serializables quedan identificados mediante una representación explícita.
- `pdf_extractor.py` realiza la primera pasada con PyMuPDF: texto, bloques, metadatos, conteos e índice de tablas con sus coordenadas y las de cada celda. No serializa matrices de valores.
- `pdf_layout.py` obtiene líneas, fuentes, tamaños, negritas, coordenadas y posiciones de caracteres dentro de los bloques.
- En el lector de papers también reconoce nombres de fuente que declaran negrita aunque el PDF no active ese indicador en los flags. Los nombres originales siguen guardados como evidencia.
- `pdf_page_layout.py` inspecciona trazos vectoriales e imágenes lineales, verifica su visibilidad en el render y distingue separadores de elementos sin clasificar. Propone regiones de página y conserva el inventario de imágenes, incluidas las apariciones repetidas.
- `pdf_table_extractor.py` realiza la segunda pasada: lee el texto de cada celda usando las coordenadas del índice y recupera líneas posicionadas de esa misma región, sin llamar de nuevo al detector de tablas. También valida matrices, señala incidencias tabulares y genera recortes PNG de referencia.
- `csv_extractor.py` conserva filas y valores como texto, incluidos encabezados repetidos y ceros iniciales.
- `xlsx_extractor.py` utiliza openpyxl para recuperar todas las hojas, fórmulas y valores calculados almacenados.
- `xls_extractor.py` utiliza xlrd para leer el formato histórico de Excel.
- `rda_extractor.py` utiliza pyreadr para recuperar objetos tabulares compatibles de R.
- `text_extractor.py` conserva documentación textual, incluidos archivos Markdown, documentación de R, `LICENSE` y `DESCRIPTION`.

En `services/`, [ingestion.py](../services/ingestion.py) identifica proyectos que contienen `paper.pdf`, procesa sus archivos, evita duplicados y produce el informe de la ejecución. `structure_service.py` genera o reutiliza la estructura de un paper a partir de su extracción guardada. `page_layout_service.py` consulta regiones guardadas, permite calcularlas para extracciones anteriores sin volver a detectar tablas y exporta mapas o recortes con procedencia. [table_extraction_service.py](../services/table_extraction_service.py) coordina la segunda pasada, verifica la identidad del PDF y conserva cada resultado o error para reanudar. [table_service.py](../services/table_service.py) recupera una matriz persistida, prepara su ficha verificable y la archiva con sus referencias en formatos reutilizables.

En `storage/`, [repository.py](../storage/repository.py) administra los proyectos y documentos. [structure_repository.py](../storage/structure_repository.py) añade las tablas documentales, guarda versiones y consulta secciones y bloques. [table_repository.py](../storage/table_repository.py) conserva las revisiones de tablas extraídas y su estado de revisión manual.

`storage/project_repository.py` reúne el resumen de registros dependientes y el borrado ordenado de un proyecto, respetando las claves foráneas. `services/project_service.py` coordina la relectura, el respaldo de SQLite y el traslado recuperable de las salidas antes de eliminar. `ui/project_manager.py` presenta la selección y confirmación de esas operaciones. Separar estas responsabilidades permite probar fallos de SQL o disco sin involucrar los menús ni los archivos originales del dataset.

En `structure/`, [paper_structure.py](../structure/paper_structure.py) propone una jerarquía usando encabezados, marcadores y tipografía. `document_layout.py` estima el orden de lectura mediante las posiciones de los bloques; lo comparten el detector y el visor. [table_structure.py](../structure/table_structure.py) verifica matrices y propone títulos, encabezados y notas usando los bloques ya guardados. Esta lógica está separada del SQL, el menú y las bibliotecas que leen archivos.

`heading_rules.py` reúne los nombres normalizados de los apartados. El ordenador de lectura y el detector comparten ese vocabulario para reconocer los rótulos que aparecen en el mismo renglón que su primer párrafo.

`page_regions.py` realiza la partición geométrica mediante espacios en blanco y separadores. Se mantiene separado de la detección de secciones: una región espacial no equivale a un apartado científico. Sus fragmentos señalan el bloque, línea y posiciones de caracteres originales, sin reemplazar el texto fuente.

`page_reading.py` conecta esa partición con la lectura y la estructura: divide los bloques que atraviesan regiones, conserva sus intervalos de origen y ordena los fragmentos por columnas. Esta separación permite cambiar el orden de lectura sin alterar los bloques originales ni sus referencias. El generador de estructura y los visores consumen el mismo criterio.

`document_index.py` construye el índice completo de lectura a partir de las secciones y bloques guardados. Integra el contenido sin encabezado reconocido mediante entradas por página y reúne los elementos marginales restantes. El texto del índice y la selección numérica usan las mismas entradas para que ningún bloque quede fuera de la navegación.

[table_grid.py](../structure/table_grid.py) reconstruye celdas agrupadas cuando varias filas completas permiten establecer columnas estables y el texto del PDF aparece separado en esas columnas a la misma altura. Conserva la matriz del índice y verifica la cobertura de caracteres antes de aceptar cada fila reconstruida. También organiza grupos de encabezados por su posición y sus etiquetas inferiores.

[table_headers.py](../structure/table_headers.py) reconstruye un árbol de grupos, subgrupos y columnas finales desde las líneas posicionadas. Une rótulos multilínea, conserva encabezados independientes de distintas alturas y separa las medidas del encabezado. La propuesta solo se acepta cuando todas las columnas tienen una ruta inequívoca y el texto original queda cubierto.

En `ui/`, `dataset_structure.py` muestra el árbol del dataset; `database_viewer.py` permite leer los archivos extraídos; `structure_viewer.py` permite explorar secciones, bloques, perfiles y versiones. `structure_reading.py` prepara su vista de lectura continua, separada de los menús y de la clasificación persistida. `page_layout_viewer.py` muestra regiones y separadores, permite leer una subparte o abrir su mapa y recorte. `table_viewer.py` permite seleccionar una tabla de la extracción guardada, recorrer sus filas y columnas y archivarla individualmente. `console_formatting.py` adapta párrafos, paneles y tablas al ancho de la terminal.

Los archivos `__init__.py` identifican las carpetas como paquetes de Python. Los módulos usan imports de esos paquetes y el programa se inicia desde la raíz.

## Flujo de procesamiento

```mermaid
flowchart TD
    A[Menú principal] --> B[Seleccionar un proyecto]
    B --> C[services.ingestion]
    C --> D[extractors.dispatcher]
    D --> E[Lector del formato]
    E --> F[Contenido normalizado a JSON]
    F --> G[storage.repository]
    G --> H[Archivos guardados en SQLite]
    H --> I[services.structure_service para Papers]
    I --> J[structure.paper_structure]
    J --> K[storage.structure_repository]
    K --> L[Estructuras, secciones y bloques]
    L --> N[Menú 7: segunda pasada]
    N --> O[Lectura por celdas indexadas del PDF]
    O --> P[ExtraccionesTabla: matrices y errores]
    P --> Q[Ficha y archivado individual]
    Q --> M
    H --> M[Consulta desde ui]
    L --> M
```

La ubicación del archivo determina su tabla; la extensión determina su lector:

| Ubicación dentro del proyecto | Destino |
| --- | --- |
| PDF fuera de `data/` y `supplements/`, incluido `paper.pdf` | `Papers` |
| Archivos de `data/` y sus subcarpetas | `Data` |
| Archivos de `supplements/` y sus subcarpetas | `Supplements` |
| Otros archivos de la raíz, como `README.md` | `Supplements`, con rol de documentación |

La importación trabaja dentro del proyecto seleccionado. Los archivos generales de la colección, como su `README.md` y `sources.csv`, quedan fuera de ese recorrido.

## Organización de SQLite

| Tabla | Qué conserva |
| --- | --- |
| `Proyectos` | Identidad, nombre y ruta de cada proyecto. |
| `Papers` | Documentos principales y su extracción JSON en `contenido`. |
| `Data` | Archivos de datos y su extracción JSON. |
| `Supplements` | Suplementos y documentación de apoyo con su extracción JSON. |
| `EstructurasPaper` | Versiones de la organización interna de un registro de `Papers`. |
| `Secciones` | Encabezados originales, categoría sugerida, jerarquía, páginas y evidencia de detección. |
| `Bloques` | Texto, tipo, página, coordenadas, orden y referencia precisa a la extracción de origen. |
| `ExtraccionesTabla` | Matrices de la segunda pasada o errores, vinculados al bloque, PDF, índice y versión del extractor; incluye intentos. |
| `TablasArchivadas` | Revisiones de una región tabular: matriz JSON, método, huella, carpeta de exportación, manifiesto y revisión manual. |

`Secciones.padre_id` expresa la jerarquía de subsecciones. `Bloques.seccion_id` puede ser nulo: el texto que no se logra asignar conserva su identidad y procedencia. Las claves foráneas compuestas impiden relacionar un bloque o una sección hija con una sección de otra estructura.

### Extracción y estructura documental

El JSON de `contenido` conserva la extracción del archivo. La estructura relacional organiza esa información para consultarla por sección, tipo de bloque o página.

Cada versión de `EstructurasPaper` guarda:

- El `paper_id`, la huella del PDF y la huella de la extracción utilizada.
- La versión del detector y una copia del JSON fuente en `fuente_json`.
- El título sugerido, el perfil del documento y el estado de revisión.

Cada bloque textual incluye `origen`, `inicio_caracter` y `fin_caracter`. Los offsets son índices de caracteres Unicode de Python, con inicio inclusivo y fin exclusivo, dentro del texto señalado por `origen`. Esto permite volver al fragmento exacto que sustentará una futura vinculación de sintaxis.

Las tablas localizadas conservan su índice geométrico en `Bloques.datos`: página, región, dimensiones y rectángulos de celdas, con `version_indice=1`. Sus offsets textuales son nulos porque esa representación apunta al objeto de tabla del JSON fuente. Las extracciones históricas pueden contener una matriz en `filas` dentro de ese mismo campo; siguen siendo consultables.

Generar de nuevo la misma estructura conserva sus IDs. Un cambio de fuente, extracción o detector puede producir otra versión, manteniendo las anteriores y una única estructura activa por paper.

### Separadores y regiones de página

El lector PDF `5` incorporó el análisis de maquetación, el `6` empezó a utilizar sus regiones para ordenar el texto y formar la estructura, y el actual `7` corrige los rótulos intercalados con el primer renglón de un párrafo. Cada página añade `maquetacion` con versión propia, inventario de imágenes, trazos separadores y regiones propuestas. Las líneas, sus offsets y el índice de tablas permanecen completos. La cantidad de regiones depende del contenido; no se impone que una página tenga cinco o seis partes.

Los separadores pueden ser trazos vectoriales o pequeñas imágenes reutilizadas. En máscaras y otras imágenes alargadas, el motor comprueba que la tinta forme un trazo compacto y estrecho. Después verifica qué segmentos son visibles en el render, respetando recortes y objetos que los tapan. Dos usos de la misma imagen conservan identidades de aparición distintas. El inventario diferencia apariciones, recursos distintos, separadores e imágenes sin clasificar; estas últimas no equivalen a figuras científicas confirmadas.

La partición utiliza espacios entre líneas y columnas y separadores confirmados. No corta líneas de texto. Las gráficas con curvas, datos dibujados o marcas de escala se protegen como objetos geométricos; las rejillas de tablas de tres o más filas se mantienen como unidades. Los índices de tablas de una o dos filas conservan sus referencias en las regiones que atraviesan, sin imponer un límite espacial fuerte: pueden corresponder también a elementos de maquetación. Las detecciones muy complejas quedan sin subdividir con un aviso, en lugar de adivinar cortes.

Cada región guarda un ID como `R001`, orden geométrico, coordenadas, texto, referencias de tablas y fragmentos con bloque, línea y posiciones de caracteres originales. Es una división espacial, pendiente de revisión, que puede distinguir título, autores, resumen, columnas, notas y márgenes sin asignarles todavía un significado científico. El orden propuesto puede requerir revisión en diseños complejos. Los fragmentos sin posición se conservan por separado. Las páginas escaneadas se mantienen como regiones gráficas; esta etapa no aplica OCR ni recupera valores de figuras.

En la opción `5`, abrir el PDF y pulsar `m` muestra sus regiones. En la opción `6`, `m` permite elegir una página de la versión seleccionada. Un número o `R001` abre el texto de esa región; `v` abre el mapa visual; `e` exporta el mapa y JSON; dentro de una región, `i` exporta y abre su recorte. Las líneas azules delimitan regiones y las rojas marcan separadores.

Las extracciones anteriores pueden calcular el mapa al entrar con `m`, usando sus bloques e índices guardados y el PDF original comprobado mediante SHA-256. No se vuelve a detectar tablas ni se cambia SQLite. En nuevas extracciones, el mapa se guarda en el JSON de `Papers.contenido` y en la fuente versionada de la estructura. Los PDF auxiliares de `Data` y `Supplements` conservan su lector completo de versión `3`.

Los mapas y recortes de consulta se exportan en `reports/page_layout/paper_<id>/<sha_pdf>_<huella_extraccion>_v<version>/pagina_<n>/`, con PNG y JSON. El JSON conserva procedencia, versión, regiones, texto y evidencias. Son vistas de revisión independientes de los archivados de tablas; el PDF y las extracciones previas permanecen intactos. La exportación exige que el original coincida con su huella.

### Lectura y estructura guiadas por regiones

La versión `6` conserva en `texto_original` la salida inicial del lector PDF y construye `texto` en el orden de lectura de las regiones. `lectura.fragmentos` documenta el bloque, intervalo de caracteres, región y función propuesta de cada fragmento. Si un bloque del PDF contiene tanto el resumen como una capitular del cuerpo, se divide mediante sus intervalos de línea; no se vuelve a procesar como una sola unidad. Dentro de una región amplia, los cambios de columna y de tamaño tipográfico permiten separar esos intervalos antes de ordenarlos.

El mapa solo se utiliza si cada línea y cada carácter no blanco del origen tienen cobertura única. Un mapa incompleto, duplicado o incoherente se descarta para la lectura y conserva el texto original con un aviso. Las capitulares se unen al comienzo de su párrafo cuando coinciden posición, región y tamaño tipográfico distintivo. Una letra normal aislada no se une automáticamente como capitular.

El detector de estructura `2.1` usa estos intervalos para generar `Bloques`. Cada bloque conserva su texto literal y offsets, además de `region_id`, `rol_region` y `orden_region` en `metadatos`. Los autores, las etiquetas editoriales y los márgenes identificados por posición y tipografía se separan del cuerpo para evitar que aparezcan como apartados científicos. Los encabezados multilínea conservan sus nombres y jerarquías. El índice científico sigue dependiendo de encabezados con evidencia; una región sin rótulo no inventa una sección de métodos, resultados o resumen.

El orden de lectura `1.1` trata un rótulo reconocido y su texto contiguo en el mismo renglón como una unidad al calcular el orden geométrico; después conserva sus fragmentos independientes y sus coordenadas originales. Exige el mismo bloque fuente y región, offsets consecutivos, proximidad horizontal y solapamiento vertical. Esto evita que una diferencia mínima en las cajas OCR coloque el primer párrafo antes de `ABSTRACT`. La continuación de un párrafo en otro bloque fuente permanece en la misma sección, sin convertir ese límite físico en un apartado nuevo. La vista de lectura tolera un pequeño solapamiento de cajas OCR cuando el primer fragmento termina en guion, conservando el texto literal en SQLite.

Cuando la única evidencia de un encabezado es el tamaño de fuente, el detector también exige separación espacial respecto a las líneas vecinas del bloque original. Descarta líneas terminadas en guion y frases que mezclan un enunciado con su continuación. Los marcadores, los nombres reconocidos y los encabezados en negrita conservan sus criterios. El título puede abarcar renglones consecutivos del mismo origen con tamaños próximos, evitando que su segunda línea aparezca como sección. `MATERIALS AND METHODS` inicia un apartado principal aunque esté en la página del resumen; los rótulos breves de los resúmenes estructurados siguen admitiendo subsecciones.

Los visores de página y de estructura siguen ese mismo orden. El comando `r` del visor PDF permite comparar con `texto_original`; los detalles técnicos de la estructura muestran la región de origen de cada bloque. Los conteos de palabras extraídas corresponden al campo `texto` ordenado, por lo que pueden variar por las fronteras de palabras o la unión de una capitular. Los bloques fuente y el PDF se conservan para comprobar esas diferencias.

Para aplicar este flujo a un proyecto ya cargado, usar la opción `8` y **Releer**. Se guarda una nueva versión cuando cambia la extracción o el detector; las estructuras y tablas archivadas anteriores permanecen consultables. Abrir el mapa de una extracción anterior permite revisar sus regiones, pero no sustituye por sí solo su estructura científica guardada.

La corrección del detector `2.1` también puede aplicarse al abrir el paper en la opción `6`: genera una nueva estructura a partir de las líneas y regiones ya guardadas, sin releer el PDF. Si el visor estaba abierto al actualizar el código, reiniciar el programa y volver a entrar. La relectura con `8` actualiza además los campos persistidos de lectura del extractor `7`.

Al consultar un mapa guardado con una versión anterior del orden de lectura, `page_layout_service.py` actualiza su texto en memoria usando las mismas líneas y regiones. Así, la vista de una región también muestra el rótulo antes del párrafo; el JSON fuente histórico conserva su contenido original.

### Tablas individuales y archivado

`Bloques` conserva las tablas detectadas durante la extracción del documento. `TablasArchivadas.bloque_id` vincula cada revisión de trabajo con ese bloque y, a través de él, con el paper, proyecto y versión de estructura. Esta tabla SQLite contiene registros de tablas del PDF; sus filas y columnas se guardan como una matriz en `datos_json`.

La opción `7` trabaja exclusivamente con los bloques de tipo `tabla` que proceden de la primera pasada de `Papers`. Cada tabla mantiene su página, región, bloque y versión de origen. Las tablas de archivos CSV o Excel de `Data` y `Supplements` pertenecen a sus respectivos lectores y quedan fuera de esta etapa.

El archivado utiliza la matriz persistida en `ExtraccionesTabla`, o la matriz de `Bloques.datos` para una extracción histórica. Rechaza matrices o fichas alteradas y concatenaciones de tablas. La segunda pasada no modifica `Papers.contenido` ni los bloques del índice. Volver a archivar la misma tabla reutiliza su registro si los archivos siguen íntegros. Un archivo modificado o eliminado se comunica y no se sobrescribe.

Los métodos `guardado` y `segunda_pasada` identifican, respectivamente, matrices históricas y matrices obtenidas desde el índice. La lista y el historial muestran ambos. Los archivados anteriores obtenidos mediante otros métodos se conservan en SQLite y en disco. La revisión de un archivado identifica su registro y no significa que se hayan unido distintas tablas.

El estado `pendiente` o `revisado` se asigna manualmente, junto con una nota. Es independiente del estado de exportación `completo` o `parcial`: disponer de todos los formatos no confirma que las celdas hayan sido interpretadas correctamente.

### Dos pasadas y reanudación

La opción `4` ejecuta la primera pasada. El índice registra rectángulos reales detectados, incluidas las posiciones nulas que representan celdas combinadas. El texto general del paper conserva sus fragmentos de tablas; los valores organizados como matriz se obtienen en la segunda pasada.

La opción `7` permite seleccionar una tabla o usar `x` para procesar todas las pendientes de un paper. La segunda pasada abre el PDF una vez por ejecución, carga solo las páginas necesarias y crea una representación de texto limitada a cada región. Lee cada celda mediante `TextPage.extractTextbox` y obtiene líneas con coordenadas desde el mismo objeto de texto; no vuelve a ejecutar `find_tables`.

El extractor tabular `3.0` conserva la reconstrucción de filas introducida en `2.0`: se requieren al menos dos filas completas con límites de columna compatibles, fragmentos separados y alineados horizontalmente, y cobertura de todos los caracteres no blancos de la fila original. Las líneas que atraviesan varias columnas de forma ambigua se conservan sin repartir en la matriz. Sus fragmentos originales también se guardan para interpretar los encabezados como grupos, sin convertirlos en valores de una sola columna. Los valores, signos y ceros iniciales no se interpretan numéricamente.

Un cambio de versión del extractor hace que las tablas vuelvan a aparecer como pendientes de la segunda pasada. Se reutiliza el índice existente: no requiere repetir la opción `4`. Los resultados `1.0` y `2.0` se conservan en `ExtraccionesTabla` y en los archivados anteriores.

Antes de leer se comprueba la huella SHA-256 del PDF, y se verifica nuevamente antes de guardar cada resultado. Una fuente modificada requiere repetir la opción `4`; sus datos nuevos no se asocian con un índice antiguo.

Los estados de extracción son:

| Estado mostrado | Significado |
| --- | --- |
| `pendiente` | Hay un índice y todavía no hay resultado para esa fuente, índice y versión del extractor. |
| `extraida` | La matriz de la segunda pasada está persistida y se reutiliza. |
| `error` | El fallo quedó registrado y se reintenta al volver a seleccionar la tabla o ejecutar `x`. |
| `guardada` | Hay una matriz de una extracción anterior al flujo de dos pasadas. |
| `sin_indice` | El bloque requiere una nueva primera pasada compatible. |

Cada tabla completada se confirma por separado. Una interrupción conserva las anteriores, y una ejecución posterior omite las completas. Las claves de caché incluyen bloque, huella del PDF, huella del índice y versión del extractor. Los errores y sus intentos se guardan en `ExtraccionesTabla`; el estado de revisión humana pertenece a `TablasArchivadas`.

La versión `4` del lector PDF introdujo el índice de celdas, la `5` añadió el mapa y la `6` conecta ese mapa con la lectura. La opción `4` puede actualizar el documento aunque el PDF no cambie, conservando la estructura anterior y sus archivados en el historial. No es necesario reinicializar ni borrar la base de datos. Para consultar únicamente el mapa de una extracción anterior basta usar `m`; la opción `8` permite forzar su relectura completa.

Este cambio se aplica a `Papers`. Los PDF auxiliares clasificados en `Data` o `Supplements` conservan su extracción completa de versión `3`, incluidas sus matrices. Si no cambian, se reutiliza su contenido anterior. La segunda pasada de estos documentos queda fuera del menú de papers.

### Ficha de organización y verificación

Cada matriz cargada recibe una ficha con la versión del organizador. La ficha se añade a `TablasArchivadas.datos_json` al archivar. La base tiene nueve tablas SQLite; `ExtraccionesTabla` separa la lectura reanudable del archivado y la revisión.

La ficha reúne:

- Proyecto, paper, estructura, bloque y página de origen; ruta dentro del JSON y huella del PDF.
- Cadena de secciones de la misma versión del paper.
- Título propuesto, obtenido de un bloque cercano o de una celda con una etiqueta explícita como `Table 1` o `Tabla 1`.
- Encabezados propuestos, sus rutas y referencias al texto. Se utiliza toda el área anterior al primer registro de datos, incluidos encabezados que ocupan varias filas o están combinados en una celda. Si no hay evidencia suficiente se conserva la detección simple o se usan `C1`, `C2`, etc., pendientes de revisión.
- Filas de título, encabezado, cuerpo provisional, filas vacías y filas sin clasificar, mediante índices de fila. Las filas vacías se ignoran al clasificar y permanecen en la extracción original. Las filas previas al primer dato que no tienen clasificación suficiente quedan fuera del cuerpo y se muestran para revisión en la ficha.
- Grupos de encabezados y sus columnas asociadas, cuando sus posiciones proporcionan evidencia; por ejemplo, un encabezado común sobre tres períodos.
- Notas propuestas, separadas por sus marcadores explícitos. Cada fragmento conserva el texto original, el bloque y las posiciones de caracteres que permiten recuperarlo.
- Menciones literales de unidades dentro de las celdas, con fila, columna y posiciones de caracteres. No se realizan conversiones.
- Medidas del encabezado, por ejemplo `no. of patients (%)`, vinculadas con las columnas del grupo al que corresponden; permanecen separadas de los nombres de columna.
- Verificación de dimensiones, filas irregulares, valores nulos, cadenas vacías, posiciones ausentes y formatos numéricos ambiguos.

Los títulos y notas deben pertenecer a la misma página y estructura y tener una posición compatible con la tabla. Cuando hay varias tablas cercanas, se usa la asociación geométrica más próxima; una asociación empatada queda sin asignar. Las continuaciones de otra página conservan su contexto propio, sin heredar automáticamente el de otra tabla.

El formato de consola ajusta espacios y anchos para la lectura. Las cadenas originales, símbolos, decimales, ceros iniciales y valores nulos permanecen en la matriz. La ficha es una propuesta para revisión; el estado manual actual se conserva en `TablasArchivadas.estado_revision`.

La ficha `4.0` distingue la matriz completa del cuerpo de datos. `tabla_organizada` conserva el título, los encabezados, las medidas, las filas del cuerpo y su correspondencia con las filas fuente. `filas_indice` conserva la lectura original de las celdas; `filas` contiene la matriz reconstruida y `reconstruccion` documenta los fragmentos y coordenadas utilizados. `fragmentos_indice` conserva también el texto espacial que no pudo repartirse como matriz. Los conteos de nulos del cuerpo se muestran separados de los correspondientes a toda la matriz, que puede incluir un título combinado.

### Encabezados jerárquicos

Las columnas estables del cuerpo sirven como referencia para construir el árbol de abajo hacia arriba. Las líneas consecutivas de un mismo nombre se unen por proximidad y alineación, sin exigir que todos los nombres comiencen a la misma altura. Un grupo superior debe quedar centrado sobre varios hijos contiguos. Una columna independiente no absorbe grupos vecinos que no incluyen su posición.

Cada columna guarda `ruta`, por ejemplo `Genotype Frequencies → No Risk Allele → No Diabetes`, además de su nombre completo unido por `/`. `encabezados.arbol` conserva grupos e hijos con sus fragmentos originales y coordenadas. Las medidas de la parte inferior, como `no. of patients (%)` y `%`, se vinculan por separado con los grupos o columnas correspondientes.

La detección exige cobertura del texto y exactamente una ruta por columna; una etiqueta ausente, un empate o una contradicción no se resuelve inventando nombres. La consola, CSV y Excel muestran los nombres completos. JSON conserva el árbol completo; la hoja Ficha presenta las rutas, los grupos, la clasificación de filas y las medidas. Todas estas asociaciones siguen siendo propuestas para revisión humana.

La versión del organizador forma parte de los datos archivados. Una ficha nueva produce otra revisión cuando cambia su contenido; los archivados anteriores conservan sus datos y archivos. Los archivados sin ficha siguen siendo legibles y pueden consultarse con `h`; `a` prepara una ficha actual desde su bloque para guardarla después con `e`.

### Encabezados y contexto mezclados en una fila

`structure/table_segments.py` aporta un respaldo que se ejecuta únicamente cuando los detectores anteriores dejan los encabezados pendientes. Mantenerlo separado permite mejorar la separación entre encabezado y cuerpo sin cambiar las reglas que ya reconocen encabezados simples o jerárquicos.

Se prueban cortes entre líneas visuales del área anterior al primer registro numérico. Solo se acepta un corte con una ruta completa por columna y un sufijo compuesto por rótulos en la primera columna, con grupos en negrita, variables sin negrita y medidas sangradas. La tipografía se verifica contra las líneas de la misma página guardadas en la primera pasada. Se exige cobertura de todo el texto, tanto del encabezado como del cuerpo. Si falta esta evidencia, hay medidas sin rótulo o la geometría resulta ambigua, se mantiene el resultado pendiente para revisión. No se utilizan nombres de modelos específicos ni coordenadas fijas de un paper.

Por ejemplo, una sola fila física puede contener `Model`, `Prediction Model`, sus subencabezados `Without Genotype Score` y `With Genotype Score`, además de `Model 1: adjusted for sex` y `Male sex vs. female sex`. El corte separa las etiquetas de columna del grupo y la variable del cuerpo. El espacio vacío debajo de `Model` no requiere inventar un subencabezado para esa columna.

La ficha guarda `segmentacion`: corte propuesto, filas físicas mixtas, contextos, registros y orden de presentación. Cada contexto conserva tipo, texto, fila fuente, coordenadas, fragmentos y evidencia tipográfica. Los registros conservan sus valores originales, medida, fila fuente y referencias al modelo y a la variable. La consola muestra los contextos como rótulos y numera solamente las medidas; `f` permite consultar sus asociaciones y `d` conserva el acceso a la matriz original. Los rótulos de contexto no se cuentan como registros de datos.

En las exportaciones CSV y Excel, la primera columna de estas tablas contiene `modelo / variable / medida`; las demás columnas mantienen sus valores. Así, cada registro conserva su contexto al consultarlo por separado. JSON conserva también las matrices completas y las asociaciones estructuradas; la hoja Ficha documenta los contextos y las filas de procedencia.

Este cambio utiliza el extractor tabular `3.0` ya guardado y actualiza únicamente el organizador a `4.0`. Basta volver a abrir la tabla en la opción `7` o usar `a`; no hace falta ejecutar de nuevo la primera o la segunda pasada. Guardar con `e` crea una revisión independiente y conserva los archivados anteriores.

### Perfiles y revisión

El perfil se selecciona manualmente entre general, experimental, observacional, revisión, metodológico, teórico, datos y mixto. Los documentos comparten las mismas tablas y conservan sus encabezados propios.

La detección de secciones es heurística y queda pendiente de revisión. Un encabezado ayuda a localizar contenido; la ficha científica del estudio y el análisis de sintaxis corresponden a desarrollos posteriores. La estructura relacional de esta versión se aplica a `Papers`.

## Archivos de trabajo

| Ubicación | Uso |
| --- | --- |
| `database.db` | Base SQLite del proyecto. |
| `config.json` | Ruta absoluta del dataset seleccionado. |
| `dataset/` | Ubicación local actual de las fuentes; el selector permite elegir otra carpeta. |
| `reports/` | Último informe por proyecto, con archivos procesados e incidencias. |
| `backups/` | Copias de respaldo, incluida la realizada antes de añadir las tablas documentales. |
| `exports/` | Tablas archivadas, separadas por proyecto, paper, estructura, bloque y revisión. |
| `requirements.txt` | Versiones de las dependencias externas. |
| `.gitignore` | Exclusión de entorno virtual y cachés de Python y pruebas. |

La base y la configuración se mantienen junto a `initialize.py`. Por eso mover los módulos a paquetes no cambia la ubicación de los datos y el programa puede iniciarse desde otra carpeta usando la ruta del script.

## Ejecución y menú

Desde la raíz, con el entorno existente:

```powershell
.\.venv\Scripts\python.exe -X utf8 initialize.py
```

Para preparar una instalación nueva con Python 3.11:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

| Opción | Acción |
| --- | --- |
| `1` | Inicializar la base; si existe, solicita confirmación antes de borrarla y recrearla. |
| `2` | Abrir el selector de carpeta y guardar la raíz del dataset. |
| `3` | Mostrar carpetas, subcarpetas y archivos. |
| `4` | Primera pasada: seleccionar un proyecto, extraer texto y localizar tablas, guardando documentos y estructuras. |
| `5` | Consultar los registros y leer el contenido extraído. |
| `6` | Explorar la estructura interna de un paper, sus versiones y su perfil. |
| `7` | Segunda pasada: extraer las tablas indexadas, consultar sus matrices y archivarlas individualmente. |
| `8` | Administrar proyectos registrados: releer todos sus archivos o eliminar el proyecto con respaldo. |
| `0` | Salir. |

La opción `6` puede generar la estructura desde la extracción guardada y aplica la migración aditiva cuando una base existente todavía carece de las tablas documentales.

### Releer o eliminar un proyecto

La opción `8` presenta los proyectos registrados en SQLite, aunque no haya una raíz de dataset seleccionada. Al elegir uno se muestran su nombre, carpeta y cantidades de documentos, estructuras, secciones, bloques, extracciones de tablas y archivados. Después se elige entre releer y eliminar.

**Releer** utiliza `ingest_project(..., force=True)`: vuelve a recorrer la carpeta y procesa todos los archivos actuales, aunque su huella y versión coincidan con las guardadas. La lectura habitual de la opción `4` conserva su reutilización de archivos sin cambios. Se mantienen los IDs de proyecto y documentos, sus campos de revisión y el historial de estructuras y tablas. Una estructura idéntica conserva sus IDs y matrices persistidas; una fuente o interpretación distinta genera otra versión. Un fallo al releer conserva el contenido exitoso anterior. Los archivos que ya no están en la carpeta no se borran automáticamente de SQLite.

**Eliminar** afecta al proyecto seleccionado y a todos sus registros dependientes en SQLite, incluidas las versiones históricas y las revisiones de tablas. Antes de confirmar se muestra el alcance y se exige escribir `ELIMINAR <id>`. La carpeta original del dataset se conserva, y los demás proyectos mantienen sus registros y salidas.

La operación crea `backups/deleted_project_<id>_<fecha_UTC>/` con una copia completa de `database.db` y `respaldo.json`. Las tablas exportadas de `exports/proyecto_<id>/` se trasladan a `exports/` dentro de ese respaldo; el último informe del proyecto se conserva como `informe.json`. Así, las salidas siguen disponibles y una importación posterior puede archivar tablas sin chocar con carpetas anteriores si SQLite reutiliza IDs. Los mapas de página anteriores permanecen en `reports/page_layout`, separados por huellas de fuente y extracción.

El borrado se ejecuta en una transacción y elimina primero los registros hijos. Si falla el respaldo, el SQL o un traslado, se cancela el borrado y se restituyen las salidas ya trasladadas. Las rutas de traslado se comprueban dentro de los directorios de la aplicación. Un cambio concurrente de la base durante el respaldo cancela la operación para permitir revisar el resumen actualizado. La copia de SQLite es de toda la base: una restauración manual debe considerar también los cambios posteriores de otros proyectos y devolver las salidas a las rutas documentadas en `respaldo.json`.

Al volver al menú principal, una relectura marca ese proyecto como activo; eliminar el proyecto activo limpia esa selección.

En una terminal interactiva, cada cambio de menú o vista limpia la pantalla. Los visores de texto y fichas se paginan según la altura disponible, reservando espacio para los comandos. La vista principal de una tabla muestra todos sus registros sin pausas intermedias y permite desplazarse con el scroll de la terminal. Los resultados de inicialización, selección de carpeta, extracción, archivado y revisión permanecen visibles hasta pulsar Enter antes de volver. Los errores tampoco se borran automáticamente. Las salidas redirigidas y las ejecuciones mediante scripts conservan el texto y no añaden pausas.

En el visor PDF, `n` y `p` cambian de página; un número permite saltar; `c` muestra conteos; `r` muestra la salida original anterior al orden por regiones, cuando está disponible; `j` muestra el JSON; `o` solicita abrir el original; `s` abre la estructura de un documento de `Papers`; `m` abre el mapa de regiones y separadores.

En el explorador de estructura, un número selecciona una entrada del índice: un apartado con sus subsecciones o contenido sin encabezado agrupado por página. `b` muestra bloques sin sección; `t`, todos los bloques; `v`, versiones; `p`, perfiles; `g`, generación o actualización.

El explorador abre con una ficha del paper y un índice completo. Los apartados reconocidos muestran sus páginas y bloques, incluidas sus subsecciones. El contenido sin encabezado aparece intercalado mediante entradas como **Página 1 · contenido sin encabezado reconocido**. Esto incluye las páginas anteriores al primer encabezado y los tramos sin asignar entre apartados. Una entrada puede cubrir solo la parte inicial de una página cuando después comienza un apartado reconocido.

Los títulos y datos iniciales también quedan disponibles en el índice. Los grupos formados exclusivamente por cabeceras, pies o metadatos posteriores al comienzo de los apartados se reúnen en una entrada final de elementos de página. Estas entradas son agrupaciones de lectura de los bloques existentes: no crean nombres científicos ni registros nuevos en `Secciones`. Los encabezados originales siguen disponibles en la vista técnica.

La selección numérica abre exactamente los bloques incluidos en la entrada mostrada. Los apartados padres conservan la lectura de sus subsecciones. Cada bloque sin sección figura en una de las entradas adicionales; la unión de todas las entradas cubre los bloques de la versión elegida, también al consultar versiones históricas. Este ajuste funciona con los datos ya guardados y no requiere releer el PDF.

`f` busca texto en todos los bloques de la versión seleccionada y `k` permite filtrar por tipo, por ejemplo párrafos, tablas o referencias. La vista normal presenta el contenido como lectura continua, con un encabezado por apartado. `d`, en el índice, alterna entre lectura y bloques técnicos; estos últimos conservan las fichas individuales, IDs de SQLite, encabezados originales, confianza, fuente, coordenadas y posiciones de caracteres.

En lectura, los fragmentos superpuestos a una tabla se agrupan en una referencia única a esa tabla: título, página, dimensiones y estado. Su matriz completa se consulta en la opción `7`. Se reutiliza su ficha guardada cuando está disponible; leer una sección no inicia una extracción. Las notas de la ficha se presentan aparte. Si la segunda pasada está pendiente, una nota explícita situada debajo de una tabla puede separarse por posición, únicamente para la presentación. Los fragmentos tabulares sin una región asociada en la selección permanecen visibles en un apartado propio. Las cabeceras, pies y metadatos también se conservan aparte.

Una palabra cortada con guion discrecional puede continuar después de una tabla o en la página siguiente. La lectura reconstruye esa continuidad cuando los bloques pertenecen a la misma sección y no se ha omitido texto intermedio. Las continuaciones de oración requieren posición compatible y comienzo en minúscula. Los saltos entre páginas no contiguas o secciones distintas se conservan. Esto permite leer `Fram` seguido de `ingham` como `Framingham` sin intercalar celdas ni notas. Los guiones visibles de final de línea solo se retiran si la forma unida aparece en el propio documento y la forma con guion carece de esa evidencia; se conservan los compuestos y los casos dudosos.

Cada pantalla de contenido conserva el título de la selección. Enter avanza y `q` vuelve a sus opciones. Estas reglas afectan exclusivamente a la presentación: no modifican los textos, conteos, secciones, tablas, extracciones ni archivados guardados en SQLite.

Los conteos de palabras del PDF comparan la capa de texto con el campo de texto extraído. Las imágenes requieren OCR y las diferencias de conteo pueden deberse a la separación de palabras. Las incidencias de extracción quedan disponibles para revisión.

### Trabajar una tabla del paper

1. Ejecutar la opción `4` para crear el índice, incluso si el proyecto tenía una extracción de la versión anterior.
2. Entrar en la opción `7` y seleccionar un paper. Se muestran página, dimensiones del índice, estado y archivados. Elegir una tabla pendiente ejecuta su segunda pasada; `x` procesa las pendientes o fallidas del paper. Las completas se reutilizan. `v` permite consultar otra versión de la estructura guardada.
3. La vista normal muestra el cuerpo completo: todas sus filas y columnas, sin el límite de ocho filas ni pausas de paginación. Se aprovecha todo el ancho de la terminal y los encabezados se muestran completos en varias líneas. La información superior se reduce al título, página, dimensiones y avisos; la ficha `f` conserva los detalles del proyecto, estructura y procedencia. Si la tabla supera la altura de la ventana, se recorre con el scroll de la terminal. En ventanas demasiado estrechas para la cuadrícula se usan fichas por fila, conservando todas las columnas. `t` vuelve a mostrar la tabla completa y `d` alterna entre el cuerpo y la matriz original del índice. Las filas de título y encabezado no se cuentan como registros de datos.
4. Consultar `f` para leer la ficha completa: título, sección, encabezados, cuerpo provisional, notas, unidades y verificación. `m` muestra incidencias y procedencia; `o` solicita abrir el PDF original en la página correspondiente.
5. Usar `e` para archivar exclusivamente esa tabla con su matriz persistida y su ficha. `h` recupera un archivado de la misma tabla; `a` prepara la ficha actual desde el resultado guardado; `i` solicita abrir el recorte PNG de un archivado; `s` permite registrar el estado y la nota de revisión manual. `0` vuelve a la lista.

Esta opción usa las regiones y celdas de la primera pasada; no vuelve a detectar tablas ni ofrece edición de coordenadas. Una matriz ya persistida puede visualizarse y archivarse aunque el PDF original deje de estar disponible; en ese caso se informa de la ausencia del recorte. Una tabla pendiente sí necesita el PDF original para extraer sus valores.

Cada revisión se guarda en:

```text
exports/proyecto_<id>/paper_<id>/estructura_<id>/bloque_<id>/revision_<n>/
├── tabla.json
├── ficha.json
├── tabla.csv
├── tabla.xlsx
├── original.png
└── manifiesto.json
```

- `tabla.json` conserva la matriz del índice, la extracción reconstruida, `tabla_organizada`, su ficha y su procedencia, incluidos valores `null`, cadenas vacías y tipos de celda.
- `ficha.json` conserva por separado la organización propuesta, las comprobaciones y sus referencias al texto y a las celdas.
- `tabla.csv` contiene una fila de encabezados y las filas del cuerpo, con codificación UTF-8 con BOM y celdas entre comillas. El título y las filas sin clasificar permanecen en JSON. Los saltos de línea internos permanecen dentro de la celda.
- `tabla.xlsx` contiene las hojas **Tabla**, **Origen** y **Ficha**. Tabla contiene encabezados y cuerpo; Ficha conserva el título, sección, clasificación de filas, grupos de encabezados, notas e incidencias. Los textos permanecen como texto literal para conservar ceros iniciales y evitar convertirlos en fórmulas.
- `original.png` es el recorte de referencia del PDF, generado a 160 ppp.
- `manifiesto.json` identifica fuente, página, región, método, revisiones, incidencias y huellas SHA-256 de los archivos exportados. El estado de revisión incluido en los archivos corresponde al momento del archivado; el estado actual se consulta en SQLite.

CSV y Excel pueden mostrar igual una cadena vacía y un valor nulo; `tabla.json` conserva la distinción. Si falta el PDF original o no puede generarse Excel, se archivan los formatos disponibles y se registra el resultado como parcial. Un fallo de escritura cancela la operación y revierte su registro. La actualización de esquema es aditiva y preserva los registros existentes.

Las celdas que superan los 32767 caracteres permitidos por Excel impiden generar ese formato, en lugar de truncar su contenido. JSON y CSV conservan los datos y el manifiesto registra la incidencia.

Cada entrada representa una región de una página. Las tablas se trabajan por separado, incluidas las continuaciones. Las celdas agrupadas se reconstruyen solo cuando hay evidencia espacial suficiente; en los demás casos se conservan y se señalan para revisión. La separación en etapas no garantiza una reconstrucción perfecta. No se combinan tablas ni se aplica OCR o corrección automática de valores. Si el índice no contiene tablas, se informa sin iniciar otra detección.

## Verificación y mantenimiento

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -v
```

`test_pipeline.py` cubre formatos, persistencia y visores. `test_structure.py` cubre migración aditiva, jerarquías, referencias al texto fuente, claves foráneas, versiones y consulta de bloques. `test_table_structure.py` comprueba las asociaciones de contexto, encabezados, unidades y notas, incluidos casos ambiguos y referencias exactas al texto. `test_tables.py` cubre consulta de tablas guardadas sin nueva detección, archivado independiente, rechazo de matrices o fichas alteradas, navegación, exportación completa y parcial, ceros iniciales, integridad de archivos, compatibilidad con archivados anteriores, claves foráneas y reversión ante errores.

`test_two_pass.py` comprueba el índice sin matrices, la lectura por regiones sin nueva detección, la reutilización, los reintentos, la reanudación tras interrupciones, la verificación de fuentes, las revisiones de PDF, la compatibilidad con extracciones históricas, la migración aditiva y el menú completo.

`test_table_grid.py` reproduce filas agrupadas, títulos y encabezados comunes a varias columnas. Comprueba la cobertura del texto, los casos ambiguos, la vista de cuerpo y original, las exportaciones organizadas y la conservación de versiones anteriores.

`test_table_headers.py` cubre árboles de tres y cuatro niveles, etiquetas independientes multilínea, medidas compartidas, hojas ausentes, contradicciones, filas vacías y exportación con los valores del cuerpo intactos.

`test_table_segments.py` reproduce encabezados mezclados con modelos y variables en una fila física. Comprueba las asociaciones de medidas, la conservación de nulos, cadenas vacías y ceros iniciales, el rechazo de evidencia insuficiente, la prioridad del detector anterior y el recorrido PDF → caché → consola → JSON/CSV/Excel, sin nueva detección ni modificación de las matrices guardadas.

`test_console_navigation.py` comprueba la limpieza de la terminal, el uso de su altura, las pausas para resultados y errores, y la conservación de salidas redirigidas.

`test_structure_reading.py` reproduce un párrafo interrumpido por una tabla, sus notas y un cambio de página y columna. Comprueba la lectura continua, la vista técnica íntegra, las tablas pendientes, la conservación de fragmentos sin matriz, la separación de resultados de búsqueda no contiguos, los guiones con evidencia documental, los anchos de terminal y la repetición del título al paginar.

`test_page_regions.py` comprueba páginas de seis áreas, columnas sin separadores, máscaras reutilizadas, trazos cubiertos, imágenes lineales, protección de tablas y gráficas, títulos que atraviesan columnas, texto sin geometría, rotación, consulta de extracciones anteriores y exportación de mapas y recortes con procedencia. Verifica que cada línea esté asignada una sola vez y que el texto fuente y los conteos se conserven.

`test_regional_reading.py` reproduce bloques que mezclan resumen y capitular, columnas intercaladas, títulos y autores compartiendo bloque, encabezados multilínea y mapas incompletos. Comprueba el orden del texto, la clasificación de metadatos, la coincidencia de los visores y la cobertura exacta del texto fuente con sus offsets y regiones.

También reproduce un resumen OCR con `ABSTRACT` en el mismo renglón, una continuación después de `APOE-`, tamaños fluctuantes dentro de un párrafo y dos renglones de título con tamaños diferentes. Verifica que el resumen tenga una sola sección, que los métodos principales no sean su hijo y que se conserven los encabezados legítimos y cada carácter fuente. `test_structure_reading.py` comprueba la continuidad visual de un párrafo con guion entre cajas OCR ligeramente solapadas.

`test_document_index.py` reproduce un artículo cuyos primeros encabezados aparecen en la página 4. Comprueba el acceso numérico a las páginas 1–3 y al comienzo de la 4, la cobertura de todos los bloques, los documentos sin encabezados, las subsecciones, las versiones históricas y los anchos de consola.

`test_project_manager.py` comprueba la relectura forzada, la conservación de revisiones y contenido ante fallos, el borrado con estructuras jerárquicas y tablas archivadas, el aislamiento entre proyectos, los respaldos, la reversión por errores de SQL o traslados, la cancelación y la importación posterior sin colisiones de carpetas.

Para mantener la organización:

1. Añadir un lector nuevo en `extractors/` y registrarlo en `dispatcher.py`; declarar su dependencia cuando corresponda.
2. Mantener las consultas y migraciones en `storage/`, y la coordinación de procesos en `services/`.
3. Concentrar la detección documental en `structure/` y el formato de presentación en `ui/`.
4. Revisar `EXTRACTOR_VERSIONS` cuando cambie la extracción y `DETECTOR_VERSION` cuando cambie la interpretación estructural, para que el control de versiones refleje el algoritmo utilizado.
   Revisar también `TABLE_STRUCTURE_VERSION` cuando cambien las reglas de organización de tablas.
   `TABLE_EXTRACTION_VERSION` identifica las reglas de lectura de celdas de la segunda pasada.
5. Actualizar este documento cuando cambien las carpetas, responsabilidades, relaciones de datos o acciones del menú.
