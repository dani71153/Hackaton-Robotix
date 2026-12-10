# Robotix Paper Review

Robotix extracts claims from scientific papers, checks them against relevant passages and table cells, and exports review dossiers as HTML and JSON. The menus are in Spanish.

Start with the **[guided launcher](#quick-start-with-the-guided-launcher)** for your first paper. Use the **[manual workflow](#manual-workflow-with-initializepy)** to run each stage yourself.

## Quick start with the guided launcher

### 1. Install and start

Install **Python 3.11 or newer**. Clone or download the repository, then open a terminal in the project folder. Run the command for your system.

**Windows (PowerShell)**

```powershell
.\start.bat
```

**Linux**

```sh
sh ./start.sh
```

The script creates `.venv`, installs the dependencies, and opens `launcher.py`. The launcher prepares SQLite and the output folders. Use the same command next time. On Debian or Ubuntu, install `python3-venv` if Python cannot create the environment.

### 2. Set up your first paper

Put your PDF in its own project folder and name it `paper.pdf`. You can use `dataset/` inside the repository or select a collection already on your computer.

```text
dataset/
└── project-name/
    ├── paper.pdf
    ├── data/           # Optional
    └── supplements/    # Optional
```

1. Choose **`8` · Configuración inicial paso a paso**. Press **Enter** if the dataset folder shown is correct, press **`e`** to browse, or type the folder path.
2. Choose one paper by its number. At **Alcance**, type the numbers of all the parts you want, separated by spaces. The numbers you enter replace the current selection.

   ```text
   ┌─────────────────────────────────────────────────────────────┐
   │ PASO 3 DE 4 · ¿QUÉ PARTES DEL PAPER QUIERES LEER?           │
   ├─────────────────────────────────────────────────────────────┤
   │ Selección actual · Primera página                           │
   │                                                             │
   │ 1  Primera página                                           │
   │ 2  Abstract                                                 │
   │ 3  Resultados                                               │
   │ 4  Discusión                                                │
   │ 5  Conclusiones                                             │
   │ 6  Documento completo                                       │
   │ 7  Selección manual de bloques                              │
   ├─────────────────────────────────────────────────────────────┤
   │ 3       → Solo Resultados                                   │
   │ 2 3 4   → Abstract + Resultados + Discusión                 │
   │ Enter   → Conservar la selección actual                     │
   └─────────────────────────────────────────────────────────────┘
   Alcance: 2 3 4
   ```

   To keep **Primera página** and add **Resultados**, enter **`1 3`**. At the complementary review prompt, press **Enter** to keep it off for this first run.
3. Under **IA Y RESULTADOS**, press **`p`** to choose a provider. Press **Enter** to accept the displayed model, choose an alternative by number, or press **`m`** to enter another model ID. Custom OpenAI-compatible servers ask for the model ID and API URL.
4. If the provider requires a key, press **`k`** and paste the API key from your provider account. The input is hidden. You can save it in the system credential store if available. Press **Enter** on the **IA Y RESULTADOS** screen to save the setup.

### 3. Review and open the report

1. Choose **`4` · Iniciar o retomar la revisión guiada** and answer **`s`** to prepare the paper and open its pending tables.
2. Use **Enter** to page through the matrix. At **Validar tabla**, press **`1`** to open the original PDF and compare its headings and values with the matrix. Press **`4`** and then **Enter** to approve it without a note. If you need to check something first, press **`0`** to pause and use **`4`** from the main menu to resume.
3. After table review, check the extraction estimate and answer **`s`** if you want to send the selected content to the AI provider. When claims appear, press **`1`** to inspect them or **Enter** to continue to verification.
4. When the review finishes, press **`a`** to open the HTML report. The launcher shows the output path. By default the HTML and JSON dossiers are in `outputs/`.

## Manual workflow with `initialize.py`

### 1. Open the console

Choose **`7` · Abrir menú manual** from the launcher to use its saved configuration. To open `initialize.py` directly, use the commands below. If `.venv` already exists with the dependencies installed, run only the last line.

**Windows (PowerShell)**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe .\initialize.py
```

**Linux**

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python initialize.py
```

### 2. Prepare the paper and its tables

1. **`1` · Initialize SQLite.** Use this on the first run if the menu shows `pendiente de inicializar`. If `database.db` is already `disponible`, skip this step. If asked whether to delete an existing database, answer `n` to keep it.
2. **`2` · Select the dataset.** Choose the parent folder that contains the projects. Use `3` to inspect its folder tree. On a terminal without a graphical folder picker, type the path when prompted.
3. **`4` · Import one project.** Pick its number from the list. This extracts the PDF text, builds a section and block index, and locates tables. Use `5` to inspect the stored records or `6` to explore the document structure.
4. **`7` · Extract table cells.** Choose the paper and press `x` to process its pending tables. Choose a table from the list to inspect the matrix. `f` opens its details and `e` archives it. Verification can use the saved matrix after the second pass.

Use `0` to return to the previous menu. When the program asks for a list number, use the displayed number. When it asks for an analysis or verification ID, use the ID shown in its history.

### 3. Configure AI

When you run `initialize.py` directly, it uses Gemini. If `.env` is missing, copy `.env.example` to `.env` in the project folder. Add your key to `GEMINI_API_KEY` and set `GEMINI_MODEL` to a model available to your account. Keep `.env` local. If you opened the manual menu with **`7`**, it uses the launcher's provider and credentials. The console asks for confirmation before sending content for extraction or verification.

### 4. Extract and verify claims

1. **Extract claims.** Open **`9`**, select the paper, and press **`a`** to choose the scope. The first page is selected by default. Enter one number to toggle a section or several numbers separated by spaces to add those sections. Use **`b`** to select specific blocks. Press **`g`** to save the selection, then **`n`** to extract, resume, or reuse a matching result. Use **`r`** to request a fresh extraction, or enter an analysis ID to open a saved result.
2. **Verify evidence.** In the extraction result, press **`f`**, then **`t`** to verify pending claims. Open a claim such as **`A1`** to inspect its history. Within that claim, **`b`** shows the selected passages and matrices. Enter a verification ID to read its verdict, reasoning, and citations.
3. **Review remaining text (optional).** From verification, press **`c`**, then **`n`** to process unread blocks in batches. When the complementary review ends, press **`v`** to return to verification, then **`t`** to evaluate new claims and update any affected verdicts.

Results are saved in SQLite as each step completes. After an interruption, reopen the same analysis and use `t` for pending verifications or `n` in the complementary menu for pending blocks. A saved verification with an error can be checked again locally with `l` inside the claim.

### 5. Export the report

Press **`o`** in verification or complementary review to export the current analysis. From the main menu, **`10`** lets you export a selected paper or use **`t`** for the collection. The program creates a directory under `outputs/` with an `index.html`, the collection summary, and individual HTML and JSON dossiers. Press **`a`** at the export prompt to open the HTML index. Export runs locally.

Repeat steps 2, 4, and 5 for other papers. The output includes provisional verdicts, citations, coverage, and outstanding questions. The verification progress counts evaluated claims among those extracted. Document coverage tracks reviewed blocks.

See the [Spanish console guide](docs/GUIA_INITIALIZE.md) for details on each menu.

## Architecture and limits

| Component | Purpose |
| --- | --- |
| `launcher.py`, `scripts/bootstrap.py` | Guided setup and review, including environment setup |
| `initialize.py`, `ui/` | Main console and navigation |
| `extractors/`, `structure/` | File readers, document indexing, and table reconstruction |
| `services/`, `storage/` | Document ingestion, report export, and SQLite persistence |
| `ia_integration/` | Claim extraction, evidence verification, complementary review, and model adapters |

Scanned pages and complex table layouts can produce extraction errors. Claim coverage depends on the selected scope and model. Verification covers evidence in the extracted text and tables. Figure interpretation, supplementary evidence review, and result reproduction through code execution require additional work.

See the [launcher notes](docs/ESTRUCTURA.md#launcher-de-revisión) for configuration and project structure.

To run the tests, use the Python inside `.venv` with `-m unittest discover -s tests`. The tests use local fixtures and simulated AI responses.
