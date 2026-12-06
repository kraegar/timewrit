# TimeWrit Architecture & Coding Rules

## Data Model Invariants
- **Historical Dates:** Always inherit `HistoricalDateSyncMixin` with `HISTORICAL_DATE_FIELDS` and pair `DateField` with `*_jdn` (`BigIntegerField`), `*_precision`, and `*_granularity`. Never rely on raw `DateField` alone for sorting or BCE dates.
- **Hierarchy & Cycles:** Hierarchical models (`parent` FK) must validate via `_validate_no_parent_cycle(self)` in `clean()`.
- **Birth/Death Timeline Markers:** Do NOT auto-create `TimelineEvent` records in `Person.save()`; birth and death markers are synthesized on the fly in the frontend from `Person.birth_date_jdn` / `death_date_jdn`.
- **Canonical Citations & Notes:** Store field-level citations exclusively in `EntityCitation` and private/analytical notes in `SourcedNote` (`is_private=True` for private researcher notes). Do not re-introduce per-field `*_source` FKs, `description_sources`, or `researcher_notes`.
- **Privacy & Security:** All public, search (`/api/search/`), export, and `/embed/` endpoints must strictly enforce `is_private=False` on both top-level entities and `SourcedNote` records.

## Backend & Performance
- **Query Optimization:** Always use `select_related` / `prefetch_related` (and cache dicts like `relationship_cache`) when traversing FKs, `EventParticipant`, `PersonAlias`, `LocationAlias`, or `GenericForeignKey` models (`EntityCitation`, `SourcedNote`, `DisputedFact`, `ResearchQuestion`).
- **Revision History:** `HistoricalRecords` covers `Person`, `Location`, `TimelineEvent`, `Source`, and `SourcedNote`, alongside `MergeAuditLog` records, exposed via `GET /api/history/<entity_type>/<id>/`.
- **Migrations & Backups:** Whenever `timeline/models.py` changes, update `timeline/serializers.py`, `timeline/interchange.py` (`export_workspace_bundle`), and `timeline/importers/json_importer.py` (`JsonEventImporter.import_bundle`) to keep `schema_version: "2.0"` JSON export/import lossless (including `TimelineCollaborator` and `is_approximate_route`, while excluding transient `IngestionBatch`/`StagedRecord` queues until committed).
- **CSV Scope:** CSV import/export (`export_csv` and Admin CSV import) is for flat tabular bulk event/person entry (BCE ISO dates `-0043-03-15`, `start_time`/`end_time`, `day_order`, `is_era_band`, `end_location`, `participant_roles`); `schema_version: "2.0"` JSON is the authoritative full-archive interchange format.

## Frontend Conventions
- **Zero Build Step:** Keep all frontend code strictly vanilla JS in `static/timeline/js/modern/` (`app.js`, `views.js`, `editor.js`, `inspector.js`, `timeline_view.js`, `map_overlays.js`, `map_markup.js`, `guide.js`) and Tailwind utility classes in `templates/timeline/modern/`. Do not add npm bundlers, React, or external JS frameworks.
- **Workspace Toolbar & Inspector:** Keep research tools consolidated in the subbar **`Tools`** dropdown (`Find Duplicates`, `Import JSON Staging`, `Export / Import`), inline workflows in `_guide_modal.html` (`/?open_guide=1`), and entity provenance creation behind the collapsible `+ Add Citation / Note / Dispute / Question` inspector pills.
- **Style Consistency:** Match existing DOM-creation patterns, modal/drawer structures, and API fetch wrappers in `static/timeline/js/modern/`.

## Git & Verification Workflow
- **Branching:** Always run `git checkout main && git pull origin main` first, then create a clean branch off `main` (`git checkout -b feat/<name>` or `refactor/<name>`). Never branch off a stale local `main` or commit directly to `main`.
- **Testing:** Before committing, run `python manage.py makemigrations --check --dry-run` (to ensure no dangling model changes) and run the full test suite (`python manage.py test` under `DEBUG=False`). Fix all failures before proceeding.
- **Commit & Push:** Stage all modified/new files (including migrations and tests), commit with a clear, descriptive message, and push the branch to `origin` (`git push -u origin <branch-name>`).