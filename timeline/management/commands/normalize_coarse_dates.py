import re

from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand
from django.db import transaction

from timeline.dates import astro_to_jdn, jdn_to_astro, jdn_to_date_or_none, normalize_coarse_date_fields
from timeline.models import Location, Person, PersonRelationship, Source, SourcedNote, TimelineEvent

_EXACT_JAN1_RE = re.compile(
    r'\b(?:january\s+1|jan\.?\s+1|new\s+year(?:\'?s)?(?:\s+day)?)\b',
    re.IGNORECASE,
)
_COARSE_SEASON_OR_CIRCA_RE = re.compile(
    r'\b(?:spring|summer|autumn|fall|winter|circa|ca\.?|c\.)\b',
    re.IGNORECASE,
)


class Command(BaseCommand):
    help = (
        "Idempotently normalizes coarse year/month dates and *-01-01 dates whose "
        "context indicates year-only or seasonal precision."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report date normalizations without writing to the database.",
        )

    def _context_indicates_year_only(self, obj, year, notes_by_key):
        texts = []
        for attr in ("title", "name", "description", "notes"):
            val = getattr(obj, attr, None)
            if val:
                texts.append(str(val))
        ct = ContentType.objects.get_for_model(obj.__class__)
        for sn in notes_by_key.get((ct.id, obj.pk), ()):
            if sn.date_context:
                texts.append(str(sn.date_context))
            if sn.text:
                texts.append(str(sn.text))
        combined = " ".join(texts)
        if not combined.strip():
            return False
        if _EXACT_JAN1_RE.search(combined):
            return False
        year_pat = re.compile(rf'\b{abs(int(year))}\b')
        if not year_pat.search(combined):
            return False
        if _COARSE_SEASON_OR_CIRCA_RE.search(combined):
            return True
        if re.search(rf'\bin\s+{abs(int(year))}\b', combined, re.IGNORECASE):
            return True
        return False

    def handle(self, *args, **options):
        dry_run = bool(options.get("dry_run"))
        notes_by_key = {}
        for sn in SourcedNote.objects.only("content_type_id", "object_id", "date_context", "text"):
            notes_by_key.setdefault((sn.content_type_id, sn.object_id), []).append(sn)

        model_specs = [
            (TimelineEvent, ("start_date", "end_date"), False),
            (Location, ("established_date", "ceased_date"), False),
            (Person, ("birth_date", "death_date"), False),
            (PersonRelationship, ("start_date", "end_date"), True),
            (Source, ("original_date",), False),
        ]

        total_touched = 0
        per_model_counts = {}

        with transaction.atomic():
            for model_cls, date_fields, is_rel in model_specs:
                model_name = model_cls.__name__
                touched = 0
                for obj in model_cls.objects.all().order_by("id"):
                    changed_fields = []
                    for field_name in date_fields:
                        jdn = obj.get_historical_jdn(field_name)
                        if jdn is None:
                            continue
                        cur_gran = (getattr(obj, f"{field_name}_granularity", None) or "day").strip().lower()
                        cur_prec = (getattr(obj, f"{field_name}_precision", None) or "exact").strip().lower()
                        y, m, d = jdn_to_astro(int(jdn))

                        target_gran = cur_gran
                        target_prec = cur_prec

                        # Detect YYYY-01-01 masquerading as exact day when context says seasonal/year-only
                        if m == 1 and d == 1 and cur_gran == "day" and cur_prec == "exact":
                            if self._context_indicates_year_only(obj, y, notes_by_key):
                                target_gran = "year"
                                target_prec = "circa"

                        norm_jdn, eff_gran, eff_prec = normalize_coarse_date_fields(
                            int(jdn), target_gran, target_prec
                        )

                        cur_date = getattr(obj, field_name, None)
                        expected_date = jdn_to_date_or_none(norm_jdn)
                        if (
                            norm_jdn != int(jdn)
                            or cur_date != expected_date
                            or eff_gran != cur_gran
                            or eff_prec != cur_prec
                        ):
                            setattr(obj, f"{field_name}_jdn", norm_jdn)
                            setattr(obj, field_name, expected_date)
                            setattr(obj, f"{field_name}_granularity", eff_gran)
                            setattr(obj, f"{field_name}_precision", eff_prec)
                            changed_fields.extend([
                                field_name,
                                f"{field_name}_jdn",
                                f"{field_name}_granularity",
                                f"{field_name}_precision",
                            ])

                    if changed_fields:
                        touched += 1
                        total_touched += 1
                        if not dry_run:
                            update_cols = list(dict.fromkeys(changed_fields))
                            if is_rel:
                                obj.save(update_fields=update_cols, sync_inverse=False)
                            else:
                                obj.save(update_fields=update_cols)

                per_model_counts[model_name] = touched

        verb = "Would normalize" if dry_run else "Normalized"
        prefix = "[DRY RUN] " if dry_run else ""
        breakdown = ", ".join(f"{name}: {cnt}" for name, cnt in per_model_counts.items())
        self.stdout.write(
            self.style.SUCCESS(
                f"{prefix}{verb} {total_touched} record(s) ({breakdown})."
            )
        )
