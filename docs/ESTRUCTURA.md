# Estructura del proyecto y decisiones de organización

Actualizado: 8 de diciembre de 2026.

El proyecto permite seleccionar un dataset, extraer un proyecto científico a la vez, guardar sus archivos en SQLite y explorar la estructura interna de sus papers. La etapa de trabajo con tablas permite visualizar y archivar individualmente las tablas que ya contiene la extracción guardada del paper. El código está separado por responsabilidades para incorporar nuevos formatos, mejorar la detección documental y ampliar las consultas de consola de forma independiente.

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
│   ├── pdf_table_extractor.py
│   ├── csv_extractor.py
│   ├── xlsx_extractor.py
│   ├── xls_extractor.py
│   ├── rda_extractor.py
│   └── text_extractor.py
├── services/
│   ├── __init__.py
│   ├── ingestion.py
│   ├── structure_service.py
│   └── table_service.py
├── storage/
│   ├── __init__.py
│   ├── repository.py
│   ├── structure_repository.py
│   └── table_repository.py
├── structure/
│   ├── __init__.py
│   ├── paper_structure.py
│   └── document_layout.py
├── ui/
│   ├── __init__.py
│   ├── console_formatting.py
│   ├── database_viewer.py
│   ├── dataset_structure.py
│   ├── structure_viewer.py
│   └── table_viewer.py
├── tests/
│   ├── test_pipeline.py
│   ├── test_structure.py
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
- `pdf_extractor.py` utiliza PyMuPDF para recuperar texto, bloques, tablas, metadatos y conteos de palabras por página.
- `pdf_layout.py` obtiene líneas, fuentes, tamaños, negritas, coordenadas y posiciones de caracteres dentro de los bloques.
- `pdf_table_extractor.py` valida las matrices ya extraídas, señala incidencias tabulares y genera un recorte PNG de referencia del original. La detección de tablas pertenece a `pdf_extractor.py`, durante la extracción del proyecto.
- `csv_extractor.py` conserva filas y valores como texto, incluidos encabezados repetidos y ceros iniciales.
- `xlsx_extractor.py` utiliza openpyxl para recuperar todas las hojas, fórmulas y valores calculados almacenados.
- `xls_extractor.py` utiliza xlrd para leer el formato histórico de Excel.
- `rda_extractor.py` utiliza pyreadr para recuperar objetos tabulares compatibles de R.
- `text_extractor.py` conserva documentación textual, incluidos archivos Markdown, documentación de R, `LICENSE` y `DESCRIPTION`.

En `services/`, [ingestion.py](../services/ingestion.py) identifica proyectos que contienen `paper.pdf`, procesa sus archivos, evita duplicados y produce el informe de la ejecución. `structure_service.py` genera o reutiliza la estructura de un paper a partir de su extracción guardada. [table_service.py](../services/table_service.py) recupera una tabla guardada y archiva su matriz original y sus referencias en formatos reutilizables. El PDF solo se consulta para producir el recorte de referencia, comprobando su identidad.

En `storage/`, [repository.py](../storage/repository.py) administra los proyectos y documentos. [structure_repository.py](../storage/structure_repository.py) añade las tablas documentales, guarda versiones y consulta secciones y bloques. [table_repository.py](../storage/table_repository.py) conserva las revisiones de tablas extraídas y su estado de revisión manual.

En `structure/`, [paper_structure.py](../structure/paper_structure.py) propone una jerarquía usando encabezados, marcadores y tipografía. `document_layout.py` estima el orden de lectura mediante las posiciones de los bloques; lo comparten el detector y el visor.

En `ui/`, `dataset_structure.py` muestra el árbol del dataset; `database_viewer.py` permite leer los archivos extraídos; `structure_viewer.py` permite explorar secciones, bloques, perfiles y versiones; `table_viewer.py` permite seleccionar una tabla de la extracción guardada, recorrer sus filas y columnas y archivarla individualmente. `console_formatting.py` adapta párrafos, paneles y tablas al ancho de la terminal.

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
| `TablasArchivadas` | Revisiones de una región tabular: matriz JSON, método, huella, carpeta de exportación, manifiesto y revisión manual. |

`Secciones.padre_id` expresa la jerarquía de subsecciones. `Bloques.seccion_id` puede ser nulo: el texto que no se logra asignar conserva su identidad y procedencia. Las claves foráneas compuestas impiden relacionar un bloque o una sección hija con una sección de otra estructura.

