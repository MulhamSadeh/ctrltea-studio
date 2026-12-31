# Ctrl Tea Studio

A local-first, Arabic-first academic lecture authoring studio for structuring source materials, editing mathematical and scientific content, validating coverage against lecture sources, and exporting editable Word (DOCX) and PDF documents.

---

## مقدمة (Arabic Introduction)

**Ctrl Tea Studio** هو استوديو محلي موجّه لإعداد المحاضرات الجامعية باللغة العربية (مع دعم المحتوى العلمي ثنائي اللغة). يجمع التطبيق في مكان واحد إدارة المقررات والمحاضرات، استخراج المصادر وتصحيحها، فهرسة المحاضرات السابقة والنهائية، التأليف والمراجعة المدعومة بالذكاء الاصطناعي (داخليًا أو عبر حزم تأليف خارجية)، كتابة المعادلات الرياضية الأصلية ورسم المخططات العلمية، ثم تصدير ملفات **DOCX** قابلة للتحرير و**PDF** منسّقة بهوية بصرية موحّدة وخطوط مدمجة.

صُمّم التطبيق ليعمل محليًا مع **SQLite** دون الحاجة إلى نشره على الإنترنت أو الاعتماد على خدمات خارجية عند العمل اليدوي، كما يوفّر كود دعم اختياريًا لوضع **PostgreSQL** متعدد المستخدمين.

---

## Purpose

Preparing polished university lecture notes typically requires juggling handwritten notes, slides, audio transcripts, OCR tools, diagram editors, LaTeX equations, and Word layout fixes. **Ctrl Tea Studio** unifies those steps into a single structured document pipeline:

- Keep lecture content grounded in explicit source files and page-level references.
- Separate **current authoritative lecture sources** from **previous/reference lectures**.
- Preserve native editability for text, tables, code blocks, and Word OMML equations.
- Support both manual authoring and AI-assisted authoring (internal API providers or offline handoff packets for external AI tools).

---

## Main Features

### Arabic Academic Authoring Support
- RTL-first React dashboard and Arabic study-note typography (`Cairo`, `Noto Naskh Arabic`, `Noto Sans Arabic`, `Source Sans 3`, `Source Serif 4`, and `Latin Modern Math`).
- Structured lecture blocks: `definition`, `rule`, `explanation`, `code`, `list`, `example`, `exercise`, `equation`, `figure`, `table`, `note`, and `warning`.
- Bidirectional (RTL/LTR) handling for mixed Arabic prose, English technical terms, inline/display math, and source code blocks.
- Three built-in visual palettes per lecture (`cinnamon`, `honey`, `olive`) while keeping cover artwork colors independent of the body theme.
- Extractive study summaries, Arabic diacritics/tatweel-insensitive search inside the **Study Library**, and revision history with restore support.

### Internal & External AI Authoring Workflows
- **Internal workflow:** Configure supported providers via `.env` (for example, Gemini for authoring, review, style analysis, revision, cleaning, summaries, OCR fallback, and audio transcription fallback; Cohere for Arabic speech transcription; Hugging Face Gradio Spaces for printed OCR and image-to-SVG conversion). Provider tests and usage tracking are available in the dashboard.
- **External (manual packet) workflow:** Generate a self-contained authoring ZIP packet containing runtime instructions, the editorial contract, authoring skill references, manifest, current lecture state, approved source pages, retrieved historical examples, and a validation helper. Run authoring externally and import the resulting `result.json` with schema validation, source-fingerprint verification, diff preview, and selective acceptance.
- **Style profiles:** Upload separate reference lectures, generate a proposed style profile, edit it explicitly, and approve it before authoring. No automatic prompt self-modification or model fine-tuning occurs.
- Runtime prompts and skill references live inside `backend/ctrltea/prompts/` and `backend/ctrltea/skills/ctrltea-lecture-authoring/`.

