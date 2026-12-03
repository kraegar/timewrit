# TimeWrit — *Think 4th Dimensionally*

TimeWrit is a historical research, historiography, worldbuilding, and 4-dimensional visualization platform built with **Django 5.2** and **Python 3.12**. It empowers historians, genealogists, researchers, and worldbuilders to log events, individuals, places, narratives, historical or custom maps, and conflicting primary sources in one connected workspace.

---

## 🌟 Key Features

### 1. 7-View 4D Exploration Workspace
* **Interactive Timeline (`Vis.js`)**: Supports Free, Anchored, Left-Aligned, and Compact layouts, swim-lane grouping (by Timeline, Location, Person, or Story), dual-lane **Compare Mode**, **Nestable / Hierarchical Events** (`+ N` / `− N` parent-child expansion without losing zoom), duration edge bars, subtle photo indicator badges with floating **Hover Thumbnail Previews**, and single-person lifespan overlays.
* **True BCE Astronomical Dates & Custom Era / Calendar Skins**: Supports full proleptic Gregorian astronomical Julian Day Number (`JDN`) chronology for ancient BCE/CE timelines, plus configurable **Calendar Skins** (`timeline.calendar_config`) to render historical BC/AD formats or completely custom fantasy/worldbuilding calendars with custom eras, month names, and day formatting.
* **Geographic Map, Custom Canvases & Split Playback (`Leaflet`)**: Switch between **Street (OSM)**, **Historical Terrain**, **Satellite**, **Minimal Atlas**, and zero-tile **Blank / Parchment / Ocean / Dark Slate** map canvases; visualize geographic movement paths (`Location` → `End Location`); or toggle **`+ Map`** alongside the timeline with **Playback Mode** to animate history across time and space simultaneously (with opt-in dated era map suggestions & auto-sync).
* **Georeferenced Historical Map Overlays**: Layer Sanborn fire insurance sheets, historical plats, city maps, dungeon plans, and eyewitness sketches (with built-in client-side Cropper.js margin trimming, 90° rotation, straighten & `4096px` export). Sorted automatically by **year, then title** with instant search; calibrate with locked-aspect **Move / Scale / Rotate**, guided **Snap 2 Landmarks**, or **3-Corner Stretch**, blend multiple years with per-layer opacity sliders, and flip layers from the **Quick-Compare** chronological strip.
* **Map Markup Studio & Coordinate Picker**: Draw tactical **Pins / Labels**, **Directional Photo / View camera pins**, **Paths / Arrows**, and **Zones** directly on maps — kept completely freeform or linked to any combination of People, Events, Locations, Sources, and specific map overlays — plus **Pick on Map** coordinate capture inside the Location Editor.
* **Inline Story Builder & Guided Story Tours**: Author rich **Stories** inline (with cover slides, chapter interludes, map overlays, and conclusion slides) and step readers slide-by-slide through narrative arcs (`Stories ▾ → Tour` or *Guided Tour of Visible Events*) with smooth `map.flyTo` camera transitions.
* **Narrative Reading View**: Clean, editorial chronological reading layout grouped by year/period, ideal for long-form exploration and narrative arcs.
* **Knowledge Graph (`Vis-Network`)**: Non-linear interactive network connecting People, Events, Locations, and Sources.
* **People & Places Directories**: Searchable cards with portraits, status badges, period aliases, and a custom **5-generation interactive SVG Family Tree** modal.
* **Time-Slice Snapshot**: Pick any date within your selected timelines (with `-1y`, `-30d`, `+30d`, `+1y` steppers and configurable `±30d` / `±90d` / `±1y` windows) to inspect everyone alive on that date (with exact age and last known location), active locations resolved to their period-accurate `LocationAlias`, and nearby or ongoing events.

### 2. Inline Researcher Studio & Bulk Entry
* **Onboarding & Context Clarity**: First-visit Welcome modal, clickable **Active Timeline** pill displaying timeline descriptions with inline owner rename/edit, per-user saved default timelines (`UserPreference`), and automatic browser cookie memory for anonymous visitors.
* **Non-Blocking Slide-Over Inspector & Inline Editors**: Create, edit, and delete **Events**, **People**, **Locations**, **Tags**, and **Timelines** directly from the workspace (`+ Add ▾` or **Edit**) with primary image upload/clear, Markdown prose, private `researcher_notes`, file **Attachments**, **Research Questions**, and inline **Multi-Photo Gallery (`EventImage`)** uploads.
* **Bulk Spreadsheet Event Entry**: Rapid multi-row entry sheet (`+ Add ▾ → Bulk Entry Sheet`) scoped to a target Timeline and optional Default Source, with keyboard Tab flow, row duplication, searchable People selection, and atomic validation/saving.
* **Inline Relational & Dated Relationship Linking**: Quick-create and attach **Primary Sources** right inside editors, and add/remove **Family & Dated Non-Familial Relationships** directly from any Person Inspector.
* **Wikipedia Integration**: Optional `wikipedia_url` fields on Events, People, and Locations keep background reading cleanly separated from primary/historical citations.