### Extracción y estructura documental

El JSON de `contenido` conserva la extracción del archivo. La estructura relacional organiza esa información para consultarla por sección, tipo de bloque o página.

Cada versión de `EstructurasPaper` guarda:

- El `paper_id`, la huella del PDF y la huella de la extracción utilizada.
- La versión del detector y una copia del JSON fuente en `fuente_json`.
- El título sugerido, el perfil del documento y el estado de revisión.

Cada bloque textual incluye `origen`, `inicio_caracter` y `fin_caracter`. Los offsets son índices de caracteres Unicode de Python, con inicio inclusivo y fin exclusivo, dentro del texto señalado por `origen`. Esto permite volver al fragmento exacto que sustentará una futura vinculación de sintaxis.

Las tablas detectadas conservan su representación estructurada en `Bloques.datos`. Sus offsets textuales son nulos porque esa representación apunta al objeto de tabla del JSON fuente.

Generar de nuevo la misma estructura conserva sus IDs. Un cambio de fuente, extracción o detector puede producir otra versión, manteniendo las anteriores y una única estructura activa por paper.

### Tablas individuales y archivado

`Bloques` conserva las tablas detectadas durante la extracción del documento. `TablasArchivadas.bloque_id` vincula cada revisión de trabajo con ese bloque y, a través de él, con el paper, proyecto y versión de estructura. Esta tabla SQLite contiene registros de tablas del PDF; sus filas y columnas se guardan como una matriz en `datos_json`.

La opción `7` trabaja exclusivamente con los bloques de tipo `tabla` que proceden de la extracción guardada de `Papers`. Cada tabla mantiene sus filas, columnas, página, bloque y versión de origen. Las tablas de archivos CSV o Excel de `Data` y `Supplements` pertenecen a sus respectivos lectores y quedan fuera de esta etapa.

El archivado utiliza la matriz original del bloque y rechaza matrices modificadas, concatenadas o producidas por una nueva detección. El JSON de `Papers.contenido`, los bloques y los archivos anteriores se conservan. Volver a archivar la misma tabla reutiliza su registro si los archivos siguen íntegros. Un archivo modificado o eliminado se comunica y no se sobrescribe.

Los archivados anteriores obtenidos mediante otros métodos se conservan en SQLite y en disco, pero la lista y el historial de esta etapa muestran solo el método `guardado`, correspondiente a las tablas de la extracción original. La revisión de un archivado identifica su registro y no significa que se hayan unido distintas tablas.

El estado `pendiente` o `revisado` se asigna manualmente, junto con una nota. Es independiente del estado de exportación `completo` o `parcial`: disponer de todos los formatos no confirma que las celdas hayan sido interpretadas correctamente.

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
| `4` | Seleccionar un proyecto, extraerlo y guardar sus documentos y estructuras. |
| `5` | Consultar los registros y leer el contenido extraído. |
| `6` | Explorar la estructura interna de un paper, sus versiones y su perfil. |
| `7` | Visualizar y archivar individualmente las tablas del texto ya extraído del paper. |
| `0` | Salir. |

La opción `6` puede generar la estructura desde la extracción guardada y aplica la migración aditiva cuando una base existente todavía carece de las tablas documentales.

En el visor PDF, `n` y `p` cambian de página; un número permite saltar; `c` muestra conteos; `r` muestra el texto guardado sin reformatear; `j` muestra el JSON; `o` solicita abrir el original; `s` abre la estructura de un documento de `Papers`.

En el explorador de estructura, un número selecciona una sección con sus subsecciones. `b` muestra bloques sin sección; `t`, todos los bloques; `v`, versiones; `p`, perfiles; `g`, generación o actualización.

El explorador abre con una ficha del paper y un índice jerárquico compacto. Cada apartado muestra su rango de páginas y el número de bloques, incluidas sus subsecciones. Los nombres amigables del índice corresponden a las categorías sugeridas; los encabezados originales se conservan en la vista técnica.

`f` busca texto en todos los bloques de la versión seleccionada y `k` permite filtrar por tipo, por ejemplo párrafos, tablas o referencias. El contenido se presenta como fichas con número de bloque y página. `d` activa los detalles técnicos: IDs de SQLite, encabezados originales, confianza, fuente, coordenadas y posiciones de caracteres. La separación entre lectura y trazabilidad mantiene el índice despejado y permite auditar la extracción cuando se necesita.