### Course & Lecture Management
- Create, edit, and delete courses and lectures, with trash/recovery support (`backend/ctrltea/trash.py`).
- Upload multiple source types: plain text, Markdown, PDF, DOCX (via Pandoc parsing), images, and audio recordings (chunked via FFmpeg for transcription).
- Manage page-level extraction, manual correction, exclusion of irrelevant pages, and source roles (`primary`, `transcript`, `previous`, etc.).
- Export and import portable course/lecture ZIP bundles for collaboration across local machines without sharing the SQLite database (`docs/guides/DATA_EXCHANGE_AR.md`).
- Autosave, undo/redo, revision snapshots, and one-click revision restoration.

### Previous & Final Lecture Management
- Manage explicitly approved **final lecture** revisions per course (`backend/ctrltea/finals.py`), supporting PDF and DOCX uploads with SHA-256 digests and version tracking.
- Maintain course-scoped historical archives separate from the active lecture draft.
- Strict source precedence: current lecture notes and approved transcripts remain authoritative for scientific content, while previous/final lectures serve only as structural and stylistic context.
- Retries for failed final-lecture text extraction and original file retrieval.

### Knowledge Indexing & Reference Retrieval
- Incremental, extractive indexing of approved final lectures (`backend/ctrltea/knowledge.py`), extracting bilingual concepts, mathematical notation, and passage tags (`definition`, `law`, `derivation`, `exercise`, `note`, `comparison`, `diagram`, `condition`, `exception`, `solution`, `exam`).
- Bilingual matching and retrieval (`backend/ctrltea/reference_retrieval.py`) to surface relevant historical examples within bounded byte/character budgets.
- Retrieved examples are tagged strictly as untrusted reference data and separated from current lecture evidence.

### Academic Review & Source Coverage
- Dedicated review pipeline (`backend/ctrltea/studio_api.py`, `review_parts.py`, `review_checkpoints.py`) with structured issue categories, severity levels, evidence quotes, and editor-controlled resolution (accept, modify, or keep original).
- Multi-batch checkpointing and resumption for long authoring and review runs.
- Deterministic source-warning checks comparing block references against effective extracted pages.
- Optional standalone deterministic validator suite under `tools/academic_quality/` for inspecting DOCX, PDF, structured JSON, math calculations, control diagrams, SVG safety, and review reports.

### Mathematical Equations & Scientific Diagrams
- Native editable **OMML** equations in Word exports (`backend/ctrltea/mathml.py`), plus portable math fallback rendering (`backend/ctrltea/portable_math.py`) and PDF equation-overlap/ink validation (`backend/ctrltea/pdf_math.py`).
- Built-in diagram editor and renderers supporting:
  - Mathematical plots & signals: `plot`, `step`, `ramp`, `impulse`, `bar`, `histogram`, `scatter` (Matplotlib/NumPy).
  - Control-system block diagrams: `control_diagram` with structured geometry validation (`backend/ctrltea/control_geometry.py`, `control_diagrams.py`).
  - Generic graphs & schematics: `block_diagram`, `circuit`.
  - Sanitized vector graphics: `svg` (rendered via CairoSVG with external reference blocking).
  - Source crops: `source_crop` linked to original PDF/image regions.
- KaTeX preview inside the React editor and live figure preview endpoint.

### DOCX & PDF Export
- Exports editable `.docx` files with native tables, semantic framed blocks, cover page, table of contents, themed footers with native `PAGE` fields, end marker, and code blocks (`backend/ctrltea/exporter.py`, `toc.py`, `pagination.py`, `text_layout.py`).
- Offline embedding of the bundled open-source fonts (`Cairo`, `Noto Naskh Arabic`, `Noto Sans Arabic`, `Source Sans 3`, `Source Serif 4`, `Latin Modern Math`) directly into exported Word documents (`backend/ctrltea/font_embedding.py`).
- PDF conversion via LibreOffice Writer/Math with automated formula visibility and overlap checks.
- Final export approval badge in the Study Library tied to the lecture revision and selected theme.

---

## Technology Stack

