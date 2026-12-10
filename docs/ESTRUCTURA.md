# Estructura del proyecto y decisiones de organización

Actualizado: 9 de diciembre de 2026.

El proyecto permite seleccionar un dataset, extraer un proyecto científico a la vez, guardar sus archivos en SQLite y explorar la estructura interna de sus papers. Los PDF registrados en `Papers` se procesan en dos pasadas: primero se extraen el texto y las ubicaciones de tablas; después se leen las celdas de esas regiones. Cada tabla se consulta y archiva por separado. El código está separado por responsabilidades para incorporar nuevos formatos, mejorar la detección documental y ampliar las consultas de consola de forma independiente.

La opción `9` implementa la fase 1 de extracción de afirmaciones con alcance configurable, la fase 2 de verificación provisional y la fase 3 de revisión complementaria. La primera envía juntas las partes elegidas con un único índice por solicitud. La segunda recupera bloques asociados y conserva veredictos y citas. La tercera agrupa los bloques pendientes en lotes, guarda hallazgos con su procedencia individual y propone relaciones mediante búsquedas locales. Extracción y verificación tienen indicadores independientes.

La opción `10` implementa la fase 5: expedientes por paper en JSON y HTML, con índice de colección, métricas, citas y pendientes. Consulta exclusivamente los datos guardados y genera versiones nuevas en `outputs/`, sin llamadas a IA ni modificaciones en SQLite. También se puede abrir con `o` desde el menú del paper, la fase 2 y la revisión complementaria.

El paquete de publicación incluye código, pruebas y documentación. `dataset/`, las bases SQLite, sus archivos auxiliares, `backups/`, `reports/`, `exports/` y `outputs/` corresponden a la instalación local. `start.bat` y `start.sh` crean el entorno virtual y ejecutan el launcher, que inicializa los directorios y el esquema. Se conserva la inicialización manual desde la opción `1` del menú avanzado. Para publicar sin bases de datos de commits antiguos, usa el paquete de código como raíz de un repositorio nuevo.

## Launcher de revisión

Ejecuta `python launcher.py` desde el entorno del proyecto. Usa `8` para configurar el dataset, los papers, el alcance y la IA paso a paso. También puedes cambiar cada parte desde el menú. `1` cambia el dataset, `2` elige los papers, `3` cambia el alcance y `5` activa o desactiva la revisión complementaria. El alcance inicial es la primera página. Los proyectos se descubren por `paper.pdf`. El alcance manual usa los IDs de la estructura guardada. Cada cambio se guarda en `launcher.json`. `7` abre el menú de `initialize.py` con la configuración del launcher.

`4` abre el flujo guiado de cada paper. Primero se lee el PDF y se extraen las matrices. El launcher abre las tablas pendientes una por una: `1` abre la página original, `2` muestra la matriz, `3` muestra encabezados y avisos, `4` registra la aprobación tras comparar la tabla y `0` pausa. La aprobación se conserva en SQLite y corresponde a esa matriz. Una matriz con valores cambiados vuelve a quedar pendiente. Si faltan matrices por errores de extracción, puedes pausar o continuar con las disponibles. Después se solicita confirmación antes de la primera llamada nueva de IA del paper, se pueden leer las afirmaciones extraídas y se guía la verificación, la revisión complementaria si está activada y la exportación. Se puede abrir el informe HTML desde el resumen final.

