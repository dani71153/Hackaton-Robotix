# Robotix Paper Review

Robotix extracts claims from scientific papers, checks them against traceable text and table cells, and exports review dossiers as HTML and JSON. The interactive menus currently use Spanish.

For the full manual workflow, see the [step-by-step `initialize.py` guide in Spanish](docs/GUIA_INITIALIZE.md).

## Quick start

Install **Python 3.11 or newer**. Download and extract the repository ZIP, or clone the repository, then run from the project directory:

| Windows (PowerShell or Command Prompt) | Linux |
| --- | --- |
| `.\start.bat` | `sh start.sh` |

The first run creates `.venv`, installs `requirements.txt`, and opens `launcher.py`. The launcher initializes SQLite and the local directories. On Debian or Ubuntu, install `python3-venv` if Python cannot create the environment. The folder picker is optional. You can type paths on systems without Tk or a desktop.

## Configure and run

1. Put PDFs in `dataset/<project>/paper.pdf`. Optional `data/` and `supplements/` folders sit beside `paper.pdf`. You can also point the launcher at an existing collection.
2. Choose **`c`** to select papers, extraction scope, paths, and provider. Enter a key with **`k`** or set the provider's environment variable (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `MISTRAL_API_KEY`, or `GEMINI_API_KEY`). For Gemini you can also copy `.env.example` to `.env` and fill in the key. A custom OpenAI-compatible endpoint uses the variable specified in its profile.
3. Use **`v`** to test the provider and **`r`** to run or resume. The test sends a short prompt and can consume tokens. A review sends selected content to the configured provider. **`a`** opens the advanced menu. The launcher saves settings in `launcher.json` and offers session or system credential storage separately.

For unattended execution, save the configuration and run `.\start.bat --run` or `sh start.sh --run`. `--config path.json` loads another profile. Relative paths in a saved profile resolve from the profile's directory. `--init` prepares the folders and database without calling a provider.

The workflow reuses saved preprocessing, claims, and verifications. By default, `outputs/` contains the HTML index and dossiers, JSON summaries, and a JSONL progress and error log. The database and all outputs stay local unless you explicitly share them.

## Architecture

| Component | Purpose |
| --- | --- |
| `launcher.py`, `initialize.py`, `ui/` | Launcher, advanced console, and views |
| `extractors/`, `structure/` | File readers, document layout, and table reconstruction |
| `services/`, `storage/` | Workflow, dossier export, and SQLite persistence |
| `ia_integration/` | Provider adapters, claim extraction, verification, and complementary review |

The published source package excludes local datasets, databases, credentials, and generated files. Supply papers and data that you are allowed to process. For the full technical notes, see [docs/ESTRUCTURA.md](docs/ESTRUCTURA.md).

## Limitations and checks

PDF layout, scanned text, and complex tables can produce extraction errors. Claim coverage depends on the chosen scope and model. Verdicts are provisional checks against evidence in the paper. Figures, supplementary evidence review, and reproducibility through code execution require additional work. Provider charges depend on the account and model.

After setup, run `python -m unittest discover -s tests` using the Python inside `.venv`. The test suite uses local fixtures and simulated provider replies.