| Layer | Technologies |
| --- | --- |
| **Backend** | Python 3.11+, FastAPI, Uvicorn, Pydantic v2, httpx, python-dotenv, python-multipart |
| **Frontend** | React 19, TypeScript 5.8, Vite 6, KaTeX, Lucide React |
| **Database** | SQLite (default local mode); optional PostgreSQL (`psycopg` + `alembic`) |
| **Documents & Math** | `python-docx`, `lxml`, `PyMuPDF`, Pandoc, LibreOffice (Writer + Math), native OMML |
| **Diagrams & Media** | Matplotlib, NumPy, Pillow, CairoSVG, FFmpeg (`imageio-ffmpeg`) |
| **OCR & Validation** | Tesseract (`ara+eng`), `jsonschema`, standalone validators in `tools/academic_quality/` |
| **Auth (optional multi-user)** | `argon2-cffi`, `email-validator`, SMTP/local mail sink |
| **Testing** | pytest, FastAPI TestClient, Playwright (optional browser E2E), Node test runner (frontend helper tests) |

---

## Architecture Overview

```mermaid
flowchart LR
    subgraph UI["React + TypeScript Frontend (Vite)"]
        Studio["Course, Source, Editor & Review UI"]
        Library["Study Library & Final Archive"]
        ExportUI["Theme, Preview & Export UI"]
    end

    subgraph API["FastAPI Backend (backend/ctrltea)"]
        CoreAPI["Core API (api.py)"]
        StudioAPI["Authoring & Review API (studio_api.py)"]
        StudyAPI["Library & Summaries API (study_api.py)"]
        AccountAPI["Accounts & Admin API (account_api.py)"]
        Jobs["Sequential Job Worker (jobs.py)"]
    end

    subgraph Core["Processing & Export Engines"]
        Sources["Sources, OCR & Audio (sources.py, audio.py)"]
        Knowledge["Finals & Retrieval (finals.py, knowledge.py, reference_retrieval.py)"]
        Author["Authoring & Prompts (authoring.py, editorial.py, prompts/, skills/)"]
        Diagrams["Math & Figures (mathml.py, figures.py, control_diagrams.py, vectors.py)"]
        Export["DOCX / PDF Exporter (exporter.py, font_embedding.py, pdf_math.py)"]
    end

    subgraph External["Optional External Tools & Providers"]
        LocalTools["LibreOffice · Pandoc · Tesseract · FFmpeg"]
        AIProviders["Gemini · Cohere · HF Spaces"]
        ExtAI["External AI via Authoring ZIP / result.json"]
    end

    subgraph Storage["Local Storage"]
        DB["SQLite (default) or PostgreSQL"]
        Assets["Bundled OFL/GUST Fonts & Artwork (assets/)"]
    end

    UI --> CoreAPI & StudioAPI & StudyAPI & AccountAPI
    CoreAPI & StudioAPI & StudyAPI --> Jobs
    Jobs --> Sources & Author & Export
    CoreAPI --> Knowledge & Diagrams
    Author --> AIProviders
    Author <--> ExtAI
    Sources --> LocalTools
    Sources --> AIProviders
    Export --> LocalTools
    Export --> Assets
    CoreAPI & StudioAPI & StudyAPI & AccountAPI --> DB
```

---

## Repository Structure

