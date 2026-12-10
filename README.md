# Robotix Paper Review

Robotix extracts claims from scientific papers, checks them against relevant passages and table cells, and exports review dossiers as HTML and JSON. Use `initialize.py` to run the full workflow one paper at a time. The menu labels are in Spanish.

## 1. Install and open the console

Install **Python 3.11 or newer**. Clone or download the repository, then open a terminal in the project folder.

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

Once the dependencies are installed, use the last command to reopen the console. On Debian or Ubuntu, install `python3-venv` if Python cannot create the environment.

## 2. Prepare the paper and its tables

Organize the inputs in a dataset folder. You can select a collection already on your computer.

```text
dataset/
└── project-name/
    ├── paper.pdf
    ├── data/           # Optional
    └── supplements/    # Optional
```

1. **`1` · Initialize SQLite.** Use this on the first run if the menu shows `pendiente de inicializar`. If `database.db` is already `disponible`, skip this step. If asked whether to delete an existing database, answer `n` to keep it.
2. **`2` · Select the dataset.** Choose the parent folder that contains the projects. Use `3` to inspect its folder tree. On a terminal without a graphical folder picker, type the path when prompted.
3. **`4` · Import one project.** Pick its number from the list. This extracts the PDF text, builds a section and block index, and locates tables. Use `5` to inspect the stored records or `6` to explore the document structure.
4. **`7` · Extract table cells.** Choose the paper and press `x` to process its pending tables. Choose a table from the list to inspect the matrix. `f` opens its details and `e` archives it. Verification can use the saved matrix after the second pass.

Use `0` to return to the previous menu. When the program asks for a list number, use the displayed number. When it asks for an analysis or verification ID, use the ID shown in its history.

## 3. Configure Gemini

The AI workflow in `initialize.py` uses Gemini. If `.env` is missing, copy `.env.example` to `.env` in the project folder. Add your key to `GEMINI_API_KEY` and set `GEMINI_MODEL` to a model available to your account. Keep `.env` local. Extraction and verification send selected content to Gemini after you confirm the estimated usage.

## 4. Extract and verify claims

1. **Extract claims.** Open **`9`**, select the paper, and press **`a`** to choose the scope. The default is the first page. You can select the abstract, results, discussion, conclusions, the full document, or specific blocks. Press **`g`** to save the selection, then **`n`** to extract, resume, or reuse a matching result. Use **`r`** to request a fresh extraction, or enter an analysis ID to open a saved result.
2. **Verify evidence.** In the extraction result, press **`f`**, then **`t`** to verify pending claims. Open a claim such as **`A1`** to inspect its history. Within that claim, **`b`** shows the selected passages and matrices. Enter a verification ID to read its verdict, reasoning, and citations.
3. **Review remaining text (optional).** From verification, press **`c`**, then **`n`** to process unread blocks in batches. When the complementary review ends, press **`v`** to return to verification, then **`t`** to evaluate new claims and update any affected verdicts.

Results are saved in SQLite as each step completes. After an interruption, reopen the same analysis and use `t` for pending verifications or `n` in the complementary menu for pending blocks. A saved verification with an error can be checked again locally with `l` inside the claim.

## 5. Export the report

Press **`o`** in verification or complementary review to export the current analysis. From the main menu, **`10`** lets you export a selected paper or use **`t`** for the collection. The program creates a directory under `outputs/` with an `index.html`, the collection summary, and individual HTML and JSON dossiers. Press **`a`** at the export prompt to open the HTML index. Export runs locally.

Repeat steps 2, 4, and 5 for other papers. The output includes provisional verdicts, citations, coverage, and outstanding questions. The verification progress counts evaluated claims among those extracted. Document coverage tracks reviewed blocks.

## Architecture and limits

| Component | Purpose |
| --- | --- |
| `initialize.py`, `ui/` | Main console and navigation |
| `extractors/`, `structure/` | File readers, document indexing, and table reconstruction |
| `services/`, `storage/` | Document ingestion, report export, and SQLite persistence |
| `ia_integration/` | Claim extraction, evidence verification, complementary review, and model adapters |

Scanned pages and complex table layouts can produce extraction errors. Claim coverage depends on the selected scope and model. Verification covers evidence in the extracted text and tables. Figure interpretation, supplementary evidence review, and result reproduction through code execution require additional work.

For a guided review, open `launcher.py` with the Python inside `.venv`. Choose **`8`** to set up the dataset, papers, scope, and AI provider. Then press **`4`**. The launcher prepares each paper and opens its pending tables so you can compare them with the original PDF. In the table view, **`4`** approves the matrix and **`0`** pauses. Approvals are saved, so you can resume later. The launcher then asks before sending content to the AI provider, lets you inspect extracted claims, and guides you through verification and export. Use **`7`** to open the manual console. See the [Spanish console guide](docs/GUIA_INITIALIZE.md) and the [launcher notes](docs/ESTRUCTURA.md#launcher-de-revisión) for more details.

To run the tests, use the Python inside `.venv` with `-m unittest discover -s tests`. The tests use local fixtures and simulated AI responses.
