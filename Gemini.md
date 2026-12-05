# TimeWrit Architecture & Coding Rules

## Data Model Invariants
- **Historical Dates:** Always inherit `HistoricalDateSyncMixin` with `HISTORICAL_DATE_FIELDS` and pair `DateField` with `*_jdn` (`BigIntegerField`), `*_precision`, and `*_granularity`. Never rely on raw `DateField` alone for sorting or BCE dates.
- **Hierarchy & Cycles:** Hierarchical models (`parent` FK) must validate via `_validate_no_parent_cycle(self)` in `clean()`.
- **Auto-Generated Events:** `Person.save()` maintains `is_auto_generated=True` Birth/Death events; audits, importers, and edits must handle them cleanly without duplicating or flagging false-positive date errors.
- **Privacy & Security:** All public, search (`/api/search/`), export, and `/embed/` endpoints must strictly enforce `is_private=False` and strip `researcher_notes`.

## Backend & Performance
- **Query Optimization:** Always use `select_related` / `prefetch_related` (and cache dicts like `relationship_cache`) when traversing FKs, `EventParticipant`, `LocationAlias`, or `GenericForeignKey` models (`SourcedNote`, `DisputedFact`, `ResearchQuestion`, `PublicComment`).
- **Migrations & Backups:** Whenever `timeline/models.py` changes, update `timeline/serializers.py`, `backup_all_json`, and `JsonEventImporter` to keep v5 backup/restore lossless.

## Frontend Conventions
- **Zero Build Step:** Keep all frontend code strictly vanilla JS in `static/timeline/js/modern/` (`app.js`, `views.js`, `editor.js`) and Tailwind utility classes in `templates/timeline/modern/`. Do not add npm bundlers, React, or external JS frameworks.
- **Style Consistency:** Match existing DOM-creation patterns, modal/drawer structures, and API fetch wrappers in `static/timeline/js/modern/`.

## Git & Verification Workflow
- **Branching:** Always start every feature or phase by checking out a clean branch off `main` (e.g., `git checkout -b feat/phase-1-schema`). Never commit directly to `main`.
- **Testing:** Before committing, run `python manage.py makemigrations --check --dry-run` (to ensure no dangling model changes) and run the full test suite (`python manage.py test`). Fix all failures before proceeding.
- **Commit & Push:** Stage all modified/new files (including migrations and tests), commit with a clear, descriptive message, and push the branch to `origin` (`git push -u origin <branch-name>`).