```text
ctrltea-studio/
├── assets/
│   ├── ct-logo.png               # Studio logo
│   ├── fonts/                    # Redistributable OFL/GUST fonts + license texts + sources.json
│   ├── fonts.conf                # Fontconfig configuration
│   └── original/                 # Cover/footer raster artwork and provenance notes
├── backend/
│   └── ctrltea/
│       ├── api.py                # FastAPI entrypoint and core REST routes
│       ├── studio_api.py         # Providers, style profiles, authoring, review routes
│       ├── study_api.py          # Study library and extractive summary routes
│       ├── account_api.py        # Optional multi-user accounts and admin routes
│       ├── authoring.py          # Manual packet builder and result.json import
│       ├── author_validation.py  # Result schema, evidence, and scope validators
│       ├── author_checkpoints.py # Batched authoring checkpoints
│       ├── review_parts.py       # Batched review & reconciliation helpers
│       ├── review_checkpoints.py # Resumable review state
│       ├── editorial.py          # Runtime prompt assembly
│       ├── knowledge.py          # Incremental extractive final-lecture indexing
│       ├── reference_retrieval.py# Bilingual reference matching and retrieval
│       ├── finals.py             # Course-scoped approved final lectures
│       ├── sources.py            # Source ingestion, extraction, and page warnings
│       ├── audio.py              # Audio chunking helpers via FFmpeg
│       ├── word_import.py        # DOCX import parser (via Pandoc)
│       ├── exporter.py           # Native DOCX/PDF export engine
│       ├── font_embedding.py     # Offline font embedding into DOCX packages
│       ├── mathml.py             # LaTeX/MathML to Word OMML conversion
│       ├── pdf_math.py           # PDF formula visibility and overlap checker
│       ├── portable_math.py      # Portable equation rendering fallback
│       ├── figures.py            # Matplotlib & diagram renderer
│       ├── control_diagrams.py   # Control block diagram layout & rendering
│       ├── control_geometry.py   # Geometry validation for control diagrams
│       ├── vectors.py            # SVG sanitizer and CairoSVG conversion
│       ├── theme.py              # Palettes and typography settings
│       ├── store.py              # Local SQLite persistence & migrations
│       ├── database.py           # Database abstraction (SQLite / PostgreSQL)
│       ├── providers.py          # Provider interfaces and Tesseract wrapper
│       ├── gemini.py             # Gemini API adapter
│       ├── remote.py             # Cohere ASR & Hugging Face Gradio Space adapters
│       ├── prompts/              # Runtime authoring, review, clean, and summary prompts
│       └── skills/
│           └── ctrltea-lecture-authoring/ # Runtime authoring skill & references
├── docs/                         # Arabic platform, provider, study, and data-exchange guides
├── examples/
│   ├── demo-lecture.json         # Safe synthetic demo lecture
│   └── seed_demo.py              # Script to seed the demo lecture into a local instance
├── frontend/
│   ├── public/                   # Public logo and OFL notice
│   ├── src/                      # React/TypeScript views, styles, and diagram editors
│   ├── tests/                    # Frontend helper unit tests
│   ├── index.html
│   ├── package.json
│   ├── package-lock.json
│   ├── tsconfig.json
│   └── vite.config.ts
├── migrations/                   # Alembic migrations and SQL schemas
├── scripts/                      # Startup, setup, verification, and E2E scripts
├── tests/                        # Automated pytest suite & safe synthetic fixtures
├── tools/
│   └── academic_quality/         # Standalone deterministic validators & reviewer package
├── alembic.ini
├── compose.yaml                  # Optional PostgreSQL 16 service definition
├── flake.nix                     # Optional NixOS development shell
├── pyproject.toml                # Python package manifest and pytest configuration
├── requirements-*.txt            # Tested dependency pin snapshots
├── Check-Windows.cmd             # Windows environment diagnostics launcher
├── Install-Windows.cmd           # Windows installer launcher
├── Start-Windows.cmd             # Windows local server launcher
├── Run-NixOS-Local.sh            # NixOS local server launcher
├── .env.example                  # Sanitized environment template
└── .gitignore
```

---

## Prerequisites

### Required
- **Python 3.11+** (with `venv` / `pip`)
- **Node.js 20+ / npm** (to build the React frontend from source)

### Required for Full Export, Import, OCR & Audio Support
- **LibreOffice** (Writer and Math) — PDF export and native equation rendering
- **Pandoc** — DOCX import and conversion workflows
- **Cairo** (`libcairo2` / `cairo`) — required by `cairosvg` for SVG rendering on Linux/macOS
- **Tesseract OCR** with Arabic (`ara`) and English (`eng`) trained data — local offline OCR
- **FFmpeg** — audio splitting/conversion for lecture recordings

#### Debian / Ubuntu
```bash
sudo apt install python3-venv pandoc libreoffice-writer libreoffice-math libcairo2 tesseract-ocr tesseract-ocr-ara tesseract-ocr-eng ffmpeg
```