### 3. Historiography, Rigor & Collaboration
* **Source Reliability Tiers**: Categorize sources as `Primary / Eyewitness`, `Contemporary Press`, `Late Memoir / Retrospective`, `Secondary Book / Study`, or `Folklore / Legend`, displayed as color-coded badges on citations and filterable in `/sources/`.
* **Sourced Notes & Quotes (`SourcedNote`)**: Capture verbatim quotes, transcription excerpts, and dated primary-source notes linked across Events, People, Locations, and Sources.
* **Inline Competing Accounts (`DisputedFact`)**: Record conflicting claims directly inside Event, Person, and Location Inspectors — crediting each competing source, its reliability tier, and historiography notes alongside the primary narrative.
* **Source Cross-Examination Chronology (`/sources/<id>/`)**: Inspect every event and disputed claim attributed to a given source in date order, side-by-side with **Corroborated by** and **Disputed by** sources.
* **Opt-In Evidence Strength Lens**: Filter visible history by citation rigor (`Multi-Source Corroborated`, `Primary / Contemporary Cited`, `Single-Source Only`, or `Uncited / Needs Source`).
* **Contextual Intelligence**: Automatic **Age-at-Event** calculation on person chips and a collapsible **Also Happening Nearby (±30 days)** list inside every Event Inspector.
* **Provenance, Collaboration & Exports**: `django-simple-history` field revision diffs, **Per-Timeline Collaborators (Editor / Viewer)**, synchronous atomic cloning with **Upstream Clone Sync / Diff UI**, public comment moderation with topbar notification badge, shareable deep-link URLs (`Share`), and filtered exports to **PDF**, **Markdown**, **Portable JSON**, and **GEDCOM**.

---

## 🚀 Installation & Setup