Los conteos de palabras del PDF comparan la capa de texto con el campo de texto extraído. Las imágenes requieren OCR y las diferencias de conteo pueden deberse a la separación de palabras. Las incidencias de extracción quedan disponibles para revisión.

### Trabajar una tabla del paper

1. Entrar en la opción `7`, seleccionar un paper guardado y una tabla de su extracción. Se muestran página, filas, columnas y cantidad de archivados de esa tabla original. `v` permite consultar otra versión de la estructura guardada.
2. Recorrer la matriz con `n` y `p` para filas y `>` y `<` para columnas. La ventana muestra hasta ocho filas y tres columnas; el archivado incluye siempre la matriz completa. `C1`, `C2`, etc. son etiquetas de navegación, y la primera fila no se convierte automáticamente en encabezado.
3. Consultar `m` para ver incidencias y procedencia; `o` solicita abrir el PDF original en la página correspondiente.
4. Usar `e` para archivar exclusivamente esa tabla con sus datos originales. `h` recupera un archivado de la misma tabla extraída; `i` solicita abrir su recorte PNG; `s` permite registrar el estado y la nota de revisión manual. `0` vuelve a la lista.

Esta opción no vuelve a detectar tablas en el PDF ni ofrece edición de regiones o selección de métodos de extracción. La visualización y el archivado funcionan con la matriz guardada aunque el PDF original no esté disponible; en ese caso se informa de la ausencia del recorte.

Cada revisión se guarda en:

```text
exports/proyecto_<id>/paper_<id>/estructura_<id>/bloque_<id>/revision_<n>/
├── tabla.json
├── tabla.csv
├── tabla.xlsx
├── original.png
└── manifiesto.json
```

- `tabla.json` conserva la matriz íntegra y su procedencia, incluidos valores `null`, cadenas vacías y tipos de celda.
- `tabla.csv` conserva todas las filas, con codificación UTF-8 con BOM y celdas entre comillas. Los saltos de línea internos permanecen dentro de la celda.
- `tabla.xlsx` contiene las hojas **Tabla** y **Origen**. Los textos permanecen como texto literal para conservar ceros iniciales y evitar convertirlos en fórmulas.
- `original.png` es el recorte de referencia del PDF, generado a 160 ppp.
- `manifiesto.json` identifica fuente, página, región, método, revisiones, incidencias y huellas SHA-256 de los archivos exportados. El estado de revisión incluido en los archivos corresponde al momento del archivado; el estado actual se consulta en SQLite.

CSV y Excel pueden mostrar igual una cadena vacía y un valor nulo; `tabla.json` conserva la distinción. Si falta el PDF original o no puede generarse Excel, se archivan los formatos disponibles y se registra el resultado como parcial. Un fallo de escritura cancela la operación y revierte su registro. La actualización de esquema es aditiva y preserva los registros existentes.

Cada entrada representa una tabla tal como quedó en la extracción de una página. Las tablas se trabajan por separado, incluidas las continuaciones. Las filas que ya quedaron fusionadas en la extracción, las columnas sin separar y los números con espacios se señalan cuando son detectables; requieren comparación con el original. Esta etapa conserva esos resultados y no combina tablas, aplica OCR ni modifica los valores científicos. Si la extracción guardada no contiene tablas, la opción lo informa; no inicia una nueva detección.

## Verificación y mantenimiento

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -v
```

`test_pipeline.py` cubre formatos, persistencia y visores. `test_structure.py` cubre migración aditiva, jerarquías, referencias al texto fuente, claves foráneas, versiones y consulta de bloques. `test_tables.py` cubre consulta de tablas guardadas sin nueva detección, archivado independiente, rechazo de matrices alteradas o combinadas, navegación, exportación completa y parcial, ceros iniciales, integridad de archivos, revisiones, claves foráneas y reversión ante errores.

Para mantener la organización:

1. Añadir un lector nuevo en `extractors/` y registrarlo en `dispatcher.py`; declarar su dependencia cuando corresponda.
2. Mantener las consultas y migraciones en `storage/`, y la coordinación de procesos en `services/`.
3. Concentrar la detección documental en `structure/` y el formato de presentación en `ui/`.
4. Revisar `EXTRACTOR_VERSIONS` cuando cambie la extracción y `DETECTOR_VERSION` cuando cambie la interpretación estructural, para que el control de versiones refleje el algoritmo utilizado.
5. Actualizar este documento cuando cambien las carpetas, responsabilidades, relaciones de datos o acciones del menú.