#### Fedora
```bash
sudo dnf install python3 python3-pip cairo pandoc libreoffice-writer libreoffice-math ffmpeg-free tesseract tesseract-langpack-ara tesseract-langpack-eng
```

#### Windows
Use `Install-Windows.cmd` (via WinGet) or install Python 3.12 x64, Pandoc, LibreOffice (including Math), and Tesseract manually. See [docs/platforms/README_WINDOWS_AR.md](docs/platforms/README_WINDOWS_AR.md).

#### NixOS
A `flake.nix` dev shell and `Run-NixOS-Local.sh` launcher are included (binds to `127.0.0.1:8766`).

---

## Installation

1. Clone the repository and enter the project directory:
   ```bash
   git clone https://github.com/MulhamSadeh/ctrltea-studio.git
   cd ctrltea-studio
   ```

2. Create a Python virtual environment and install the backend:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   python -m pip install -e .
   ```
   To include testing and optional PostgreSQL dependencies:
   ```bash
   python -m pip install -e ".[test,postgres]"
   ```
   On Windows (PowerShell):
   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -e .
   ```

3. Install frontend dependencies and build the static bundle:
   ```bash
   cd frontend
   npm ci
   npm run build
   cd ..
   ```

4. *(Optional)* Copy the sanitized environment template if you want to configure AI providers:
   ```bash
   cp .env.example .env
   chmod 600 .env
   ```

---

## Environment Configuration

All configuration variables are documented in [`.env.example`](.env.example).

When launched with `python scripts/start.py --personal`, the launcher loads **only** provider credentials and model/space overrides from `.env` (`GEMINI_API_KEY`, `COHERE_API_KEY`, `HF_TOKEN`, `CTRLTEA_*_ENABLED/MODEL/SPACE/API_NAME`, `CTRLTEA_ASR_*`). Authentication, database backend, data directory, and executable path variables are never loaded from `.env` in personal mode; process environment variables always take priority.

| Category | Key Variables |
| --- | --- |
| **Provider keys** | `GEMINI_API_KEY`, `COHERE_API_KEY`, `HF_TOKEN` |
| **Model overrides** | `CTRLTEA_AUTHOR_MODEL`, `CTRLTEA_REVIEW_MODEL`, `CTRLTEA_STYLE_MODEL`, `CTRLTEA_REVISE_MODEL`, `CTRLTEA_CLEAN_MODEL`, `CTRLTEA_SUMMARY_MODEL`, `CTRLTEA_GEMINI_OCR_MODEL`, `CTRLTEA_GEMINI_AUDIO_MODEL`, `CTRLTEA_ASR_MODEL` |
| **Gradio Spaces** | `CTRLTEA_PRINTED_SPACE`, `CTRLTEA_PRINTED_API_NAME`, `CTRLTEA_SVG_SPACE`, `CTRLTEA_SVG_API_NAME`, `CTRLTEA_HANDWRITTEN_SPACE`, `CTRLTEA_HANDWRITTEN_API_NAME` |
| **Feature toggles** | `CTRLTEA_*_ENABLED` (`1` or `0`) |
| **Local storage & mode** | `CTRLTEA_AUTH_MODE=local`, `CTRLTEA_DB_BACKEND=sqlite`, `CTRLTEA_DATA_DIR` |
| **Optional PostgreSQL / multi-user** | `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `CTRLTEA_DATABASE_URL`, `CTRLTEA_AUTH_DATABASE_URL`, `CTRLTEA_MIGRATION_URL`, `CTRLTEA_AUTH_SECRET`, `CTRLTEA_PUBLIC_ORIGIN`, `CTRLTEA_COOKIE_SECURE`, `CTRLTEA_MAIL_PROVIDER`, `CTRLTEA_SMTP_*` |

Never commit `.env` or share API keys in browser fields, model names, or Space URLs.

---

## Running Locally

### Personal Single-User Mode (Recommended for Local Use)

```bash
source .venv/bin/activate
export CTRLTEA_DATA_DIR="$PWD/data"
python scripts/start.py --personal --port 8765 --open-browser
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765). On first startup with an empty `data/` directory, Ctrl Tea Studio automatically creates `studio.sqlite3` and initializes all tables.

