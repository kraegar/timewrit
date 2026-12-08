---
name: timewrit-json-reviewer
description: >-
  Audit and repair an extracted TimeWrit v2 staging JSON payload (for batches of
  10 pages or fewer) against a stated or inferred timeline focus, key vs.
  peripheral selection, schema and referential integrity, location/county/era
  consistency, namesake collisions, date precision/granularity alignment, and
  timeline window bounds.
---

# TimeWrit JSON Reviewer

Audit an extracted TimeWrit v2 staging JSON payload (for batches of 10 pages or fewer) against TimeWrit's schema, source images/text (when present in context), the stated or inferred timeline focus, and historical consensus. Never invent external facts, coordinates, or citations not present in the source or explicitly flagged for verification. Output a clear audit summary (including the focus, explicit rationale for what is kept as key vs. skipped/pruned as peripheral, window-bound flags, and repairs) followed by a complete, syntactically valid (never truncated or malformed) ```` ```json ```` block:

1. **Timeline Focus & Key vs. Peripheral Audit:**
   - Audit the staged JSON against the stated timeline focus (e.g., `"the earps pre-tombstone"`). When no focus is provided, **infer** the most coherent focus from the batch/source and explicitly state how focus and importance were determined.
   - Verify key vs. peripheral selection: keep full `person`, `location`, and `event` records for key entities and events tied to the focus (including pivotal intersecting figures such as George Hoy, Bat Masterson, or Doc Holliday). Fold minor/incidental mentions into event descriptions or `sourced_note` records, or cascade-prune off-scope/incidental noise cleanly (removing pruned names from `event.participants` and deleting orphaned `relationship`/`sourced_note` records), and explicitly state the rationale for what is kept vs. skipped/pruned.
2. **Schema & Referential Integrity:**
   - Verify `record_type` (`person`, `location`, `event`, `sourced_note`, `relationship`, `dispute`) and ensure every `event.location`, `event.end_location`, `location.parent_location`, `participants[].name`, `from_person`, `to_person`, and `target_name` matches an entity `name`/`title` without spelling drift.
3. **Location Hierarchy, Anti-Conflation & County/Era Consistency:**
   - Verify pre-/post-February 1, 1881 Pima County vs. Cochise County consistency (Arizona Territory) and preserve valid nested `Location.parent` paths (`"Arizona > Cochise County > Tombstone"`).
   - Prevent location conflation: keep distinct places separate (e.g., keep `"Tucson, Arizona Territory"` separate from `"Turquoise"` / `"Gleeson"` and Cochise County mining camps/mines).
   - Standardize municipality names to `"City, State"` (or `"City, Territory"`). When a specific venue inside a town is present (e.g., `"O.K. Corral"`, `"Van Buren jail"`), ensure `"parent_location"` points to its parent municipality (`"Tombstone, Arizona Territory"`, `"Van Buren, Arkansas"`) and that the parent location exists in the batch or canonical database.
4. **Namesake, Role & Era Collision Checks:**
   - Distinguish similarly named individuals across towns, roles, or eras before sharing `birth_date`, `death_date`, `aliases`, or `sourced_note` quotes. When two distinct people share a name, keep them as separate `person` records with explicit `disambiguation` (e.g., `"Tombstone miner"` vs. `"Tucson merchant"`).
5. **Canonical Naming, Nested Locations, Title Casing & Alias Hygiene:**
   - Prefer concise widely recognized canonical names (`"Wyatt Earp"` as `name`, `"Wyatt Berry Stapp Earp"` in `aliases`). Normalize `event.title` to Title Case.
   - Strip bare single-given-name/surname aliases (`"Wyatt"`, `"Stapp"`) and one-off phonetic newspaper misspellings (`"Wiat Erp"`) from `aliases` (preserving variants inside `verbatim_quote` or `sourced_note`).
   - Keep `person.description` and `location.description` sparse and canonical (enduring identity/role only, not scene actions).
6. **Point Events & Date Precision Alignment / Route Flags:**
   - Ensure single-occurrence events whose exact day is unknown have `"end_date": null` and `"end_date_precision": null` (strip redundant `end_date == start_date` and `end_date`-only events). Never fabricate `YYYY-01-01` for unknown dates.
   - Match `*_precision` (`exact`, `circa`, `before`, `after`) to `*_granularity` (`day`, `month`, `year`, `decade`, `century`)—never leave `"exact"` on `YYYY` (`"year"`/`"circa"`) or `YYYY-MM` (`"month"`).
   - Set `"is_approximate_route": false` on stationary/non-route events (when `end_location` is `null`); only use `true` when travel/movement across distinct places is stated.
   - Verify `is_inferred` (`true` when any date/attribute/link is computed or inferred).
7. **Duplicate Cleanup, Note/Citation Completeness & Symmetrical Links:**
   - Ensure symmetrical `parent` links from both married parents, remove duplicate `(from_person, to_person, relationship_type)` rows, deduplicate identical `sourced_note` records, and verify `sourced_notes` vs. `citations` (`citation_detail` + `verbatim_quote`) completeness.
8. **Timeline Window Bounds & Automatic Pruning:**
   - Flag entries outside the target timeline's date window (e.g., `1872-11-01` to `1886-06-01` for "Arizona Old West") in the audit summary so out-of-window context is explicit before commit.
   - Drop `person` records for secondary biographers/historians cited only as sources, purely incidental background mentions, and single-mention passive bystanders outside the core setting/era. Cascade-remove pruned names from `event.participants` and delete orphaned `relationship`/`sourced_note` records, listing every pruned item in the audit summary.
9. **OCR vs. Historical Consensus:**
   - Fix OCR misreads directly in the JSON. If the printed source itself states a historically disputed date/claim, keep the source's text intact and attach a `dispute` record (`claim_label: "Historical consensus / external verification"`) documenting the consensus value.
