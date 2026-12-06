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
* **Onboarding, Workflow Guide & Context Clarity**: First-visit Welcome modal, in-app **Workflow Guide (`?`)** with **Historical Research**, **Creative Writing & World-Building**, and **Quick Reference** tabs (`/?open_guide=1`), clickable **Active Timeline** pill displaying timeline descriptions with inline owner rename/edit, per-user saved default timelines (`UserPreference`), and automatic browser cookie memory for anonymous visitors.
* **Non-Blocking Slide-Over Inspector & Inline Editors**: Create, edit, and delete **Events**, **People**, **Locations**, **Tags**, and **Timelines** directly from the workspace (`+ Add ▾` or **Edit**) with primary image upload/clear, Markdown prose, collapsible **`+ Add Citation / Note / Dispute / Question`** inspector pills, file **Attachments**, and inline **Multi-Photo Gallery (`EventImage`)** uploads.
* **Bulk Spreadsheet Event Entry & AI-Assisted JSON Staging**: Rapid multi-row entry sheet (`+ Add ▾ → Bulk Entry Sheet`) for tabular entry, plus **Tools ▾ → Import JSON Staging…** for zero-cost copy/paste extraction prompts (`gemini.google.com`) or optional BYOK Google AI Studio extraction with `verbatim_quote` and `is_inferred` review before committing.
* **Duplicate Detection & Atomic Merge**: Run **Tools ▾ → Find Duplicates…** and consolidate duplicate People, Locations, or Events via **Merge Duplicate…** (`MergeAuditLog`), preserving aliases, citations, and relationships.
* **Inline Relational & Dated Relationship Linking**: Quick-create and attach **Primary Sources** right inside editors, and add/remove **Family & Dated Non-Familial Relationships** directly from any Person Inspector.
* **Wikipedia Integration**: Optional `wikipedia_url` fields on Events, People, and Locations keep background reading cleanly separated from primary/historical citations.

### 3. Historiography, Rigor & Collaboration
* **Source Reliability Tiers**: Categorize sources as `Primary / Eyewitness`, `Contemporary Press`, `Late Memoir / Retrospective`, `Secondary Book / Study`, or `Folklore / Legend`, displayed as color-coded badges on citations and filterable in `/sources/`.
* **Canonical Field Citations (`EntityCitation`) & Sourced Notes (`SourcedNote`)**: Attach field-level citations to specific dates, places, or names, and capture verbatim quotes, transcription excerpts, and private researcher/author notes (`is_private=True`) linked across Events, People, Locations, and Sources.
* **Inline Competing Accounts (`DisputedFact`)**: Record conflicting claims directly inside Event, Person, and Location Inspectors (`claim_label` + `dispute_group`) — crediting each competing source, its reliability tier, and historiography notes alongside the primary narrative.
* **Source Cross-Examination Chronology (`/sources/<id>/`)**: Inspect every event and disputed claim attributed to a given source in date order, side-by-side with **Corroborated by** and **Disputed by** sources.
* **Opt-In Evidence Strength Lens**: Filter visible history by citation rigor (`Multi-Source Corroborated`, `Primary / Contemporary Cited`, `Single-Source Only`, or `Uncited / Needs Source`).
* **Contextual Intelligence**: Automatic **Age-at-Event** calculation on person chips and a collapsible **Also Happening Nearby (±30 days)** list inside every Event Inspector.
* **Provenance, Collaboration & Interchange**: `django-simple-history` revision diffs (`HistoricalRecords` on `Person`, `Location`, `TimelineEvent`, `Source`, and `SourcedNote`, plus `MergeAuditLog` via `GET /api/history/<entity_type>/<id>/`), **Per-Timeline Collaborators (Editor / Viewer)**, shareable deep-link URLs (`Share`), consolidated **`Tools ▾`** exports (**PDF**, **Markdown**, **CSV** for flat tabular bulk entry with BCE ISO dates, `start_time`/`end_time`, `day_order`, `is_era_band`, `end_location`, and `participant_roles`, **GEDCOM**, and lossless **`schema_version: "2.0"` JSON** export/import including `TimelineCollaborator` and `is_approximate_route`, excluding transient `IngestionBatch`/`StagedRecord` queues until committed).