> **Security notice:** Personal/local mode disables account authentication and binds strictly to loopback (`127.0.0.1`). Do **not** expose local mode to a public network or the internet.

### Seeding a Safe Demo Lecture

After starting the server, you can optionally populate it with the synthetic sample lecture:

```bash
python examples/seed_demo.py
```

### Frontend Development Server (Optional)

If iterating on the UI, run the backend on port `8765` and Vite inside `frontend/`:

```bash
cd frontend
npm run dev
```

### Optional PostgreSQL Service

A local PostgreSQL 16 service template is provided in [`compose.yaml`](compose.yaml) alongside Alembic migrations in [`migrations/`](migrations/). Set `POSTGRES_DB`, `POSTGRES_USER`, and `POSTGRES_PASSWORD` before starting it. Multi-user deployment requires additional security, reverse-proxy TLS, secret management, and SMTP configuration.

---

## External Authoring Workflow

You can author and review lectures without configuring any internal AI API keys:

1. Create a course and lecture, then upload and extract your lecture sources.
2. Mark source roles carefully (e.g., `primary` or `transcript` for current lecture material, `previous` for historical reference material). Exclude any irrelevant pages.
3. Open **Authoring** and export an authoring ZIP packet (`POST /api/lectures/{lid}/authoring/packet`).
4. Review the exported ZIP before sharing it externally—packets contain the source assets and approved text/pages referenced by the task.
5. Run your external authoring tool using the packet's `instructions.txt`, `editorial-v2.txt`, `manifest.json`, `schema.json`, `block-fields.json`, and `references/` guides to produce `result.json`.
6. Optionally run the bundled `validate_result.py` script inside the packet to verify structure before importing.
7. Import `result.json` back into Ctrl Tea Studio (`preview` then `import`). The backend validates schema conformance, source fingerprints, scope boundaries, and field rules, rejecting stale imports if sources changed after packet generation.

---

## Testing & Building

### Backend Automated Tests
```bash
source .venv/bin/activate
python -m pytest tests -q
```
Tests run against isolated temporary SQLite directories and mocked providers; PostgreSQL-specific tests run only when `CTRLTEA_TEST_DATABASE_URL` is configured.

### Standalone Academic Quality Validators
```bash
cd tools/academic_quality
python -m pip install -r requirements.txt
AQ06_APP_ROOT="$PWD/../.." python -m pytest tests -q
```
See [`tools/academic_quality/README.md`](tools/academic_quality/README.md) for CLI usage.

### Frontend Build & Helper Tests
```bash
cd frontend
npm run build
node --test tests/finalBatch.test.mjs
```

### End-to-End Browser Scripts (Optional)
After installing `.[test]` and Playwright Chromium:
```bash
python scripts/e2e_local.py
python scripts/e2e_study.py
```

---

## Optional Dependencies & Providers

- **Manual / Offline core:** Requires no API keys. Uses SQLite, local file extraction, Tesseract (optional), Matplotlib/SVG, Pandoc, and LibreOffice.
- **Google Gemini (`GEMINI_API_KEY`):** Optional provider for authoring, review, style analysis, paragraph revision, cleaning, summaries, OCR fallback, and audio transcription fallback.
- **Cohere (`COHERE_API_KEY`):** Optional Arabic speech transcription (`cohere-transcribe-2.0`).
- **Hugging Face Gradio Spaces (`HF_TOKEN` optional):** Experimental public Space adapters for printed OCR (`PaddleOCR-VL-1.6`) and image-to-SVG conversion (`VFIG-4B`). Space availability and guest quotas may change at any time.
- **PostgreSQL + Alembic (`pip install -e ".[postgres]"`):** Optional backend for multi-user environments.

See [docs/providers-local-ar.md](docs/providers-local-ar.md) for provider configuration details.

---

## Bundled Fonts & Artwork

