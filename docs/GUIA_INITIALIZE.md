# Flujo completo con `initialize.py`

La ruta para un paper nuevo es **`2 → 4 → 7 → 9 → 10`**. En la opción `9` se extraen las afirmaciones, se verifican y, si lo eliges, se hace la revisión complementaria. Repite el flujo por cada paper.

## 1. Entrar y preparar el proyecto

Si el launcher está esperando una respuesta, ciérralo con `Ctrl+C`. Desde la carpeta del proyecto, ejecuta en PowerShell:

```powershell
.\.venv\Scripts\python.exe .\initialize.py
```

Si aún no tienes `.venv`, créalo e instala las dependencias:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

En Linux, usa `python3 -m venv .venv`, `.venv/bin/python -m pip install -r requirements.txt` y `.venv/bin/python initialize.py`.

1. **Base de datos.** Mira la línea `Base de datos` en el menú. Si está `disponible`, continúa con esa base. Usa `1` si está `pendiente de inicializar`. Si aparece una confirmación para borrar una base existente, responde `n` para conservar los datos.
2. **Dataset (`2`).** Selecciona la carpeta que contiene las carpetas de los proyectos. En la colección del hackatón es `dataset/AI_Robotix_Hackathon_Papers`. Cada proyecto necesita un `paper.pdf`. Junto a él pueden estar `data/` y `supplements/`. Usa `3` para ver el árbol de carpetas. Si el menú ya muestra la carpeta correcta, ve directamente al paso siguiente.
3. **Primera pasada (`4`).** Elige el proyecto por su número en la lista. El programa registra los archivos, extrae el texto, construye el índice del paper y localiza las tablas. Puedes consultar lo guardado en `5` y la estructura por secciones y páginas en `6`.
4. **Segunda pasada (`7`).** Elige el paper y escribe `x` para extraer las matrices pendientes. Luego puedes elegir el número de una tabla para verla. En su ficha, `f` muestra sus encabezados y `e` permite archivarla. La fase 2 puede usar las matrices guardadas desde la segunda pasada; archivar una tabla es opcional.

`0` vuelve al menú anterior o sale desde el menú principal. Usa el número mostrado en cada lista. El número de la lista y el ID de SQLite pueden ser distintos.

## 2. Configurar Gemini para la opción `9`

Cuando entras directamente por `initialize.py`, la opción `9` usa Gemini. Al lado de `initialize.py`, abre el archivo `.env`. Si todavía no existe, créalo una sola vez:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Pon tu clave en `GEMINI_API_KEY`, justo después de `=`. En `GEMINI_MODEL` puedes indicar el identificador de un modelo disponible en tu cuenta. Puedes dejar `GEMINI_TIMEOUT_SECONDS=300` como punto de partida. Guarda el archivo y vuelve a abrir el programa si ya lo tenías abierto. Los menús `1` a `8` y la exportación en `10` funcionan de forma local.

## 3. Extraer afirmaciones · fase 1

1. En el menú principal entra en **`9`** y elige el paper.
2. Para aprovechar resultados guardados, escribe el **ID del análisis** que aparece en `Historial de análisis`. Desde su resultado puedes abrir directamente `f`.
3. Para una primera extracción, entra en **`a`** para elegir el alcance. `1` es primera página, `2` abstract, `3` resultados, `4` discusión, `5` conclusiones y `6` documento completo. La primera página viene marcada. Un número individual alterna su marca y varios números separados por espacios marcan esas partes. `g` o `Enter` guarda la selección. Para empezar puedes conservar la primera página. Dentro del selector, `b` permite ingresar IDs de bloques y `i` muestra el índice.
4. Escribe **`n`** para extraer, continuar o reutilizar el resultado que coincida con la configuración. Usa **`r`** cuando quieras iniciar otro análisis. Revisa la previsión de consumo y confirma con `s` si quieres enviar el texto a Gemini.
5. En el resultado, **`f`** abre la verificación, **`j`** muestra el JSON y **`x`** abre el seguimiento por bloques de las extracciones con alcance configurable.

## 4. Verificar evidencia · fase 2

1. Desde el resultado de fase 1, entra en **`f`**. También puedes usar `f` desde el menú de IA y elegir el ID del análisis cuando haya varios.
2. Escribe **`t`** para verificar las afirmaciones pendientes. Revisa la estimación y responde `s` si quieres continuar. Gemini recibe los bloques relacionados y las matrices disponibles que el sistema seleccionó para cada afirmación.
3. Para inspeccionar una afirmación, escribe su etiqueta, por ejemplo **`A1`**. Dentro, `b` muestra los bloques y matrices seleccionados. Escribe el **ID de una verificación** del historial para abrir su veredicto, justificación, citas y costos.
4. Si una secuencia se detiene, las verificaciones anteriores quedan guardadas. En la afirmación, `l` permite revalidar localmente una respuesta guardada con error, si aún cumple los controles. Volver a `t` procesa las pendientes y puede consumir tokens.

`Verified`, `Contradicted` y `Cannot be assessed` son veredictos provisionales. **`4/4 evaluadas`** indica que se evaluaron las cuatro afirmaciones identificadas. La cobertura documental mide los bloques que se revisaron.

## 5. Revisar el resto del texto · fase 3 opcional

1. Desde fase 2, escribe **`c`** para abrir la revisión complementaria del mismo análisis.
2. Escribe **`n`** o **`t`** para procesar los bloques de texto pendientes. Revisa el costo de los lotes y confirma con `s` si quieres ejecutarlos. Si se interrumpe, vuelve a este menú y usa `n` para continuar.
3. Cuando termine, escribe **`v`** para volver a fase 2 y **`t`** para evaluar las afirmaciones nuevas o aquellas cuya evaluación quedó pendiente de actualizar por cambios en la evidencia.

## 6. Generar el expediente · fase 5

Desde fase 2 o fase 3, escribe **`o`** para exportar **ese análisis**. También puedes volver al menú principal y usar **`10`**, elegir un paper o escribir `t` para generar los expedientes disponibles de la colección.

En la pantalla final, escribe **`a`** para abrir el índice en el navegador. El sistema guarda `index.html`, `resumen_coleccion.json` y los expedientes individuales en una carpeta nueva dentro de `outputs/`. La exportación reutiliza SQLite y no consume tokens.

Para administrar el trabajo previo, usa **`8`** para consultar o releer proyectos, y el historial de **`9`** para abrir análisis guardados. La revisión actual cubre texto y matrices de las tablas extraídas. La interpretación de figuras, el contraste de suplementos y la reproducción mediante código siguen pendientes.