### Prerequisites
* **Git**
* **Python 3.12** *(recommended)* — On Windows, install from [python.org/downloads](https://www.python.org/downloads/) and check **"Add python.exe to PATH"** during installation.

### Quick Start (Recommended)

#### Windows
```bat
git clone https://github.com/kraegar/timewrit.git
cd timewrit
install.bat
launch.bat
```
*(You can also double-click `install.bat` for initial setup and double-click `launch.bat` anytime afterward to open TimeWrit.)*

#### macOS / Linux
```bash
git clone https://github.com/kraegar/timewrit.git
cd timewrit
./install.sh
./launch.sh
```

**What the helper scripts do:**
* **`install.bat` / `install.sh`**: Validates your Python version (preferring Python 3.12), creates `.venv`, installs dependencies from `requirements.txt`, creates `.env` from `.env.example` with a generated `SECRET_KEY`, runs database migrations, and optionally walks you through creating your admin user. *(Pass `-y` / `--yes` to accept prompts automatically, or `--no-pause` on Windows.)*
* **`launch.bat` / `launch.sh`**: Checks for updates, installs new packages if `requirements.txt` changed, automatically backs up `db.sqlite3` before applying pending migrations, opens your browser, and starts TimeWrit at `http://127.0.0.1:8000/`.
  * Optional flags: `--no-update` (skip `git pull` and `pip` checks), `--no-browser` (don't auto-open a browser tab).

### 🔄 Keeping a Local Install Up to Date

Simply run **`launch.bat`** (Windows) or **`./launch.sh`** (macOS / Linux) whenever you start TimeWrit:
1. Pulls the latest changes (`git pull --ff-only`, continuing safely offline or if you have local edits).
2. Re-runs `pip install -r requirements.txt` automatically whenever `requirements.txt` changed.
3. If new database migrations exist, backs up `db.sqlite3` to `data/backups/` first, then runs `python manage.py migrate`.
4. Starts the server and opens `http://127.0.0.1:8000/`.

> **Tip:** Your local database (`db.sqlite3`), uploaded images/maps (`media/`), and configuration (`.env`) are listed in `.gitignore`, so pulling updates never overwrites your research data. After an update, press **`Ctrl+F5`** (Windows/Linux) or **`Cmd+Shift+R`** (macOS) in your browser if cached scripts or styles look stale.

<details>
<summary>Manual Setup & Update Commands (PowerShell / Command Prompt / Bash)</summary>

#### Initial Setup
1. Clone the repository:
   ```bash
   git clone https://github.com/kraegar/timewrit.git
   cd timewrit
   ```
2. Create and activate a Python 3.12 virtual environment:
   * **Windows PowerShell** *(run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once if script activation is blocked)*:
     ```powershell
     py -3.12 -m venv .venv
     .venv\Scripts\Activate.ps1
     ```
   * **Windows Command Prompt**:
     ```bat
     py -3.12 -m venv .venv
     .venv\Scripts\activate.bat
     ```
   * **macOS / Linux**:
     ```bash
     python3.12 -m venv .venv
     source .venv/bin/activate
     ```
3. Install dependencies and configure `.env` *(don't skip `.env`, as `settings.py` defaults to `DEBUG=False` without it)*:
   * **Windows Command Prompt**: `copy .env.example .env`
   * **PowerShell / macOS / Linux**: `cp .env.example .env`
   ```bash
   pip install -r requirements.txt
   python manage.py migrate
   python manage.py createsuperuser
   python manage.py runserver
   ```
   Then open **http://127.0.0.1:8000/** in your browser.

#### Manual Update (`git pull`)
With your virtual environment activated:
```bash
git pull
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

</details>

### Running Checks & Tests
```bash
python manage.py check
python manage.py test timeline
```

---

## 🏗️ Technical Architecture

TimeWrit uses a **"Hybrid-Cloud"** architecture: it runs locally out-of-the-box on SQLite and local disk storage, and scales to GCP Cloud Run via environment flags and GitHub Actions CI/CD.

| Subsystem | Local Environment (Default) | Cloud Environment (Opt-in) | Toggle Variable |
| :--- | :--- | :--- | :--- |
| **Database** | SQLite 3 | PostgreSQL (Cloud SQL) | `DATABASE_URL` |
| **Authentication** | Django Sessions | Google OAuth 2.0 | `USE_GOOGLE_OAUTH` |
| **Zero-Trust Proxy Auth** | Off | Identity-Aware Proxy (IAP JWT) | `USE_IAP` |
| **Media Storage** | Local Filesystem (`media/`) | Google Cloud Storage (GCS) + Pillow resize & orphan cleanup | `USE_GCS` |
| **Secrets** | `.env` File | GCP Secret Manager | `USE_SECRET_MANAGER` |
| **Logging** | Console Logging | GCP Cloud Logging | `USE_CLOUD_LOGGING` |

### CI/CD & Production Hardening
* **GitHub Actions Pipeline (`.github/workflows/deploy.yml`)**: Runs `manage.py check` and the full Django test suite on Python 3.12 before building and deploying to Cloud Run (`workflow_dispatch` also supported for on-demand deploys).
* **Container Startup (`Dockerfile`)**: Non-root `appuser` executes `python manage.py migrate --noinput` automatically on boot before launching Gunicorn.
* **Privacy & Transport Security**: Strict `is_private` and `researcher_notes` filtering across public APIs/exports, HTTPS redirection, HSTS, and `X-Forwarded-Proto` proxy handling when `DEBUG=False`.

---

## 📖 Usage
1. **Explore & Configure Scope (`/`)**: Open the workspace, review the Welcome summary, select active **Timelines** or **Stories**, and click the top context pill to view timeline descriptions (or save your default timelines).
2. **Add & Edit Inline (`+ Add ▾`)**: Use `+ Add ▾` in the top bar for **New Event**, **Bulk Entry Sheet**, **New Person**, **New Location**, or **New Historical Map** — or click any existing event, person, or place to inspect citations, ages, nearby events, and edit inline (with quick-create pickers for Sources, Locations, People, Tags, and Timelines).
3. **Cross-Examine Sources (`/sources/`)**: Browse the Citation Library by reliability tier and click **Cross-Examine** on any source to inspect its full chronological record.
4. **Power Tools (`/admin/`)**: Jump to Django Admin anytime for bulk **CSV / JSON / GEDCOM** imports, the Kanban **Research Dashboard**, and pending **Public Comment** moderation.

---

## 📜 License
Licensed under the **MIT License**. See [LICENSE](LICENSE) for details.