All 11 font files in `assets/fonts/` are included with their original open-source licenses for offline DOCX/PDF embedding:

- `Cairo` (Regular, Bold) — SIL Open Font License 1.1 (`Cairo-OFL.txt`)
- `Noto Naskh Arabic` (Regular, Bold) — SIL Open Font License 1.1 (`NotoNaskhArabic-OFL.txt`)
- `Noto Sans Arabic` (Regular, Bold) — SIL Open Font License 1.1 (`NotoSansArabic-OFL.txt`)
- `Source Sans 3` (Regular, Bold) — SIL Open Font License 1.1 (`SourceSans3-OFL.txt`)
- `Source Serif 4` (Regular, Bold) — SIL Open Font License 1.1 (`SourceSerif4-OFL.txt`)
- `Latin Modern Math` (Regular) — GUST Font License (`LatinModernMath-GUST-LICENSE.txt`)

Artwork provenance notes are stored in `assets/original/SOURCE.md` and `assets/original/RECOVERY.md`.

---

## Known Limitations

- **No automated scientific proof:** Structural, JSON schema, OMML, and geometry checks do **not** guarantee scientific accuracy or complete source coverage. Human academic review is always required.
- **Handwritten OCR Space:** No confirmed public Gradio Space is configured by default for the `Misraj/Baseer__Nakba` handwritten model; choose Gemini OCR explicitly or transcribe manually.
- **External service availability:** Gemini, Cohere, and public Hugging Face Spaces require active keys, network access, and available quotas; remote outputs should be verified against original sources.
- **LibreOffice vs. Microsoft Word:** PDF validation and previews use LibreOffice; complex equations, wide tables, and RTL/BiDi layout should also be visually checked in Microsoft Word when distributing `.docx` files.
- **Code block fallback font:** If Courier New is not installed on Linux, LibreOffice falls back to an available monospace font such as Liberation Mono.
- **Multi-user mode:** PostgreSQL and account-management modules are included in the codebase, but personal local SQLite mode is the primary ready-to-run configuration.
- **Validator fixture note:** One historical handwritten image test case (`case11.png`) is intentionally excluded from `tools/academic_quality/fixtures/` to keep the repository free of real handwritten academic material; the corresponding parametrized test entry in `tools/academic_quality/tests/test_validators.py` expects that excluded file.

---

## Troubleshooting

- **Frontend missing error on startup:** Run `cd frontend && npm ci && npm run build` so `frontend/dist/index.html` exists before running `scripts/start.py`.
- **Missing `pandoc`, `tesseract`, or `libreoffice` warnings:** Install the missing system packages listed under [Prerequisites](#prerequisites). Features that do not depend on the missing binary remain usable.
- **Tesseract Arabic language error:** Install `tesseract-ocr-ara` (Debian/Ubuntu) or `tesseract-langpack-ara` (Fedora).
- **Empty library after upgrading or moving folders:** Confirm `CTRLTEA_DATA_DIR` points to the directory containing your existing `studio.sqlite3` file. Back up `data/` before making upgrades.
- **SVG rendering errors on Linux:** Ensure the native `cairo` shared library is installed for `cairosvg`.
- **Port already in use:** Pass a different port with `--port 8766` (or stop the existing process on port `8765`).
- **Stale authoring import rejected:** Re-generate the authoring packet if any source page, correction, exclusion, or retrieved reference changed after the previous packet export.

---

## Privacy & Data Storage

- In personal/local mode, **all courses, lectures, uploaded sources, revisions, final archives, style profiles, and exports are stored locally** inside `data/` (or `CTRLTEA_DATA_DIR`) as SQLite data and files.
- No lecture material is sent to external services unless you explicitly invoke a configured AI provider, OCR Space, or audio transcription service.
- Provider connection tests send no lecture content; optional generation smoke tests send only a minimal synthetic prompt.
- Authoring ZIP packets contain the source assets referenced by the selected task—review packet contents carefully before sharing them with third-party tools.
- Never commit `data/`, `output/`, `.env`, `*.sqlite*`, uploaded documents, or real exported lectures to version control.