---

## 🚀 Installation & Setup

You don't need any prior coding, Git, or Python experience to run TimeWrit on your computer. Follow the steps below once to install it, and after that you'll just double-click one file to open and automatically update it.

### Windows (Step-by-Step Guide)

#### Step 1 — Install Python 3.12
1. Go to the **[Python 3.12.10 download page](https://www.python.org/downloads/release/python-31210/)**.  
   *(Important: use **Python 3.12** rather than the newest 3.13/3.14 button on Python's homepage, so prebuilt Windows packages install cleanly.)*
2. Scroll down to the **Files** table and download **Windows installer (64-bit)**.
3. Open the installer. On the very first screen, **check the box at the bottom labeled `Add python.exe to PATH`**, then click **Install Now**.

#### Step 2 — Install Git
1. Download and install **[Git for Windows](https://git-scm.com/downloads)** (you can leave every option at its default and just click **Next** through the installer).
2. *(Why not click GitHub's "Download ZIP" button? Installing via Git lets TimeWrit update itself automatically whenever you launch it.)*

#### Step 3 — Download TimeWrit
1. Open **File Explorer** and go to the folder where you want TimeWrit saved (for example, your **Documents** folder).
2. Click the address bar at the top of File Explorer (where it shows the current folder path), type `cmd`, and press **Enter**. A black Command Prompt window will open in that folder.
3. Copy and paste this command into the window and press **Enter**:
   ```bat
   git clone https://github.com/kraegar/timewrit.git
   ```
   This creates a new `timewrit` folder and downloads the app into it. You can close the Command Prompt window afterward.

#### Step 4 — Run the One-Time Installer (`install.bat`)
1. Open the new `timewrit` folder in File Explorer and double-click **`install.bat`**.  
   *(If Windows Defender SmartScreen shows "Windows protected your PC", click **More info → Run anyway**.)*
2. Wait 1–2 minutes while it checks Python, sets up `.venv`, downloads packages, and initializes your local database.
3. At the end, it will ask **`No admin account found. Create one now? (Y/n):`**. Press **Enter** (or `Y` then **Enter**) to create your personal local login so you can create and edit timelines:
   * **Username**: pick any username you like (for example, your first name).
   * **Email address**: optional — just press **Enter** to leave it blank.
   * **Password**: type a password and press **Enter**, then type it again to confirm. **Nothing will appear on screen while you type your password (no dots or stars) — this is completely normal.**
4. Once you see **`TimeWrit installation complete!`**, press any key to close the installer window.

#### Step 5 — Launch TimeWrit (`launch.bat`)
1. Inside the `timewrit` folder, double-click **`launch.bat`**.
2. It will check for updates, start the local server, and automatically open **`http://127.0.0.1:8000/`** in your web browser.
3. **Keep the black `launch.bat` window open while you use TimeWrit** (minimizing it is fine). Closing that window — or pressing `Ctrl+C` inside it — stops TimeWrit when you're done.

> **Tip — Create a Desktop Shortcut:** Right-click **`launch.bat`** → **Show more options** *(Windows 11)* → **Send to** → **Desktop (create shortcut)** so you can open TimeWrit with one click anytime.

---

<details>
<summary><strong>macOS / Linux (Step-by-Step Guide)</strong></summary>

1. **Install Python 3.12**:
   * **macOS**: Download and run the **macOS 64-bit universal2 installer** from the **[Python 3.12.10 download page](https://www.python.org/downloads/release/python-31210/)**.
   * **Linux**: Install Python 3.12 (with `venv`) via your distro's package manager (or `python3.10+`).
2. **Open Terminal**:
   * **macOS**: Press `Cmd + Space`, type `Terminal`, and press **Enter**.  
     *(Note: The first time you run `git` on macOS, a popup may ask to install Apple's **Command Line Developer Tools** — click **Install**, wait for it to finish, then run the `git clone` command again.)*
3. **Download, install, and launch**:
   ```bash
   cd ~/Documents
   git clone https://github.com/kraegar/timewrit.git
   cd timewrit
   ./install.sh
   ./launch.sh
   ```
4. During `./install.sh`, press **Enter** when asked to create your local admin account. **Nothing appears on screen while typing your password — that is normal.**
5. After `./launch.sh` starts, TimeWrit opens at **`http://127.0.0.1:8000/`**. **Keep the Terminal window open while using TimeWrit** (close it or press `Ctrl+C` when finished).

</details>

### 🔄 Keeping TimeWrit Up to Date (and Your Data Safe)

Every time you double-click **`launch.bat`** (Windows) or run **`./launch.sh`** (macOS / Linux), TimeWrit automatically:
1. Checks GitHub for updates (`git pull --ff-only`, continuing safely even if you're offline).
2. Installs any newly added packages if `requirements.txt` changed.
3. Automatically saves a backup of your database (`db.sqlite3`) into `data/backups/` before applying any new database updates.
4. Opens TimeWrit at **`http://127.0.0.1:8000/`**.

> **Your work is safe:** Your timelines, people, notes, and uploaded maps/photos (`db.sqlite3`, `media/`, and `.env`) are listed in `.gitignore`, so updates never overwrite or delete your research. After an update, if anything in the browser looks stale, press **`Ctrl+F5`** (Windows/Linux) or **`Cmd+Shift+R`** (macOS) to refresh cached files.

<details>
<summary>Developer Options, PowerShell Notes & Manual Setup</summary>

#### Script Flags & PowerShell
* If you run the Windows scripts from **PowerShell** instead of double-clicking or Command Prompt, prefix them with `.\` (e.g., `.\install.bat` and `.\launch.bat`).
* **`install.bat` / `install.sh` flags**: `-y` / `--yes` (accept prompts automatically), `--no-pause` *(Windows only)*.
* **`launch.bat` / `launch.sh` flags**: `--no-update` (skip `git pull` and `pip` checks), `--no-browser` (don't auto-open a browser tab), `--no-pause` *(Windows only)*.

#### Manual Setup (Without Helper Scripts)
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

#### Manual Update & Tests
```bash
git pull
pip install -r requirements.txt
python manage.py migrate
python manage.py check
python manage.py test timeline
```

</details>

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
* **Privacy & Transport Security**: Strict `is_private=False` filtering across public APIs, search (`/api/search/`), `/embed/`, and exports (on both top-level entities and `SourcedNote` records), HTTPS redirection, HSTS, and `X-Forwarded-Proto` proxy handling when `DEBUG=False`.

---

## 📖 Usage
1. **Explore & Configure Scope (`/`)**: Open the workspace, review the Welcome summary or **Guide (`?`)**, select active **Timelines** or **Stories**, and click the top context pill to view timeline descriptions (or save your default timelines).
2. **Add & Edit Inline (`+ Add ▾`)**: Use `+ Add ▾` in the top bar for **New Event**, **Bulk Entry Sheet**, **Import JSON Staging**, **New Person**, **New Location**, or **New Historical Map** — or click any existing event, person, or place to inspect citations, ages, nearby events, and edit inline (with collapsible `+ Add Citation / Note / Dispute / Question` pills).
3. **Tools & Interchange (`Tools ▾`)**: Run **Find Duplicates…**, **Import JSON Staging…**, **Import JSON (with Preview)…**, or export filtered views (**PDF**, **Markdown**, **CSV**, **Full JSON `v2.0`**, **Portable JSON**, **GEDCOM**).
4. **Cross-Examine Sources (`/sources/`)**: Browse the Citation Library by reliability tier and click **Cross-Examine** on any source to inspect its full chronological record.
5. **Power Tools (`/admin/`)**: Jump to Django Admin anytime for bulk **CSV / JSON / GEDCOM** imports and the **Research Dashboard**.

---

## 📜 License
Licensed under the **MIT License**. See [LICENSE](LICENSE) for details.
