# TimeWrit — *Think 4th Dimensionally*

TimeWrit is a historical research, historiography, and 4-dimensional visualization platform built with **Django 5.2** and **Python 3.12**. It empowers historians, genealogists, and researchers to log events, individuals, places, narratives, and conflicting primary sources in one connected workspace.

---

## 🌟 Key Features

### 1. 7-View 4D Exploration Workspace
* **Interactive Timeline (`Vis.js`)**: Supports Free, Anchored, Left-Aligned, and Compact layouts, swim-lane grouping (by Timeline, Location, Person, or Story), dual-lane **Compare Mode**, **Nestable / Hierarchical Events** (`+ N` / `− N` parent-child expansion without losing zoom), subtle photo indicator badges with floating **Hover Thumbnail Previews**, and single-person lifespan overlays.
* **Geographic Map & Split Playback (`Leaflet`)**: Switch between **Street (OSM)**, **Historical Terrain**, **Satellite**, and **Minimal Atlas** basemaps; visualize geographic movement paths (`Location` → `End Location`); or toggle **`+ Map`** alongside the timeline with **Playback Mode** to animate history across time and space simultaneously (with opt-in dated era map suggestions & auto-sync).
* **Georeferenced Historical Map Overlays**: Layer Sanborn fire insurance sheets, historical plats, and eyewitness sketches (with built-in client-side Cropper.js margin trimming, 90° rotation, straighten & `4096px` export). Calibrate with locked-aspect **Move / Scale / Rotate**, guided **Snap 2 Landmarks**, or **3-Corner Stretch**, blend multiple years with per-layer opacity sliders, and flip layers from the **Quick-Compare** chronological strip.
* **Map Markup Studio & Coordinate Picker**: Draw tactical **Pins / Labels**, directional **Paths / Arrows**, and **Zones** directly on maps — kept completely freeform or linked to any combination of People, Events, Locations, Sources, and specific map overlays — plus **Pick on Map** coordinate capture inside the Location Editor.
* **Guided Story Tours**: Step readers slide-by-slide through narrative arcs (`Stories ▾ → Tour` or *Guided Tour of Visible Events*) with smooth `map.flyTo` camera transitions.
* **Narrative Reading View**: Clean, editorial chronological reading layout grouped by year/period, ideal for long-form exploration and narrative arcs.
* **Knowledge Graph (`Vis-Network`)**: Non-linear interactive network connecting People, Events, Locations, and Sources.
* **People & Places Directories**: Searchable cards with portraits, status badges, period aliases, and a custom **5-generation interactive SVG Family Tree** modal.
* **Time-Slice Snapshot**: Pick any date within your selected timelines (with `-1y`, `-30d`, `+30d`, `+1y` steppers and configurable `±30d` / `±90d` / `±1y` windows) to inspect everyone alive on that date (with exact age and last known location), active locations resolved to their period-accurate `LocationAlias`, and nearby or ongoing events.

### 2. Inline Researcher Studio & Bulk Entry
* **Onboarding & Context Clarity**: First-visit Welcome modal, clickable **Active Timeline** pill displaying timeline descriptions with inline owner rename/edit, per-user saved default timelines (`UserPreference`), and automatic browser cookie memory for anonymous visitors.
* **Non-Blocking Slide-Over Inspector & Inline Editors**: Create and edit **Events**, **People**, and **Locations** directly from the workspace (`+ Add ▾` or **Edit**) with primary image upload/clear, Markdown prose, private `researcher_notes`, and inline **Multi-Photo Gallery (`EventImage`)** uploads.
* **Bulk Spreadsheet Event Entry**: Rapid multi-row entry sheet (`+ Add ▾ → Bulk Entry Sheet`) scoped to a target Timeline and optional Default Source, with keyboard Tab flow, row duplication, searchable People selection, and atomic validation/saving.
* **Inline Relational Linking**: Quick-create and attach **Primary Sources** right inside editors, and add/remove **Family & Relationships** directly from any Person Inspector.
* **Wikipedia Integration**: Optional `wikipedia_url` fields on Events, People, and Locations keep background reading cleanly separated from primary/historical citations.

### 3. Historiography, Rigor & Exports
* **Source Reliability Tiers**: Categorize sources as `Primary / Eyewitness`, `Contemporary Press`, `Late Memoir / Retrospective`, `Secondary Book / Study`, or `Folklore / Legend`, displayed as color-coded badges on citations and filterable in `/sources/`.
* **Inline Competing Accounts (`DisputedFact`)**: Record conflicting claims directly inside Event, Person, and Location Inspectors — crediting each competing source, its reliability tier, and historiography notes alongside the primary narrative.
* **Source Cross-Examination Chronology (`/sources/<id>/`)**: Inspect every event and disputed claim attributed to a given source in date order, side-by-side with **Corroborated by** and **Disputed by** sources.
* **Opt-In Evidence Strength Lens**: Filter visible history by citation rigor (`Multi-Source Corroborated`, `Primary / Contemporary Cited`, `Single-Source Only`, or `Uncited / Needs Source`).
* **Contextual Intelligence**: Automatic **Age-at-Event** calculation on person chips and a collapsible **Also Happening Nearby (±30 days)** list inside every Event Inspector.
* **Provenance, Collaboration & Exports**: `django-simple-history` field revision diffs, synchronous atomic cloning with **Upstream Clone Sync / Diff UI**, public comment moderation with topbar notification badge, shareable deep-link URLs (`Share`), and filtered exports to **PDF**, **Markdown**, **Portable JSON**, and **GEDCOM**.

---

## 🚀 Installation & Setup

TimeWrit runs on **Python 3.12** and **Django 5.2**.

### Local Development
```bash
# 1. Clone the repository
git clone https://github.com/kraegar/timewrit.git
cd timewrit

# 2. Create and activate a virtual environment
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS / Linux:
source .venv/bin/activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Configure environment variables
cp .env.example .env

# 5. Apply migrations (includes Help Center content & Researcher permissions)
python manage.py migrate

# Optional: force-reload Help Center topics/assets from repo
python manage.py load_help_content

# 6. Create an admin user and start the development server
python manage.py createsuperuser
python manage.py runserver
```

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
2. **Add & Edit Inline (`+ Add ▾`)**: Use `+ Add ▾` in the top bar for **New Event**, **Bulk Entry Sheet**, **New Person**, **New Location**, or **New Historical Map** — or click any existing event, person, or place to inspect citations, ages, nearby events, and edit inline (with quick-create pickers for Sources, Locations, People, and Timelines).
3. **Cross-Examine Sources (`/sources/`)**: Browse the Citation Library by reliability tier and click **Cross-Examine** on any source to inspect its full chronological record.
4. **Power Tools (`/admin/`)**: Jump to Django Admin anytime for bulk **CSV / JSON / GEDCOM** imports, the Kanban **Research Dashboard**, and pending **Public Comment** moderation.

---

## 📜 License
Licensed under the **MIT License**. See [LICENSE](LICENSE) for details.
