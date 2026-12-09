from django.core.management.base import BaseCommand
from django.db import transaction

from timeline.models import PersonRelationship


class Command(BaseCommand):
    help = "Idempotently backfills missing reciprocal PersonRelationship rows for existing relationships."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report missing inverse relationships without writing to the database.",
        )

    def handle(self, *args, **options):
        dry_run = bool(options.get("dry_run"))
        scanned = 0
        already_synced = 0
        created = 0
        skipped = 0

        existing_keys = set(
            PersonRelationship.objects.values_list(
                "from_person_id",
                "to_person_id",
                "relationship_type",
                "start_date_jdn",
                "end_date_jdn",
            )
        )

        qs = PersonRelationship.objects.select_related("from_person", "to_person", "source").order_by("id")
        to_create = []
        for rel in qs:
            scanned += 1
            if not rel.from_person_id or not rel.to_person_id or rel.from_person_id == rel.to_person_id:
                skipped += 1
                continue

            inv_type = PersonRelationship.get_inverse_type(rel.relationship_type)
            inv_key = (
                rel.to_person_id,
                rel.from_person_id,
                inv_type,
                rel.start_date_jdn,
                rel.end_date_jdn,
            )
            if inv_key in existing_keys:
                already_synced += 1
                continue

            existing_keys.add(inv_key)
            created += 1
            if not dry_run:
                inv = PersonRelationship(
                    from_person_id=rel.to_person_id,
                    to_person_id=rel.from_person_id,
                    relationship_type=inv_type,
                    start_date=rel.start_date,
                    start_date_jdn=rel.start_date_jdn,
                    start_date_precision=rel.start_date_precision,
                    start_date_granularity=rel.start_date_granularity,
                    end_date=rel.end_date,
                    end_date_jdn=rel.end_date_jdn,
                    end_date_precision=rel.end_date_precision,
                    end_date_granularity=rel.end_date_granularity,
                    source_id=rel.source_id,
                    citation_detail=rel.citation_detail,
                    notes=rel.notes,
                )
                to_create.append(inv)

        if not dry_run and to_create:
            with transaction.atomic():
                for inv in to_create:
                    inv.save(sync_inverse=False)

        action_word = "would create" if dry_run else "created"
        prefix = "[DRY RUN] " if dry_run else ""
        self.stdout.write(
            self.style.SUCCESS(
                f"{prefix}Scanned {scanned} relationship(s): "
                f"{already_synced} already synced, {created} {action_word}, {skipped} skipped."
            )
        )