En **`6` → `2`** puedes ingresar una clave oculta para la sesión o guardarla en el almacén nativo. En Windows se usa el [Administrador de credenciales](https://learn.microsoft.com/en-us/windows/win32/api/wincred/nf-wincred-credwritew). En otros sistemas se utiliza un backend nativo de [keyring](https://keyring.readthedocs.io/en/stable/). También se puede usar la variable de entorno indicada en el perfil. Gemini conserva la lectura de `.env` para su endpoint oficial. El JSON de preferencias guarda la referencia a la credencial y permite usar perfiles separados con `--config ruta.json`. Para un servidor compatible local sin autenticación, indica `-` en el nombre de la variable de entorno.

**`6` → `3`** o `python launcher.py --check` comprueban la conexión con una generación corta de JSON de prueba que puede consumir tokens. `python launcher.py --run` conserva el modo desatendido y procesa la selección guardada. Devuelve código 0 al completar, 1 si hay errores o resultados parciales, y 130 si se interrumpe. El launcher valida dependencias de los formatos presentes y prepara el esquema en modo aditivo. Antes de la primera generación nueva comprueba la conexión. Cuando todo está guardado, puede exportar expedientes sin usar el proveedor.

`services/automatic_review.py` reutiliza la ingestión, la estructura interna, la extracción de tablas, la extracción de afirmaciones y la verificación provisional. Si se activa la revisión complementaria, procesa los bloques pendientes y vuelve a verificar las afirmaciones nuevas o las que tengan evidencia actualizada. SQLite conserva los intentos, citas y hallazgos. Una nueva ejecución con la misma configuración reusa los resultados vigentes y puede recuperar respuestas ya pagadas cuya validación local ahora es exitosa. Un error en un paper queda registrado y se continúa con los demás.

La carpeta de salida recibe el índice HTML y expedientes JSON/HTML de los análisis seleccionados, junto con `ejecucion_<id>.json` y `ejecucion_<id>.jsonl`. El resumen incluye coberturas, consumo nuevo y costos estimados. La prueba de conexión se contabiliza por separado. Las tarifas se configuran en USD por millón de tokens. La referencia existente de Gemini está disponible para su modelo y endpoint registrados. Las tarifas o contabilidades faltantes se presentan como N/D. Se reintentan rechazos explícitos por cuota y, para Anthropic, saturación. El plazo total cubre también esos reintentos.

`ia_integration/providers.py` implementa el contrato compartido por [OpenAI Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create), [Anthropic Messages](https://platform.claude.com/docs/en/api/messages/create), [Mistral Chat Completions](https://docs.mistral.ai/api/endpoint/chat), [Gemini generateContent](https://ai.google.dev/api/generate-content) y servidores compatibles con OpenAI. Para los modelos que emplean su propia temperatura, elige `auto`. Los compatibles permiten configurar `response_format` y el campo del límite de salida. Las respuestas pasan por los mismos validadores de afirmaciones, citas y evidencia que el menú avanzado.

## Árbol actual

```text
Robotix Hackathon/
├── initialize.py
├── launcher.py
├── requirements.txt
├── .gitignore
├── .env.example
├── .env                    # Configuración privada local, excluida de Git
├── config.json
├── database.db
├── docs/
│   └── ESTRUCTURA.md
├── ia_integration/
│   ├── __init__.py
│   ├── client.py
│   ├── providers.py
│   ├── analysis.py
│   ├── complementary.py
│   ├── table_evidence.py
│   └── logical_verification.py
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
│   ├── automatic_review.py
│   ├── ingestion.py
│   ├── project_service.py
│   ├── review_report.py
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
│   ├── review_report_viewer.py
│   ├── structure_viewer.py
│   ├── structure_reading.py
│   └── table_viewer.py
├── tests/
│   ├── test_table_evidence.py
│   ├── test_logical_verification.py
│   ├── verification_fixtures.py
│   ├── test_review_reports.py
│   ├── test_complementary_batches.py
│   ├── test_complementary_review.py
│   ├── test_extraction_scope.py
│   ├── test_claims_migration.py
│   ├── test_project_browser.py
│   ├── test_ia_phase1.py
│   ├── test_ia_phase2.py
│   ├── test_ia_integration.py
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
├── runtime/
│   └── ia/                 # Bloqueos temporales de solicitudes activas, fuera de Git
├── exports/
├── outputs/                # Expedientes JSON/HTML de fase 5, fuera de Git
├── .venv/
└── __pycache__/
```

`dataset/`, `reports/`, `backups/` y `exports/` contienen las fuentes, informes de extracción, respaldos y tablas archivadas. `outputs/` conserva los expedientes de revisión y sus versiones; estos archivos constituyen instantáneas independientes de la base de datos. `runtime/ia/` contiene bloqueos temporales de ejecución, excluidos de Git; no guarda claves ni contenido científico. `.venv/` contiene el entorno Python. Los directorios `__pycache__/` se generan automáticamente y también pueden aparecer dentro de los paquetes.

## Responsabilidades y razones

| Ubicación | Responsabilidad | Por qué está separada |
| --- | --- | --- |
| `initialize.py` | Entrada del programa, menú principal, inicialización de SQLite y selección de la carpeta raíz. | Mantiene un comando de ejecución reconocible. Las rutas de la base y la configuración se calculan desde este archivo. |
| `extractors/` | Lectura de cada formato y conversión a una salida JSON común. | Cada biblioteca tiene reglas y limitaciones distintas; un lector puede ampliarse sin mezclarlo con SQL o menús. |
| `services/` | Coordinación del recorrido, extracción, guardado y generación de estructuras. | Reúne el flujo de trabajo y permite reutilizarlo desde otra interfaz en el futuro. |
| `storage/` | Esquema, consultas, transacciones y persistencia. | Centraliza las reglas de integridad, la identificación de archivos y la conservación de versiones. |
| `structure/` | Detección de secciones, organización de bloques y orden de lectura. | La organización del documento constituye una capa propia, que puede mejorar conservando la procedencia del contenido. |
| `ia_integration/` | Cliente Gemini, fases 1 y 2, control lógico y revisión complementaria. | `client.py` concentra HTTPS y consumo; `analysis.py` coordina los flujos; `complementary.py` reúne la revisión reanudable y búsqueda local; `logical_verification.py` define el contrato y las restricciones contra razonamientos circulares; `table_evidence.py` selecciona las matrices existentes y reconstruye las referencias a sus celdas. |
| `ui/` | Presentación e interacción en consola. | El ajuste de párrafos, columnas y tablas se aplica a la visualización; los datos fuente siguen disponibles para comparación. |
| `tests/` | Pruebas de extracción, almacenamiento, migración, navegación y trazabilidad. | Permite comprobar los cambios con bases temporales y casos controlados. |
| `docs/` | Documentación de la organización y sus decisiones. | Conserva dentro del proyecto el contexto necesario para mantenerlo. |
| `outputs/` | Expedientes e índices JSON/HTML generados localmente. | Mantiene los informes versionados separados del código, del dataset y de la base operativa. |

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

En `ui/`, `dataset_structure.py` muestra el árbol del dataset; `database_viewer.py` permite leer archivos extraídos y explorar las tablas SQLite relacionadas con un proyecto; `structure_viewer.py` permite explorar secciones, bloques, perfiles y versiones. `structure_reading.py` prepara su vista de lectura continua, separada de los menús y de la clasificación persistida. `page_layout_viewer.py` muestra regiones y separadores, permite leer una subparte o abrir su mapa y recorte. `table_viewer.py` permite seleccionar una tabla de la extracción guardada, recorrer sus filas y columnas y archivarla individualmente. `console_formatting.py` adapta párrafos, paneles y tablas al ancho de la terminal.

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
| `AnalisisSemanticos` | Intentos de análisis: estructura, proveedor, modelo, versión de instrucciones, entrada, respuesta, consumo informado, incidencias y estado. |
| `Afirmaciones` | Registro único: UUID, análisis, estructura, ID del modelo, afirmación, fragmento literal de página 1, offsets y utilidad. `formato` distingue fase 1 de registros históricos conservados en `datos_historicos`. |
| `BloquesCandidatosAfirmacion` | Candidatos de la fase 1 con pertinencia pendiente o revisada; no son evidencias verificadas. |
| `VerificacionesAfirmacion` | Intentos individuales de fase 2: afirmación y estructura, pasada, modelo, contexto, respuesta original, veredicto provisional, justificación, limitaciones, faltantes, consumo y errores. |
| `RevisionBloques` | Seguimiento por intento y bloque enviado: Pendiente/Revisado/Error e indicador de uso como evidencia. |
| `CitasVerificacion` | Fragmentos literales aceptados, offsets Unicode y relación con el bloque consultado de una verificación. |
| `ExtraccionesBloqueIA` | Seguimiento de cada bloque y pasada, vinculado a la solicitud compartida. Conserva también los intentos históricos que tenían una llamada propia por bloque. |
| `OrigenesAfirmacion` | Todos los fragmentos de procedencia de una afirmación consolidada: intento, ID local de respuesta, bloque y offsets. |
| `SolicitudesExtraccionIA` | Una fila por llamada real de extracción: lote, bloques enviados, respuesta original, incidencias, consumo, costos y estado. |

`Secciones.padre_id` expresa la jerarquía de subsecciones. `Bloques.seccion_id` puede ser nulo: el texto que no se logra asignar conserva su identidad y procedencia. Las claves foráneas compuestas impiden relacionar un bloque o una sección hija con una sección de otra estructura.

### Extracción y estructura documental

El JSON de `contenido` conserva la extracción del archivo. La estructura relacional organiza esa información para consultarla por sección, tipo de bloque o página.

Cada versión de `EstructurasPaper` guarda:

- El `paper_id`, la huella del PDF y la huella de la extracción utilizada.
- La versión del detector y una copia del JSON fuente en `fuente_json`.
- El título sugerido, el perfil del documento y el estado de revisión.

Cada bloque textual incluye `origen`, `inicio_caracter` y `fin_caracter`. Los offsets son índices de caracteres Unicode de Python, con inicio inclusivo y fin exclusivo, dentro del texto señalado por `origen`. Esto permite volver al fragmento exacto que sustentará una futura vinculación de sintaxis.

### Identificación de afirmaciones con Gemini

El flujo actual usa `fase1.lotes.2`: envía todo el alcance seleccionado junto en una solicitud, con los IDs de los bloques y un índice completo. Si no cabe en el límite configurado, lo divide en lotes grandes. Primera página es el alcance predeterminado y la opción `6` permite generar previamente la estructura. No relee el PDF, extrae matrices ni interpreta imágenes. Los formatos anteriores `fase1.0`, `fase1.bloques.1` y `fase1.lotes.1` conservan su historial, fragmentos, consumo y lectores, sin convertir sus registros ni reenviarlos. La ruta de primera página sin configuración utiliza `fase1.1` con el mismo criterio científico de extracción.

#### Criterio consistente de extracción

`CLAIM_EXTRACTION_CRITERIA` define un criterio común para las dos rutas de fase 1: **una afirmación por resultado científico independiente**. Recorre el texto seleccionado e incluye resultados cuantitativos, cualitativos, descriptivos, comparativos, asociativos o teóricos y conclusiones comprobables, también secundarios, negativos o no significativos. Los resultados con diferentes modelos, ajustes, poblaciones, periodos, comparadores o desenlaces se separan. La estimación, las cifras de los grupos, las unidades, el intervalo y el valor P de una misma comparación permanecen juntos.

Una conclusión compuesta se divide si sus partes pueden evaluarse independientemente; por ejemplo, capacidad predictiva y mejora de predicción son dos proposiciones distintas. Una conclusión general no sustituye resultados específicos. Solo se agrupan repeticiones del mismo resultado con las mismas condiciones; se conservan cifras, incertidumbre y limitaciones, sin inferir ausencia de efecto a partir de falta de significación. Se permite compartir un fragmento literal entre varias afirmaciones independientes. Los metadatos, objetivos, hipótesis o pasos metodológicos por sí solos no se convierten en hallazgos.

La IA revisa dentro de su misma respuesta si omitió resultados o fusionó modelos; no se añade otra llamada ni se fija una cantidad de afirmaciones. El esquema JSON y la validación literal mantienen su forma. Este criterio reduce la ambigüedad de la selección, pero su cumplimiento semántico depende del modelo y no demuestra exhaustividad. Las versiones nuevas distinguen el criterio de las extracciones previas; los resultados y verificaciones ya guardados permanecen consultables. No se incorpora comparación entre extracciones ni un nuevo indicador de cobertura de afirmaciones.

`ia_integration/client.py` conserva una solicitud HTTPS a Gemini mediante `urllib` y `json` de la biblioteca estándar. Lee `GEMINI_API_KEY`, `GEMINI_MODEL` y `GEMINI_TIMEOUT_SECONDS` desde el `.env` situado junto a `initialize.py`; el entorno existente tiene prioridad. El modelo inicial es `gemini-3.8-flash`. La plantilla `.env.example` se comparte sin credenciales y el archivo privado queda fuera de Git. El lector admite comentarios, comillas y UTF-8 con o sin BOM, sin ejecutar contenido ni expandir variables. Las credenciales solo viajan en una cabecera HTTPS.

`ia_integration/analysis.py` reúne contexto, esquema, validación, guardado, revisión, historial y seguimiento de las fases 1 y 2. `complementary.py` añade la fase 3 reutilizando su transporte, bloqueos, contador de consumo y verificación. La fase 1 mantiene su alcance de texto e índice. La fase 2 incorpora matrices guardadas relacionadas mediante `table_evidence.py`; conserva el lector histórico y trabaja con SQLite sin enviar el PDF original.

`prepare_extraction_context()` resuelve el alcance y guarda configuración, contrato, índice, textos originales y plan de lotes en `AnalisisSemanticos.entrada_json`. `_extraction_batch_context()` construye una entrada con `bloques`, una lista compacta de `bloque_id` y `texto`, y un solo `indice_bloques`. El índice incluye IDs, páginas, tipos y secciones de toda la estructura; `secciones` aporta nombres y jerarquía. Coordenadas, offsets y demás metadatos se conservan localmente en las instantáneas. No se duplican en cada texto ni se envían datos externos al alcance elegido.

La respuesta tiene exclusivamente esta estructura:

```json
{
  "afirmaciones": [
    {
      "id": "A1",
      "afirmacion": "El estudio informa de una asociación.",
      "fragmento_original": "We observed an association.",
      "bloques_relacionados": []
    }
  ]
}
```

El ejemplo ilustra el formato, que se conserva en cada respuesta: el fragmento debe existir en uno de los bloques enviados. El ID del modelo A1, A2, etc. es único dentro de esa respuesta. La consolidación asigna un UUID global y un ID A1, A2, etc. dentro del análisis; el ID local del modelo se conserva en cada procedencia y en el JSON original. No se exigen títulos, tipos de hallazgo, descripciones de evidencia ni veredictos científicos.

Se comprueban la forma exacta, tipos, campos requeridos, IDs únicos, afirmaciones no vacías y una lista de enteros únicos para candidatos. El decodificador rechaza claves JSON duplicadas y constantes no válidas como NaN. Cada fragmento debe coincidir de manera exacta e inequívoca con el texto original de uno de los bloques enviados, incluidos espacios, saltos y símbolos; la fase 1 no corrige OCR ni aplica la localización tolerante a maquetación de la fase 2. Los offsets Unicode son relativos al bloque, con inicio inclusivo y fin exclusivo. Los análisis históricos mantienen sus offsets relativos a `primera_pagina.texto`.

Todo candidato debe existir en el índice enviado de la misma estructura. `[]` es válido y no indica error ni falta de evidencia. La existencia se valida por código; la pertinencia semántica y la utilidad no se dan por demostradas. Empiezan como `pendiente` y pueden revisarse en consola. No se realizan llamadas adicionales para evaluarlas.

#### Configurar el alcance y procesar bloques

En `9 → paper → a` se marcan partes completas del documento con casillas `[x]` y `[ ]`: `1` primera página, `2` abstract, `3` resultados, `4` discusión, `5` conclusiones y `6` documento completo. Primera página está marcada inicialmente. Un número marca o desmarca esa parte; varios separados por comas marcan todas las partes indicadas sin borrar las demás. La selección activa y la cantidad de bloques únicos se muestran después de cada cambio. `t` marca las cinco partes principales disponibles; `l` limpia la selección; `g` o Enter guarda y `0` cancela conservando la configuración anterior. Las secciones no disponibles se indican y no pueden añadirse. No es necesario elegir IDs de bloques para usar estas combinaciones.

`b` abre la selección avanzada opcional de bloques individuales. Acepta IDs SQLite como `3822, ID4257`, y `i` permite ver el índice; no se utilizan las claves internas B0001. Dentro de esa opción, `0` quita los bloques individuales y Enter los conserva. Las partes completas y los bloques avanzados pueden combinarse, conservando la eliminación de duplicados. La opción avanzada queda separada de las casillas principales.

Las selecciones por sección utilizan su categoría y todas sus subsecciones. Si hay varios apartados de la misma categoría, se incluyen todos. Las combinaciones se resuelven como una unión de IDs únicos ordenados por su posición documental: primera página + abstract no vuelve a enviar bloques compartidos. Los IDs de otra estructura y las selecciones no disponibles se rechazan. Los bloques vacíos permanecen en el índice y se registran como sin texto, pero no generan una llamada. Un alcance sin texto no se envía. Si la primera página no es legible, puede elegirse otro alcance disponible sin sustituir silenciosamente esa página.

`run_scoped_extraction()` envía una generación para toda la selección cuando cabe. `_plan_extraction_batches()` mide el JSON exacto que acepta el cliente, con el mismo escapado Unicode y separadores. Solo cuando excede `MAX_INPUT_CHARACTERS` (250.000 por defecto), empaqueta los bloques en lotes grandes en orden documental. No repite ni pierde bloques, no corta su texto y no lo trunca. Cada lote lleva una sola copia del índice. Si un bloque o el índice no pueden caber, se informa antes de solicitar una generación.

Antes de confirmar se muestran solicitudes pendientes, bloques seleccionados, entrada prevista total y costo de entrada. La previsión usa las solicitudes agrupadas reales: una selección con 959 bloques puede ser una sola llamada. El tope de salida se multiplica por solicitudes, no por bloques. `c` cuenta la entrada con `countTokens` una vez por lote pendiente, sin generar afirmaciones. El programa explica cuando ha sido necesario dividir el contenido y por qué; un cambio de selección o fuente después de confirmar impide continuar con ese contexto.

`n` reutiliza un análisis completo del mismo alcance, modelo, estructura y contrato. Si quedó incompleto, solicita confirmar la continuación y omite los lotes completados. Un reintento crea una nueva pasada de solicitud y de los bloques de ese lote, conservando respuestas y consumo anteriores. `r` crea otro análisis. La secuencia se detiene ante un error o interrupción. Un JSON parcial guarda las propuestas aceptadas y las incidencias; sus bloques requieren revisión y no cuentan como completados. Una lista de afirmaciones vacía puede completar correctamente un lote.

`recover_interrupted_analyses()` comprueba el bloqueo del análisis y el de cada solicitud. Tras un cierre brusco marca como errores las solicitudes sin bloqueo y sus bloques asociados, sin reenviar ni suponer consumo cero. Los lotes restantes quedan pendientes de continuación manual. También recupera los intentos históricos por bloque. Un bloqueo activo impide duplicar la ejecución, incluso con `r`. Una respuesta tardía no puede recrear un análisis eliminado ni modificar otro que reutilice su ID numérico.

#### Consolidación y procedencia

`_claim_key()` agrupa afirmaciones de texto coincidente al reducir secuencias de espacios e ignorar mayúsculas. No elimina cifras, puntuación, símbolos ni negaciones. Las paráfrasis o variantes con otro enunciado se mantienen separadas: esta consolidación es textual, no un juicio de equivalencia semántica y no requiere otra llamada de IA.

Una afirmación agrupada permanece como una fila en `Afirmaciones`. El JSON de la IA mantiene `id`, `afirmacion`, `fragmento_original` y `bloques_relacionados`. Se localiza el fragmento literalmente en los bloques enviados; si aparece de forma inequívoca en varios bloques, se conservan todos esos orígenes. No se concatenan bloques para fabricar una cita y una coincidencia ambigua dentro de un bloque se rechaza. `OrigenesAfirmacion` conserva fragmentos, offsets, bloques e ID local de respuesta. Cada origen apunta al seguimiento del bloque, vinculado a la solicitud original. El JSON original se guarda una vez por llamada; el principal conserva su primer fragmento y los candidatos se unen sin sobrescribir revisiones manuales.

En el resultado, `j` abre el JSON consolidado con el formato actual; `x` muestra cobertura, bloques, estados y pasadas. Desde `x`, un ID de intento abre su respuesta original y su consumo. Las fichas muestran todas las procedencias, su página real y la sección correspondiente. `f` abre la fase 2, que recibe también `fuentes_originales` para las afirmaciones de este formato y comprueba cada referencia contra su bloque y el JSON original del intento. Las fuentes de análisis históricos continúan referidas a su primera página. Nuevas procedencias cambian el contexto de verificación: se conservan los veredictos previos como historial y se distinguen de los vigentes.

#### Coberturas independientes

La cobertura de extracción de la selección es `bloques únicos completados / bloques con texto seleccionados × 100`. También se muestra la cobertura documental de extracción: `bloques únicos completados / todos los bloques de la estructura × 100`. Los parciales, errores, pendientes y bloques sin texto no aumentan esos numeradores. Por ello, completar todos los bloques legibles puede llegar al 100% de la selección sin implicar el 100% del documento.

La cobertura de verificación sigue contando bloques únicos declarados como consultados en respuestas de fase 2 validadas, con contexto vigente. Extraer una afirmación o un bloque no lo marca como verificado. La pantalla de fase 2 presenta la cobertura de extracción en un cuadro independiente y permite abrir la revisión complementaria con `c`.

`SolicitudesExtraccionIA` registra cada llamada real una sola vez, junto con sus bloques, respuesta original, incidencias y contabilidad. `ExtraccionesBloqueIA.solicitud_extraccion_id` permite que cientos de bloques compartan esa solicitud sin duplicar respuesta ni costos. El campo se añade de forma nullable para conservar los intentos antiguos, cuyo JSON y consumo siguen en la fila de bloque. Los acumulados suman solicitudes nuevas, llamadas históricas y verificaciones; excluyen contenedores, pendientes y seguimientos enlazados ya contados. Los desconocidos continúan N/D. La eliminación respaldada incluye primero procedencias y seguimientos y luego solicitudes, sin afectar otros proyectos.

Para compatibilidad, `run_analysis()` sin `configuration` conserva el contrato antiguo de una sola primera página. El menú utiliza `configuration` y el flujo por bloques. Con el alcance predeterminado, `n` puede abrir un resultado histórico ya pagado si no existe uno por bloques; no inventa cobertura retrospectiva. `r` permite iniciar el formato nuevo sin modificar aquel historial.

`Afirmaciones` guarda UUID global, ID del modelo, enunciado, fragmento, offsets y utilidad. `BloquesCandidatosAfirmacion` relaciona cada afirmación con sus candidatos y su pertinencia, mediante claves foráneas compuestas que impiden mezclar estructuras. Esta tabla sigue separada porque una afirmación puede tener varios candidatos, cada uno con su revisión. Una ubicación candidata no es una cita que sustente o verifique una afirmación.

El esquema actual tiene **22 tablas**: las 18 de estructura, extracción y verificación existentes, tres de revisión complementaria por bloque y una de solicitudes complementarias por lote. Se crean de forma aditiva, con respaldo previo cuando existen análisis persistidos. La columna nullable `RevisionesComplementarias.solicitud_revision_id` enlaza los bloques de un lote y conserva los registros individuales anteriores. No se reescriben respuestas, afirmaciones, costos ni verificaciones anteriores.

Los registros del enfoque antiguo reciben `formato=historico` y un UUID estable derivado de la solicitud y el ID anterior. `datos_historicos` conserva íntegramente la fila antigua y sus fuentes textuales o celdas, incluidos IDs, títulos, condiciones, revisiones, citas, offsets, índices y valores JSON. No se inventan fragmentos de primera página ni se convierten esas fuentes en candidatos de fase 1. El visor histórico puede seguir mostrándolas; el explorador permite consultar también el JSON archivado. `AnalisisSemanticos`, sus respuestas originales y su consumo no se reescriben. La migración no cambia el contexto ni la versión del prompt: los resultados de fase 1 conservan su caché y no requieren otra llamada a Gemini.

La importación vuelve a comprobar página e índice contra la versión guardada antes de confirmar. Un cambio de fuente o índice revierte el guardado. Una propuesta con cita o candidato inválido se conserva en el JSON original y en las incidencias, pero no pasa al conjunto aceptado. Los JSON estructuralmente inválidos también se conservan para diagnóstico cuando están disponibles. La respuesta completa, la entrada exacta reconstruible, las instrucciones y el consumo quedan asociados a la solicitud.

La lectura de los bloques candidatos y los veredictos provisionales están disponibles en la fase 2. Completar la fase 1 no implica haber revisado métodos, tablas, figuras, suplementos, datos o código.

`test_ia_phase1.py` cubre este contrato con respuestas simuladas: envío exclusivo de la primera página y metadatos completos, estructura previa obligatoria, citas estrictas, IDs duplicados o ajenos, listas vacías válidas, conservación del JSON inválido, cambios de fuente, UUID estables y revisión manual sin veredictos. También comprueba la eliminación respaldada, las claves foráneas, la navegación y las interrupciones. `test_ia_integration.py` cubre transporte, costos, concurrencia y recuperación; `test_claims_migration.py` cubre la compatibilidad histórica.

Antes de enviar se presentan paper, modelo, estructura, alcance, número de bloques únicos e índice completo, y previsión del costo conjunto. Se pide confirmar las solicitudes previstas. Se conserva el límite de 250.000 caracteres y 16.000 tokens de salida por solicitud; no se trunca el índice ni el bloque. Un contexto demasiado grande se informa antes de enviarlo. Las respuestas incompletas, bloqueadas o inválidas conservan diagnósticos y consumo conocido. No hay reintentos automáticos.

El límite total de espera por generación es de 300 segundos, configurable mediante `GEMINI_TIMEOUT_SECONDS` entre 30 y 1800. Abarca la conexión, la espera de cabeceras, la lectura y el procesamiento de la respuesta; no limita la validación ni el guardado posteriores en SQLite. Se controla con un reloj monotónico y esperas locales de hasta 50 milisegundos, independientemente del timeout por operación bloqueante de `urllib`. El menú y el mensaje de inicio muestran el límite configurado. La consulta explícita `countTokens` mantiene el timeout por operación de red.

Mientras espera, la consola informa cada diez segundos del tiempo transcurrido y de la etapa de transporte: conexión HTTPS, envío, espera de cabeceras o lectura. Es un indicador de espera local, no un porcentaje de trabajo del modelo. Un hilo auxiliar realiza una sola solicitud HTTPS; el principal atiende `Ctrl+C`, muestra el progreso y aplica el plazo total. Esto evita que una operación bloqueante de red en Windows retrase la atención a Ctrl+C hasta el timeout. El hilo auxiliar nunca escribe SQLite, reintenta ni acepta resultados por su cuenta.

Al cancelar o agotar el plazo se solicita el cierre del socket de esa petición cuando ya está disponible. Si sigue bloqueada una operación previa, como resolver DNS o negociar TLS, el hilo principal vuelve igualmente al manejo del error; al terminar la conexión, el auxiliar comprueba la cancelación antes de enviar el POST. Toda respuesta tardía queda descartada y no puede modificar un intento finalizado. La cancelación es local: no garantiza que Gemini detenga una solicitud que ya recibió ni permite deducir su facturación.

Cada solicitud nueva conserva un bloqueo del sistema operativo en `runtime/ia/<solicitud_id>.lock` desde antes de registrar `en_proceso` hasta guardar el resultado o cerrar el error. El seguimiento queda en `AnalisisSemanticos.metadatos_json.ejecucion`. En Windows se utiliza `msvcrt.locking` y en otros sistemas `fcntl.flock`, ambos de la biblioteca estándar. El sistema libera el bloqueo incluso si Python se cierra bruscamente; la existencia del archivo por sí sola no demuestra actividad. Esta gestión permanece en `analysis.py`, sin otro módulo ni tablas SQL.

`KeyboardInterrupt` y `SystemExit` cierran el intento como `error`, con fecha de finalización y fase `interrumpido`, conservando el consumo que hubiera llegado. En el menú, `Ctrl+C` durante el análisis vuelve al menú de IA. Tras un cierre brusco que impida escribir SQLite, `recover_interrupted_analyses()` verifica el bloqueo al abrir el paper o iniciar otra solicitud: si ya no está activo, cierra el registro como interrumpido sin reenviar nada. Una ejecución activa se conserva independientemente de su antigüedad. Tampoco `r` duplica una petición idéntica que sigue activa. Si no llegó el uso, el consumo continúa desconocido, no se interpreta como cero.

Los registros creados antes de este seguimiento no permiten comprobar quién los ejecuta. Se conservan hasta usar `u` en el menú y confirmar `CERRAR <paper_id>` después de cerrar la ejecución anterior. La recuperación mantiene el historial, las entradas y las respuestas existentes; no cancela el procesamiento remoto ni determina su facturación.

Los errores distinguen límite total agotado (`timeout_total`), timeout de una operación de red, interrupción local, permisos de red (por ejemplo Windows `10013`), conexión reiniciada (`10054`), conexión rechazada, DNS, certificado y negociación TLS, y respuestas HTTP como `429`, `503` o `504`. Los diagnósticos seguros se conservan en `AnalisisSemanticos.metadatos_json.transporte` y, en fase 2, en `VerificacionesAfirmacion.metadatos_json.transporte`. Incluyen categoría, etapa, duración, límite configurado, recepción de cabeceras, tiempo hasta las cabeceras, tiempo de lectura, bytes recibidos y código de red o HTTP cuando existe, sin mensajes externos ni credenciales. También se registra el transporte de las generaciones completadas. No hace falta una migración adicional. Si no llegó el uso de tokens, el costo del intento continúa como `N/D`; un timeout no demuestra que el servidor no procesó la solicitud. Los errores antiguos mantienen su mensaje original, pues no es posible recuperar la excepción descartada.

El cliente añade una previsión de tokens y costos antes de confirmar. Por defecto aproxima la entrada dividiendo por cuatro los caracteres de la solicitud serializada, incluidas instrucciones y esquema; se identifica como aproximación, nunca como conteo facturado. La acción `c` consulta explícitamente `countTokens` con el contexto y las instrucciones, sin generar afirmaciones ni crear un análisis. Ese resultado se reutiliza como previsión solo si coinciden modelo y huella de la solicitud completa. El conteo previo puede diferir de la entrada finalmente facturada, por ejemplo por el esquema de respuesta. `n` y `r` no realizan esa consulta adicional automáticamente. El escenario con 16.000 tokens de salida incluye razonamiento y no constituye un presupuesto garantizado.

Después de una generación, `usageMetadata` permite separar entrada, parte en caché del proveedor, salida visible, razonamiento y total. El razonamiento se suma a la salida facturable una sola vez; los tokens en caché ya forman parte de la entrada y no se vuelven a sumar al total. Los costos se calculan con `Decimal` y se guardan como cadenas decimales junto con el desglose y una copia de la tarifa aplicada en `AnalisisSemanticos.metadatos_json`, dentro de `contabilidad`. La previsión queda en `prevision` y el uso original en `uso`. No hacen falta tablas ni columnas nuevas para este contador. Consultar un análisis no recalcula su tarifa histórica ni consume API.

Las [tarifas oficiales de Gemini 3.8 Flash](https://ai.google.dev/gemini-api/docs/pricing#gemini-3.8-flash), verificadas el 9 de diciembre de 2026, se usan como referencia Standard de pago, en USD por millón de tokens:

| Fecha de aplicación UTC | Entrada sin caché | Salida, incluido razonamiento | Entrada en caché |
| --- | ---: | ---: | ---: |
| Hasta el 31 de diciembre de 2026 | 0,75 | 3,75 | 0,075 |
| Desde el 1 de enero de 2027 | 1,50 | 7,50 | 0,15 |

La entrada estimada cuesta `(entrada − caché + entrada de herramientas) × tarifa_entrada / 1.000.000 + caché × tarifa_caché / 1.000.000`; la salida cuesta `(salida_visible + razonamiento) × tarifa_salida / 1.000.000`. Esta versión no activa herramientas ni crea cachés explícitas con almacenamiento. Una entrada de 10.000 tokens sin caché y una salida total de 2.000 tokens costarían USD 0,015 con la primera tarifa. Son estimaciones de referencia, sin impuestos ni descuentos: el programa no puede deducir de la clave si la cuenta usa el nivel gratuito. No inventa precios para otros modelos, fechas anteriores a la verificación, niveles distintos de Standard o desgloses inconsistentes; muestra `N/D`. Los cambios de tarifas posteriores a los documentados requieren actualizar este registro de precios.

El historial muestra el consumo por solicitud y los acumulados por paper y colección, incluidos errores y versiones antiguas que siguen registrados. Si falta información, indica subtotales conocidos y cuántos intentos no permiten calcular costo. Se conserva el uso recibido aunque la salida quede incompleta, bloqueada, no sea JSON válido o falle su validación local. Si una conexión falla sin devolver uso, su consumo real queda desconocido; nunca se asume gratuito. Reutilizar la caché local no crea otro intento ni incrementa el contador. Los acumulados corresponden a los análisis que conserva SQLite, no a una factura global de la cuenta.

El estado técnico es `en_proceso`, `completado`, `parcial` o `error`. En fase 1, `completado` significa que las propuestas cumplen el contrato, sus fragmentos son literales y sus candidatos existen; también se admite una lista de afirmaciones vacía. `parcial` indica propuestas rechazadas. Utilidad y pertinencia se guardan por separado y continúan pendientes hasta revisarlas. Ninguno de estos estados verifica científicamente el paper ni asigna Verified / Contradicted / Cannot be assessed.

La entrada y respuesta quedan guardadas con instrucciones, huella y uso de Gemini. En el formato por lotes, la huella incluye alcance, textos seleccionados, índice, secciones y contrato; el consumo pertenece a cada solicitud real. El formato histórico `fase1.0` conserva su huella sobre primera página, índice, secciones, esquema y ajustes de salida. Los contratos se distinguen sin modificar los resultados pagados anteriores. Reutilizar no requiere clave ni consumo adicional y conserva UUID y revisiones manuales; un análisis nuevo conserva el historial y asigna UUID nuevos.

Las tablas localizadas conservan su índice geométrico en `Bloques.datos`: página, región, dimensiones y rectángulos de celdas, con `version_indice=1`. Sus offsets textuales son nulos porque esa representación apunta al objeto de tabla del JSON fuente. Las extracciones históricas pueden contener una matriz en `filas` dentro de ese mismo campo; siguen siendo consultables.

Generar de nuevo la misma estructura conserva sus IDs. Un cambio de fuente, extracción o detector puede producir otra versión, manteniendo las anteriores y una única estructura activa por paper.

### Fase 2: verificación provisional y cobertura

Se abre en `9 → paper → f`. Si hay varios análisis de fase 1, se elige su ID. También se puede abrir `f` dentro de un resultado de fase 1. Los indicadores pertenecen a ese análisis y a su versión exacta de estructura; no mezclan proyectos, versiones ni conjuntos de afirmaciones.

`prepare_verification_context()` recupera las afirmaciones aceptadas y sus asociaciones. Envía una afirmación por solicitud con UUID, ID A1/A2, enunciado, fragmento original y bloques con texto íntegro, identificadores, sección, página y procedencia. Incluye candidatos pendientes o pertinentes y excluye los marcados `no_pertinente`. Para la extracción configurable comprueba todas las fuentes contra sus bloques y sus JSON originales, y envía `fuentes_originales`. Para los resultados históricos comprueba la primera página conservada. No vuelve a abrir el PDF, extraer tablas ni interpretar imágenes. La pertinencia de una asociación pendiente continúa siendo una propuesta.

#### Matrices recopiladas como evidencia

La fase 2 busca las tablas de la misma estructura y paper. Prefiere la última revisión archivada válida en `TablasArchivadas`; para las demás utiliza las matrices vigentes de `ExtraccionesTabla` o las matrices originales guardadas en `Bloques`. Comprueba SHA del PDF, huellas, identificadores y versión/índice de la segunda pasada. Las pendientes, fallidas o incompatibles quedan fuera del inventario de matrices. Se reutiliza el perfil de encabezados y notas con sus avisos y estado de revisión, sin abrir el PDF ni ejecutar otra extracción.

La selección local incorpora hasta tres matrices relacionadas por afirmación, priorizando candidatos explícitos, referencias a números de tabla, términos y cifras específicas. Respeta `no_pertinente` y no considera tablas de otro paper o estructura. Es una propuesta de recuperación: Gemini debe comprobar población, modelo, variables y condiciones. Las matrices seleccionadas viajan completas, por separado, en la misma solicitud que la afirmación y sus bloques; no se unen ni se recortan filas. El contador de tokens y la previsión de costos incluyen ese contexto.

Cada matriz conserva su `bloque_id` y se transmite como texto canónico con líneas `F3C2 = "0.900"`. Las coordenadas físicas empiezan en 1 e incluyen las filas originales de título y encabezados. Cada valor usa JSON: conserva cadenas, números, ceros, booleanos, `null`, cadenas vacías y filas irregulares. La referencia de una cita es la matriz canónica conservada en `VerificacionesAfirmacion.entrada_json`, no los offsets del texto plano de `Bloques`.

El contrato de respuesta de fase 2 se mantiene: el modelo cita líneas completas F/C y el programa reconstruye fila, columna, valor tipado, etiqueta de fila y encabezado. Para un fundamento `Supporting` o `Contradicting` exige al menos una celda de datos no vacía del cuerpo, además de los controles de independencia, pertinencia y suficiencia. El título, encabezados o etiquetas de fila por sí solos no bastan. Los offsets originales del texto plano no se comparan contra los de la matriz canónica; las repeticiones literales y reformulaciones siguen sujetas al control de circularidad.

Las referencias a `TablasArchivadas`/`ExtraccionesTabla`/`Bloques`, revisión y huellas se conservan en los metadatos de validación. Se reutilizan `CitasVerificacion` y el contexto del intento, sin nuevas tablas SQL. La consola muestra las matrices con `b` y las coordenadas en el resultado; los expedientes JSON/HTML incluyen las celdas y su ubicación. Una matriz o revisión nueva cambia el contexto de las afirmaciones afectadas: sus veredictos anteriores permanecen en el historial y `t` permite solicitar la actualización, previa previsión de costos. Los contextos de texto sin matrices relacionadas mantienen su caché. Esta es una comprobación documental de los resultados declarados; la reproducción numérica con datos y código sigue pendiente.

Las citas de matrices pueden seleccionar celdas no contiguas. `locate_quote()` comprueba cada coordenada F/C, exige valores exactamente iguales a los enviados —incluidos tipo JSON, comillas, espacios internos y símbolos— y rechaza coordenadas inexistentes, duplicadas o desordenadas. Solo permite diferencias de espaciado fuera del valor. Conserva los tramos literales individuales y sus offsets en `tabla.tramos`; `tabla.celdas` incluye únicamente las celdas seleccionadas. El intervalo global de `CitasVerificacion` conserva el contexto original desde la primera hasta la última celda, y `intervalo_incluye_celdas_no_citadas` indica explícitamente que puede contener celdas no seleccionadas. Ese contexto añadido no se convierte en evidencia: cada celda de `fundamento_adicional` debe estar entre las seleccionadas, y la circularidad se comprueba sobre sus tramos reales. La consola y el HTML muestran las omisiones entre tramos. Los párrafos mantienen el requisito de un fragmento continuo; esta localización por coordenadas no aplica a texto libre.

La auditoría `localizacion_literal_espacios_y_celdas_v3` registra el método `celdas_tabulares_no_contiguas`, las celdas y los tramos del fundamento. El JSON recibido no se modifica. Un error debido exclusivamente a este formato puede revalidarse con `l` sin otra llamada, otra pasada ni consumo adicional, siempre que el contexto siga vigente. El cambio del localizador no altera el prompt, el contexto ni el caché de las evaluaciones ya válidas.

`test_table_evidence.py` comprueba selección, aislamiento entre papers, prioridad de archivos, matrices pendientes/obsoletas, conservación de valores, fundamentos no circulares, trazabilidad por celda, costos, historial y exportación con respuestas simuladas.

#### Respuesta estructurada

La respuesta de Gemini tiene este contrato:

```json
{
  "afirmacion_id": "uuid-global-de-la-afirmacion",
  "veredicto": "Cannot be assessed",
  "justificacion": "Los bloques enviados no contienen los resultados necesarios.",
  "bloques_consultados": [4257],
  "evidencias": [],
  "limitaciones": ["La revisión se limita al texto de los bloques seleccionados."],
  "informacion_faltante": ["Falta el resultado cuantitativo que permitiría evaluar el enunciado."],
  "evaluacion_logica": {
    "reformulaciones": [],
    "pertinencia": "Indeterminada",
    "condiciones_variables": "No se dispone de datos para contrastar las variables y condiciones.",
    "suficiencia": "Insuficiente",
    "inferencia": "El texto disponible enuncia el resultado, pero no aporta su fundamento.",
    "prueba_circularidad": {
      "superada": false,
      "conclusion_sin_afirmacion": "Al eliminar el enunciado no queda evidencia para concluir."
    }
  }
}
```

El ejemplo es ilustrativo; los IDs de una ejecución deben existir en el contexto enviado. Cada elemento de `evidencias` tiene `bloque_id`, `fragmento_original`, `clasificacion`, `fundamento_adicional`, `inferencia`, `pertinencia` y `suficiencia`. `validate_verification()` exige campos y tipos exactos, UUID coincidente, veredicto permitido, justificación no vacía y listas de limitaciones y faltantes. Los bloques consultados deben ser únicos, pertenecer a la selección y contener texto. Cada cita debe proceder de un bloque declarado como consultado. Se guardan fragmentos literales del original y offsets Unicode con inicio inclusivo y fin exclusivo relativos al texto del bloque. Se rechazan citas duplicadas, también cuando dos versiones con distinta maquetación apuntan al mismo tramo.

`_locate_evidence()` intenta primero una coincidencia literal única. Si Gemini cambió únicamente espacios, tabulaciones o saltos de línea, incluidos los espacios tipográficos Unicode reconocidos por `\s`, busca una coincidencia única agrupando esas secuencias de blancos y conserva un mapa hacia los caracteres originales. Por ejemplo, `genotype score` puede localizar `genotype \nscore`, y `P = 0.49` puede localizar `P = 0.49` con espacios finos `U+2009`. Se archiva el texto exacto, incluidos sus espacios originales, y se conserva el JSON recibido. La auditoría `localizacion_literal_espacios_y_celdas_v3` distingue `literal`, `espacios_y_saltos` y `espacios_unicode`; el visor muestra el método utilizado. No corrige palabras, cifras, signos, símbolos, guiones ni OCR, ni admite caracteres de ancho cero como espacios. Tampoco elimina separaciones: `001` no equivale a `0 01`. Si la coincidencia es ambigua o cambian otros caracteres, la cita falla. Estas reglas también se aplican a reformulaciones y fundamentos del control lógico. Una respuesta guardada que falló solo por espaciado puede revalidarse localmente sin otra generación, manteniendo el consumo, el JSON y el error anterior en su auditoría. Los fragmentos de fase 1 conservan su validación estricta.

`Verified` exige evidencia `Supporting` con fundamento adicional trazable; `Contradicted` exige `Contradicting` incompatible. Ambos requieren pertinencia global `Total`, suficiencia global `Total` y prueba de circularidad superada. `Cannot be assessed` admite cero citas y cero bloques consultados, pero exige explicar una limitación o información faltante y reflejar insuficiencia, inconclusión o conflicto. Cualquier fallo invalida la respuesta completa: queda el intento como error con el JSON original y consumo conocido, sin aceptar un veredicto ni citas parciales. Antes de guardar, el programa comprueba de nuevo la afirmación, estructura, texto y selección de bloques para evitar importar respuestas sobre fuentes que cambiaron durante la solicitud.

#### Motor de verificación lógica

`logical_verification.py` mantiene el protocolo `fase2.logica.1` y el JSON estructurado. El modelo debe evaluar autorreferencia, redundancia literal o por paráfrasis, independencia, correspondencia de condiciones y variables, suficiencia total o parcial e inferencia. Cada cita se clasifica como `Supporting`, `Contradicting`, `Restatement`, `Contextual` o `Insufficient`. Las tres últimas categorías no autorizan veredictos concluyentes.

Para `Supporting` y `Contradicting`, `fundamento_adicional` debe ser una cita literal situada dentro de `fragmento_original`. El código comprueba que el fundamento no repita ni contenga el enunciado original, no sea un fragmento de él y no se solape con las procedencias ni con las reformulaciones declaradas. Las citas `Restatement` también se eliminan de la prueba aunque el modelo no las duplique en la lista de reformulaciones. Los IDs de estas últimas deben pertenecer a bloques consultados y sus fragmentos deben localizarse sin ambigüedad.

Se permite el bloque original: una cita amplia puede contener el enunciado y datos adicionales, siempre que el fundamento probatorio se encuentre en un tramo distinto, separable de la afirmación. No se prohíben bloques por su ID o página. Se impide usar el propio enunciado o una repetición literal de otro bloque como fundamento. Las explicaciones del modelo no pueden convertirse en evidencia: todo fundamento debe existir en el texto guardado.

La prueba obligatoria pregunta si, eliminando la afirmación y sus reformulaciones, la evidencia restante permite alcanzar la misma conclusión. Debe declarar un booleano y explicar la conclusión resultante. El código rechaza una prueba superada sin fundamento adicional pertinente, conclusiones positivas con respaldo meramente parcial o condiciones no correspondientes, y veredictos concluyentes con evidencia favorable y contradictoria ambas totales sin resolver su incompatibilidad.

Las restricciones locales comprueban consistencia y procedencia; la detección de paráfrasis y el juicio semántico de pertinencia, suficiencia e inferencia corresponden a la IA. Un fundamento con palabras distintas no garantiza por sí solo independencia semántica. Los resultados continúan siendo provisionales y revisables.

La clasificación, fundamentos, inferencias, prueba y offsets de los fundamentos quedan en el JSON original y en los metadatos de la verificación. No se añaden tablas ni columnas; se conservan las 22 tablas actuales. `RevisionBloques.usado_evidencia` marca únicamente fundamentos `Supporting` o `Contradicting`; las reformulaciones y el contexto pueden contar como bloques consultados sin convertirse en respaldo probatorio.

El cambio de protocolo invalida la reutilización de las evaluaciones anteriores: sus respuestas, citas, costos y veredictos se conservan sin reescribirlos, como historial. No cuentan en los indicadores ni en los veredictos vigentes de nuevos expedientes. El visor informa que requieren otra evaluación bajo control lógico. La revalidación local no convierte una respuesta del protocolo anterior en una nueva evaluación semántica. Las actualizaciones se envían solo tras la confirmación habitual, sin reintentos automáticos.

`test_logical_verification.py` cubre autorreferencia en el mismo bloque o en otro, repeticiones y reformulaciones, fundamentos separados dentro del bloque original, respaldo parcial, condiciones no coincidentes, evidencia incompatible, conflictos, contratos inválidos e historial anterior sin perder consumo ni citas.

La coincidencia literal prueba la existencia de una cita, no su pertinencia ni el razonamiento del modelo. **Todos los veredictos son provisionales** y se limitan a los bloques enviados. No representan reproducción de datos o código, ni revisión completa de figuras, suplementos o del paper. La revisión complementaria amplía el texto examinado y propone evidencia adicional sin eliminar estas limitaciones.

Las tres tablas nuevas tienen funciones distintas: `VerificacionesAfirmacion` conserva cada intento; `RevisionBloques` registra qué ocurrió con cada bloque enviado; `CitasVerificacion` conserva las citas aceptadas y sus offsets. Las claves foráneas compuestas impiden mezclar estructuras y exigen que toda cita pertenezca a un bloque de su intento. Las afirmaciones se mantienen en `Afirmaciones`, sin duplicar su contenido en otra tabla de afirmaciones. La instantánea de entrada del intento conserva el texto y procedencia usados para interpretar posteriormente sus citas.

Un bloque enviado empieza como `Pendiente`. Pasa a `Revisado` únicamente si Gemini lo declara consultado y la respuesta completa pasa la validación. El uso como evidencia se registra aparte. Si falla el intento, sus bloques quedan como `Error`. Los bloques no enviados y los enviados pero no consultados siguen pendientes. El seguimiento agregado muestra todos los bloques de la estructura, las afirmaciones asociadas, las consultas, las evidencias, los IDs de verificación y las pasadas. No se crean filas ficticias de revisión para el resto del documento.

| Indicador | Numerador | Denominador |
| --- | --- | --- |
| Cobertura documental | Bloques únicos revisados con contexto vigente | Todos los bloques de la estructura seleccionada |
| Progreso | Afirmaciones con una respuesta válida vigente, incluido `Cannot be assessed` | Afirmaciones identificadas en ese análisis de fase 1 |
| Resolución | Afirmaciones cuyo último veredicto válido es `Verified` o `Contradicted` | Afirmaciones identificadas en ese análisis de fase 1 |

Los cocientes se multiplican por 100. Con denominador cero se muestra 0% y se informa si no hay afirmaciones. Un bloque compartido por varias afirmaciones y revisado en varias pasadas cuenta una sola vez. Para progreso y resolución se utiliza el último resultado válido vigente de cada afirmación. Un reintento fallido conserva la evaluación válida anterior; un resultado válido posterior puede cambiar la resolución. Los intentos con otro contexto permanecen en el historial, fuera de los indicadores actuales. Si cambia un bloque o se excluye un candidato, se invalida el contexto anterior; cambiar `pendiente` a `pertinente` sin alterar la selección no obliga a otra llamada.

En el menú, `A1`, `A2`, etc. abre una afirmación. `n` verifica o reutiliza el contexto coincidente; `r` solicita otra pasada; `c` cuenta entrada en Gemini; `b` muestra íntegramente los bloques seleccionados; un ID abre un intento guardado. El resultado muestra veredicto, justificación, citas con paper/estructura/página/bloque/offsets, limitaciones, faltantes y consumo. Dentro del resultado, `j` abre el JSON original y `b` los bloques de la instantánea enviada. En el menú de cobertura, `b` permite filtrar bloques pendientes, revisados o con error.

`l` revalida localmente una respuesta guardada que terminó en error, desde la afirmación o desde su resultado. `revalidate_verification()` vuelve a comprobar todo el JSON y todas sus citas, exige que las fuentes sigan coincidiendo con la instantánea y confirma el guardado en una transacción. Si pasa, el mismo intento queda completado sin otra llamada, otra pasada ni otro consumo. Conserva entrada y respuesta JSON, identificadores, fechas originales y contabilidad; registra el estado y error anteriores y la fecha de recuperación en `metadatos_json.revalidaciones_locales`. Restablece los bloques no consultados a pendientes y marca como revisados únicamente los declarados en la respuesta. Si falla cualquier comprobación o cambia el intento concurrentemente, se conserva el error anterior sin importación parcial. Una respuesta con cifras o palabras alteradas sigue sin poder recuperarse.

`t` procesa las afirmaciones sin evaluación vigente en secuencia, con una generación individual por afirmación. Primero muestra número de solicitudes, tokens aproximados y costos conjuntos de entrada y de salida al límite. Solicita confirmación y se detiene ante el primer error o interrupción. Las evaluaciones vigentes se conservan y se omiten al volver a usar `t`. Un cambio de contexto después de confirmar impide enviar esa afirmación hasta revisar nuevamente la selección y el costo.

`pasada` empieza en 1 por afirmación y aumenta con cada intento nuevo; indica pasadas de verificación de fase 2, independientes de las pasadas de extracción del PDF. El caché no crea otra pasada ni consumo adicional. Los reintentos son manuales. Se reutilizan transporte, timeout, progreso de espera, bloqueo del sistema operativo, rechazo de JSON inválido y contabilidad de tokens/costos del cliente existente. `recover_interrupted_verifications()` cierra intentos sin bloqueo activo como errores sin reenviarlos; cuando no llegó el consumo, permanece desconocido.

El consumo del paper y el acumulado general suman las tres fases, contando cada solicitud una vez. Eliminar un análisis o todo su historial incluye verificaciones, seguimiento, citas y revisión complementaria; eliminar un proyecto incorpora esas mismas dependencias. Ambos flujos conservan su respaldo completo, huella de selección y reversión transaccional. Una respuesta tardía no puede recrear un intento eliminado. La fase 2 permanece en `analysis.py`; la revisión complementaria se organiza en `complementary.py` y comparte el mismo cliente, sin dependencias nuevas.

## Fase 3: revisión complementaria

Acceso: `9 → paper → k`, `fase 2 → c`, o `análisis → c`. Se puede complementar un análisis de fase 1 o elegir `0` para crear una revisión independiente de la estructura activa. El contenedor independiente se crea localmente y no consume API ni exige texto en la primera página. No cuenta como solicitud en los costos.

`t` o `n` procesa los bloques pendientes de extracción. La selección utiliza los registros completos de fase 1 y las revisiones complementarias válidas del mismo análisis y estructura; no confunde extracción con verificación. Una fase 1 que ya cubrió el documento completo puede dejar cero pendientes. Los bloques parciales o con error siguen pendientes; los que no tienen texto se informan por separado y requieren otra extracción u OCR. La cobertura combinada usa como denominador los bloques con texto y muestra cuántos carecen de él.

Antes de enviar se muestran por separado bloques pendientes, solicitudes previstas y costos de entrada y salida. Se agrupan hasta 50 bloques y aproximadamente 12.000 caracteres de contexto por lote. Un bloque mayor se conserva entero en una solicitud, dentro del límite del cliente; no se trunca. Cada solicitud contiene `bloques: [{bloque_id, texto}, ...]`, con instrucciones y esquema una sola vez por lote. No incluye el índice, el catálogo de afirmaciones ni las matrices.

El límite de salida se ajusta al tamaño del texto y al número de bloques, reservando espacio para razonamiento y para los IDs sin hallazgos: entre 4.096 y 16.000 tokens por lote. La pantalla muestra el rango, la suma de los límites y su costo máximo. Es un límite técnico, no una predicción de consumo. Las fases anteriores conservan sus configuraciones. No se hacen consultas de embeddings ni generaciones auxiliares de consolidación.

La respuesta tiene este contrato:

```json
{
  "bloques": [{
    "bloque_id": 4257,
    "hallazgos": [
    {
      "id": "H1",
      "tipo": "resultado_cuantitativo",
      "contenido": "Descripción del resultado conservando cifras y condiciones.",
      "fragmento_original": "Cita literal y localizable una sola vez dentro del bloque."
    }
    ]
  }]
}
```

Los tipos admitidos son `afirmacion`, `resultado_cuantitativo`, `resultado_cualitativo`, `evidencia`, `limitacion`, `condicion` y `referencia_documental`. Cada ID enviado debe aparecer una sola vez, incluso si tiene `hallazgos: []`. Los IDs `H1`, etc. son locales a cada bloque. Una referencia documental registra lo mencionado en el texto; no demuestra que el archivo o destino exista. Se rechazan IDs ajenos, bloques omitidos o repetidos y claves adicionales del lote. Cada fragmento se valida contra su propio bloque; una cita de otro bloque no se admite.

Una respuesta parcial por citas o hallazgos inválidos conserva los bloques válidos y deja los demás con error. El lote guarda su JSON original y consumo como `parcial`; al continuar solo se envían los bloques pendientes. Si la lista de IDs del lote es inválida, la generación está truncada o cambia una fuente durante la solicitud, no se importa el lote. Las respuestas y su consumo conocido se conservan también en esos errores.

La revisión utiliza cuatro tablas:

| Tabla | Responsabilidad |
| --- | --- |
| `SolicitudesRevisionComplementaria` | Una solicitud real: instantáneas del lote, JSON original completo, salida configurada, estado, error y consumo contabilizado una sola vez. |
| `RevisionesComplementarias` | Seguimiento por bloque: fuente, modelo, pasada, estado, JSON de su entrada de respuesta y enlace a la solicitud del lote. Las versiones individuales conservan su respuesta y consumo originales. |
| `HallazgosComplementarios` | Hallazgos tipados con fragmento literal y offsets; las afirmaciones se vinculan al registro canónico `Afirmaciones`. |
| `RelacionesComplementarias` | Propuestas locales de relación entre afirmación y bloque, con método, puntuación, términos y huellas de las fuentes. |

Las coincidencias exactas de afirmaciones, normalizando mayúsculas y espacios, conservan un único registro canónico y todas sus procedencias. Las paráfrasis y diferencias de cifras se mantienen separadas. Las afirmaciones nuevas reciben IDs globales y números `A…` dentro del análisis; sus fuentes complementarias se comprueban al preparar la fase 2, sin exigir que existan en la selección inicial.

Las relaciones se proponen con búsqueda léxica local y puntuación TF-IDF, usando tanto la afirmación como su fragmento original. Esto permite buscar términos del idioma del paper aunque la afirmación esté en español. Para afirmaciones existentes se examina la posible relación con el bloque recién extraído; para nuevas se buscan candidatos en el texto disponible del documento. La coincidencia literal de una afirmación también conserva el bloque como candidato. Se admiten listas vacías. La similitud no fusiona afirmaciones ni determina apoyo o contradicción. No se implementan embeddings semánticos en esta versión.

La fase 2 incorpora hasta cinco bloques adicionales relacionados, sin repetir los ya seleccionados, y respeta los descartados manualmente como no pertinentes. Solo utiliza relaciones con fuentes y huellas vigentes. La aparición de información adicional cambia el contexto de las afirmaciones afectadas: sus veredictos anteriores permanecen en el historial. Las afirmaciones sin información adicional conservan su contexto y pueden reutilizar su evaluación. Un contexto excesivamente grande se informa antes de enviarlo; no se trunca.

`v` abre la fase 2 para verificar las afirmaciones nuevas o reevaluar las que cambiaron. Las llamadas se confirman con su propia previsión de costos; no se generan automáticamente al terminar la extracción. Los veredictos `Contradicted` y las transiciones se consultan en el historial de fase 2. Los indicadores de progreso y resolución incluyen las afirmaciones nuevas y se calculan con los últimos veredictos válidos para el contexto vigente.

El cuadro `SIGUIENTE PASO · FASE 2` aparece al abrir la revisión complementaria y al finalizar una extracción. Distingue afirmaciones nuevas sin evaluar, evaluaciones anteriores por actualizar tras cambios de evidencia, otras afirmaciones que aún no tienen evaluación y fuentes que requieren revisión local. Indica `v → t` para procesar únicamente las pendientes y cuántas evaluaciones vigentes se reutilizan sin llamadas nuevas. Cuando todas siguen vigentes, informa que no hace falta repetir la fase 2. El aviso se calcula del historial y de los contextos actuales, sin solicitar análisis a Gemini ni modificar sus registros.

La revisión guarda los resultados del lote en una transacción y se detiene tras un lote con error o parcial. `n` continúa los pendientes sin reenviar los completados. Las revisiones individuales anteriores siguen siendo reutilizables aunque cambie la agrupación. Al abrir un ID de bloque se pueden leer texto, hallazgos e historial; `r` permite una pasada individual explícita, con confirmación y nueva previsión. `j` consulta el JSON original completo del lote que incluyó ese intento, también si falló, y `l` muestra relaciones propuestas, incluidas las históricas. Los reintentos fallidos no eliminan una extracción completa anterior.

Cada solicitud conserva el bloqueo del sistema operativo; los bloques asociados comparten su seguimiento de actividad. Las interrupciones y los plazos agotados cierran el lote y sus bloques como error; al reiniciar se recuperan los intentos sin bloqueo activo sin reenviarlos. La respuesta tardía no puede guardar datos ni recrear un análisis eliminado. Los borrados de análisis y proyectos incluyen las cuatro tablas, con respaldo previo y claves foráneas activas.

`test_complementary_review.py` verifica contratos, procedencias, deduplicación conservadora, consultas locales, indicadores, reanudación, recuperación, costos, interrupciones, aislamiento y eliminación respaldada. `test_complementary_batches.py` añade agrupación de 908 bloques en 19 llamadas simuladas, límites por tamaño, salida ajustada, contabilidad compartida, validación por bloque, resultados parciales, bloqueo del lote, recuperación y migración sin perder caché. Esta fase extrae información y posibles evidencias del texto; la fase 2 emite los veredictos provisionales. No añade OCR de figuras, lectura de suplementos, ejecución de código ni validación científica independiente.

## Fase 5: expedientes de revisión en outputs

`services/review_report.py` construye los expedientes y los publica en JSON y HTML mediante la biblioteca estándar. `ui/review_report_viewer.py` ofrece la selección de un paper o de todos y la apertura opcional del índice HTML. Se accede desde `10` en el menú principal, o con `o` dentro de los menús del paper, fase 2 y fase 3. No se necesitan tablas SQLite adicionales: los expedientes son resultados derivados de los registros existentes.

La lectura utiliza una conexión de solo lectura y una transacción para obtener una instantánea coherente. No recupera ni modifica intentos, no envía prompts, no consulta contadores remotos y no requiere una clave Gemini. La función compartida de cobertura admite esta conexión para mantener las mismas reglas de vigencia sin migrar o escribir la base durante la exportación.

Cada expediente corresponde a un paper, una estructura y un análisis, incluyendo sus ampliaciones complementarias. Desde fase 2 o fase 3 se conserva el análisis abierto. Al exportar desde el menú principal o del paper se elige automáticamente un análisis de la estructura activa, priorizando ejecuciones terminadas con afirmaciones y después el ID más reciente. El expediente identifica el criterio y las otras ejecuciones disponibles. Las ejecuciones independientes no se fusionan de forma implícita, pues podrían contener afirmaciones repetidas y contextos diferentes.

Un paper con estructura pero sin análisis se puede exportar como pendiente, con cero afirmaciones y los bloques sin procesar. Si no hay estructura, el menú informa que primero debe generarse. Los informes incompletos reflejan sus pendientes sin convertirlos en conclusiones negativas.

La carpeta generada tiene esta organización:

```text
outputs/
└── revision_<fecha_UTC>_<identificador>/
    ├── index.html
    ├── resumen_coleccion.json
    ├── manifest.json
    ├── paper_<Papers.id>/
    │   ├── expediente.json
    │   └── expediente.html
    └── ...
```

El HTML funciona sin conexión y contiene un índice, métricas con numeradores y denominadores, distribución de veredictos, afirmaciones, fragmentos originales, citas, limitaciones, historial y pendientes. El JSON conserva los mismos datos estructurados, sus IDs, los modelos de verificación y las ubicaciones completas: paper, archivo, estructura, página, sección, bloque, coordenadas y offsets. Las fuentes de primera página que no tienen un bloque concreto conservan su referencia al texto de esa página; no se les atribuye un bloque inventado.

`veredicto_final` significa el último veredicto **vigente y provisional** del contexto exportado. Un intento posterior fallido no reemplaza una evaluación vigente. Si cambió el contexto, el resultado anterior permanece en el historial y la afirmación queda pendiente de actualización. Las citas se cotejan con la instantánea del bloque y la respuesta original; una inconsistencia documentada impide contar esa evaluación como vigente en las métricas del expediente.

La cobertura documental de verificación cuenta bloques únicos revisados entre todos los bloques. El porcentaje de verificación cuenta afirmaciones con veredicto vigente, incluyendo `Cannot be assessed`; la resolución cuenta `Verified` y `Contradicted`. La cobertura de extracción usa bloques con texto y se presenta por separado. Se distinguen contradicciones detectadas, evidencia insuficiente, afirmaciones pendientes y estados pendientes o de error por bloque, separando extracción y verificación.

El protocolo lógico de fase 2 guarda la clasificación de cada evidencia. El expediente agrupa `Supporting` en `favorables`, `Contradicting` en `contradictorias`, y distingue `reformulaciones`, `contextuales` e `insuficientes`. Presenta el fundamento adicional, la inferencia y la prueba de circularidad. Las citas del protocolo anterior permanecen en `sin_polaridad_registrada` dentro del historial, con su auditoría local de repeticiones y un aviso de actualización pendiente. No se deduce la polaridad de una cita a partir del veredicto global.

El índice de colección resume los expedientes generados y enlaza sus HTML. `manifest.json` conserva hashes SHA-256 de los archivos y la ruta de la base de origen; cada expediente incluye una huella de su contenido. Las escrituras usan UTF-8 y saltos de línea estables también en Windows. Se publican en una carpeta nueva después de escribir todos los archivos; ante un fallo se retiran únicamente los temporales de esa exportación. Las exportaciones anteriores se conservan y `outputs/` queda fuera de Git.

`test_review_reports.py` comprueba lectura sin API ni modificaciones de SQLite, métricas y denominadores, citas y offsets, historial, contextos desactualizados, inconsistencias de citas, aislamiento entre papers, selección de análisis, informes sin evaluaciones, hashes, preservación de versiones, fallos de escritura, escape de HTML y navegación desde el menú. Figuras, datos suplementarios y reproducción mediante código permanecen como módulos pendientes, no como revisiones realizadas.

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
| `9` | Identificar afirmaciones de un paper con Gemini y consultar sus citas o análisis anteriores. |
| `10` | Fase 5: generar expedientes JSON/HTML por paper e índice de colección en outputs, sin IA. |
| `0` | Salir. |

La opción `6` puede generar la estructura desde la extracción guardada y aplica la migración aditiva cuando una base existente todavía carece de las tablas documentales.

### Configurar y utilizar Gemini

Crear una clave en [Google AI Studio](https://aistudio.google.com/apikey). Junto a `initialize.py`, copiar `.env.example` como `.env`, abrirlo en el editor y pegar la clave después del signo `=`:

```dotenv
GEMINI_API_KEY=tu_clave_personal
GEMINI_MODEL=gemini-3.8-flash
GEMINI_TIMEOUT_SECONDS=300
```

Guardar el archivo e iniciar el programa normalmente. No es necesario configurar PowerShell:

```powershell
.\.venv\Scripts\python.exe -X utf8 initialize.py
```

El límite por generación usa 300 segundos cuando `GEMINI_TIMEOUT_SECONDS` no aparece en un `.env` anterior. Se puede añadir, por ejemplo, `GEMINI_TIMEOUT_SECONDS=600` para ampliarlo. Un diagnóstico de conexión reiniciada o permisos de red requiere revisar el acceso HTTPS a `generativelanguage.googleapis.com` desde el entorno que ejecuta Python; ampliar el límite no resuelve esos bloqueos.

El `.env` privado de esta copia del proyecto se ha creado con la clave vacía para completarla. Quienes descarguen el repositorio utilizan `.env.example` como plantilla. Si se habían definido `GEMINI_API_KEY` o `GEMINI_MODEL` en la terminal, sus valores prevalecen sobre el archivo; abrir una terminal nueva permite utilizar `.env` cuando aquellas variables eran temporales.

Entrar en `9`, elegir un paper y usar `a` para combinar alcances antes de ejecutar. La primera página es predeterminada; `i` abre el índice para seleccionar IDs manuales. `n` extrae, continúa o reutiliza; `r` inicia otro análisis. La estructura debe existir previamente (opción `6`) y no requiere matrices completas. Los IDs `1`, `ID1` e `ID 1` abren resultados históricos o actuales. Las fichas muestran afirmaciones, todos sus fragmentos y ubicaciones reales, candidatos y revisiones.

Dentro de un resultado, `j` abre el JSON consolidado del formato nuevo o el original histórico. `x` abre cobertura e intentos individuales y permite consultar cada JSON original. `v` registra utilidad (`pendiente`, `util`, `no_util`); `b` registra pertinencia (`pendiente`, `pertinente`, `no_pertinente`). Se eligen el ID de afirmación A1 y el ID de bloque. La revisión no cambia el JSON original, no añade candidatos ajenos y no verifica científicamente el paper. `f` abre la fase 2.

En ese mismo menú, `e` permite elegir un ID y eliminar un análisis; `h` elimina todo el historial del paper seleccionado, de todas sus versiones de estructura y modelos, incluidos errores y análisis parciales. Ambas opciones muestran los IDs y las cantidades de análisis, afirmaciones y candidatos antes de confirmar. Para un análisis se escribe `ELIMINAR <ID>` y para el historial `HISTORIAL <paper_id>`; Enter cancela sin crear respaldos ni borrar registros. El paper, su extracción, sus estructuras y tablas se conservan. No se modifica el dataset ni se envían solicitudes a Gemini.

Si un análisis anterior quedó en `en_proceso` después de cerrar el programa, la opción `u` revisa los intentos interrumpidos. Las ejecuciones nuevas con seguimiento se recuperan automáticamente cuando ya no tienen bloqueo activo. Para las antiguas, `u` solicita confirmar que se cerró el proceso anterior antes de marcarlas como error. El resultado muestra los IDs recuperados y los que siguen pendientes, manteniendo los registros para consulta.

`analysis_deletion_summary()` obtiene un resumen consistente y una huella de los registros. `delete_analyses()` respalda SQLite y un manifiesto en `backups/deleted_analyses_paper_<ID>_<fechaUTC>/`. Verifica de nuevo la selección y `PRAGMA data_version` bajo `BEGIN IMMEDIATE`, elimina primero citas de verificación, seguimiento y verificaciones de fase 2, luego procedencias, seguimientos y solicitudes de extracción, candidatos, afirmaciones y finalmente los análisis, y comprueba las claves foráneas. El fallo de respaldo, cambio concurrente o error revierte la eliminación. La eliminación de proyectos utiliza las mismas dependencias consolidadas.

El historial eliminado deja de estar disponible como caché y deja de contarse en los acumulados locales; esto no modifica la facturación del proveedor. Los registros retirados permanecen en el respaldo privado. Si se elimina un análisis marcado en proceso, la confirmación advierte que eso no cancela la solicitud remota; una respuesta posterior no puede recrear el registro borrado ni vincularse con un ID reutilizado, porque el guardado verifica también el identificador único de solicitud. Esta gestión se mantiene en el módulo de análisis existente, sin tablas ni módulos adicionales.

Usar `c` si se desea consultar el conteo previo de entrada en Gemini: envía el contexto para tokenizarlo, sin generar afirmaciones. Antes del envío de un análisis se presenta una previsión de costo; después, el historial muestra tokens de entrada, salida visible y razonamiento, costos estimados de entrada y salida, y tarifa con su fecha. Al seleccionar paper se ve el acumulado de la colección; dentro de cada paper, su acumulado particular. `N/D` significa información no disponible, no costo cero.

La pantalla de cada paper presenta cuadros para alcance configurable, bloques seleccionados e índice, cobertura de extracción, previsión de costo, consumo acumulado, historial y acciones. Los costos se separan con líneas horizontales y se estiman al abrir el paper, sin enviar solicitudes. Se distinguen del consumo histórico. Los bordes y textos se ajustan al ancho de consola. La salida real no se conoce antes de generar; se muestra el escenario con el límite configurado.

No es necesario reinicializar una base existente: la apertura normal aplica la migración aditiva y conserva sus registros. `.env` y variantes quedan excluidos de Git; la excepción es `.env.example`, que se comparte sin clave para facilitar la configuración a otros usuarios. Las instrucciones y los modelos pueden consultarse en la [documentación de salidas estructuradas de Gemini](https://ai.google.dev/gemini-api/docs/structured-output) y en la [referencia de generateContent](https://ai.google.dev/api/generate-content).

### Consultar todas las tablas de un proyecto

La opción `5` conserva el lector de archivos. Después de elegir un proyecto, `t` abre el catálogo de sus 22 tablas SQLite, con las cantidades de registros de todas las versiones, incluidas las tablas vacías. La misma consulta está disponible en `8 → proyecto → 3`, con acceso a solicitudes de lotes, revisiones complementarias, hallazgos y relaciones, además de los datos de las fases anteriores.

Se puede elegir una tabla por número o nombre. Sus registros se muestran de cinco en cinco, con IDs y metadatos resumidos; `n` y `p` cambian de página. Un número abre un registro de la página; `id 3822` o `ID3822` busca una clave primaria directamente. En claves compuestas, por ejemplo `BloquesCandidatosAfirmacion`, los valores se separan por coma en el orden indicado: `id UUID,bloque_id`. La consulta vuelve a filtrar por proyecto al abrir el registro, también en búsquedas directas.

La ficha del registro enumera todos sus campos y muestra una vista previa. Seleccionar el número de campo abre el valor completo, formateando JSON cuando es posible; los campos completos no se truncan. `r número` muestra el texto almacenado sin reformatearlo y `j` muestra la fila completa en JSON. Los datos grandes como `contenido`, `fuente_json`, `entrada_json`, `respuesta_json` y matrices se recuperan solo al abrir su registro, no en los listados. `c` en una tabla muestra columnas, tipos, clave primaria y relaciones simples o compuestas.

`storage/project_repository.py` define consultas explícitas y parametrizadas para cada relación de pertenencia. `project_related_tables()` calcula cantidades; `list_project_records()` pagina los resúmenes; `get_project_record()` abre la fila completa y `project_table_info()` describe su esquema. Se usa una lista cerrada de tablas y se mantienen separados `FILE_TABLES` y el registro de archivos, porque las tablas de análisis no representan archivos del dataset. Las conexiones del explorador usan `mode=ro`: no migran, modifican datos, importan archivos ni hacen llamadas a IA. Las bases históricas muestran las tablas disponibles en su esquema.

`test_project_browser.py` comprueba las 22 tablas, versiones históricas, aislamiento entre proyectos, claves simples y compuestas, rechazo de tablas ajenas y paginación inválida, lectura de JSON completo, conservación de ceros y acceso desde ambos menús. Las pruebas comparan la base antes y después para comprobar que la consulta no la modifica.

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

`test_ia_integration.py` utiliza respuestas simuladas y bases temporales, sin enviar papers ni consumir API. Comprueba reutilización sin clave, errores sin reintentos, integridad de las relaciones, eliminación respaldada, reversión ante fallos, recuperación de interrupciones, bloqueo de solicitudes duplicadas y seguimiento de la espera. También valida el contrato HTTPS de Gemini y la navegación del menú. El contador se prueba con razonamiento, caché del proveedor, entrada de herramientas, cambio de tarifa por fecha, conservación de tarifas históricas, errores con uso, costos desconocidos, subtotales parciales y consultas `countTokens` sin generación. Estas pruebas verifican el funcionamiento de la integración; la calidad semántica y el funcionamiento con una cuenta real requieren una prueba posterior con credenciales.

`test_ia_phase1.py` verifica el envío exclusivo de página 1 e índice completo, la correspondencia literal sin reparar símbolos ni espacios, los UUID globales, las listas vacías, el rechazo de IDs inexistentes o de otra estructura, la conservación del JSON original y las revisiones manuales de utilidad y pertinencia. La calidad de las afirmaciones y la pertinencia semántica siguen requiriendo revisión.

`test_extraction_scope.py` verifica las siete opciones, combinaciones sin duplicar bloques, subsecciones, IDs manuales inválidos, secciones ausentes, bloques vacíos y selección en orden documental. Comprueba que todo el alcance se envía junto cuando cabe, que los lotes solo aparecen al superar el límite, y que cada solicitud lleva un único índice completo, la consolidación textual con todos sus orígenes y candidatos, la conservación de variantes, la independencia de coberturas, fuentes fuera de página 1 y su paso a fase 2, caché, reanudación, costos sin doble conteo, cierres bruscos, bloqueos, cambios de fuente o de confirmación, JSON parciales e inválidos, reversión transaccional, eliminación respaldada y ausencia de recreación tras borrar un análisis. El menú se prueba con configuración manual, respuestas originales por intento y revisión de utilidad/pertinencia. Son respuestas simuladas, sin consumir Gemini ni certificar equivalencia semántica o veredictos científicos.

`test_ia_phase2.py` comprueba recuperación de bloques asociados sin abrir PDF, selección manual, contrato de respuesta, fragmentos literales y ambiguos, rechazo de IDs/tipos ajenos, conservación de JSON y consumo ante errores, estados de revisión, cobertura única, progreso y resolución, listas y denominadores vacíos, caché, historial por pasadas, cambios de fuente, interrupciones y cierre brusco, bloqueos activos, ausencia de reintentos, eliminación respaldada de análisis/proyectos, reversión ante fallo de guardado, menú y contadores de tokens. Incluye la confirmación del procesamiento secuencial, omisión de evaluaciones vigentes, detención ante el primer error y rechazo de cambios posteriores a la confirmación. Reproduce diferencias de maquetación y comprueba el mapa de offsets Unicode, rechazo de cifras/símbolos/guiones distintos, ambigüedad y citas duplicadas, auditoría del fragmento recibido y recuperación local sin red ni nuevo consumo; también conserva el error ante fuentes cambiadas, fallo transaccional o selección de otra afirmación. Todos los resultados de IA son simulados; las pruebas no certifican sus veredictos científicos.

`test_claims_migration.py` reproduce una base con ambos esquemas y fuentes antiguas no vacías. Comprueba la consolidación de afirmaciones y el esquema actual de 22 tablas, conservación exacta de registros, citas, valores JSON, IDs de fase 1, revisiones, relaciones, respuestas y consumo; respaldo íntegro; reapertura sin nueva migración; reutilización de caché sin API; reversión ante fallos; lectura histórica; eliminación respaldada de análisis y proyectos; y compatibilidad con las primeras versiones sin título, evidencia ni tipo de fuente. Sustituye las pruebas del envío completo antiguo, retirado de la generación actual.

Las pruebas de transporte cubren la espera configurable, timeout directo y dentro de `URLError`, reinicio y permisos de red, DNS, certificados y timeout HTTP `504`. También simulan una interrupción real del hilo principal con la petición auxiliar bloqueada, el agotamiento del límite total durante una respuesta parcial, el cierre del socket, la cancelación antes de completar la conexión y una respuesta válida tardía de fase 2. Comprueban que cada fallo realiza un solo intento, libera el bloqueo de ejecución, conserva un diagnóstico sin datos sensibles, mantiene el costo desconocido cuando no llegó el uso y nunca guarda un resultado tardío. Las solicitudes completadas mantienen su cuerpo y sus tokens originales.

Las pruebas de eliminación de análisis verifican el respaldo de citas mixtas, el borrado individual y del historial entre versiones y estados, el aislamiento de otros papers y la conservación de documentos y matrices. Cubren la cancelación del menú sin red, la selección ajena o desactualizada, el fallo del respaldo, los cambios concurrentes, la reversión de un borrado incompleto y la llegada de una respuesta después de eliminar su registro en proceso. Todas estas eliminaciones se ejecutan sobre bases temporales.

Las pruebas de ejecución comprueban interrupciones por teclado y salida del proceso, los mensajes de espera sin duplicar peticiones, el retorno al menú y la conservación del uso recibido antes de interrumpir una validación. Un subproceso de prueba termina con `os._exit()` para verificar la recuperación de un cierre brusco real, sin API. Otra prueba mantiene un bloqueo activo con una fecha antigua y comprueba que no se cierre ni se duplique con `force=True`. Los intentos anteriores sin seguimiento exigen confirmación; cancelar esa recuperación conserva su estado.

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
