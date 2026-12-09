from django.core.exceptions import ValidationError
from django.db import models
from django.contrib.auth.models import User
from simple_history.models import HistoricalRecords
from django.utils.safestring import mark_safe
from django.contrib.contenttypes.fields import GenericForeignKey, GenericRelation
from django.contrib.contenttypes.models import ContentType
import datetime
import os
import re
import uuid


MARKDOWN_HELP_TEXT = mark_safe("""
<details style="margin-top: 0.5rem; border: 1px solid #e5e7eb; padding: 0.75rem; border-radius: 0.375rem; background-color: #f9fafb; font-size: 0.875rem;">
    <summary style="cursor: pointer; font-weight: 600; color: #2563eb;">Markdown formatting is supported. Click here for a cheat sheet.</summary>
    <div style="margin-top: 0.75rem; font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; white-space: pre-wrap; color: #374151; line-height: 1.5;"># Heading 1
## Heading 2
**Bold Text**
*Italic Text*
- Bulleted item 1
- Bulleted item 2
1. Numbered item 1
2. Numbered item 2
[Link description](https://example.com)
> Block quote text</div>
</details>
""")

GENDER_CHOICES = [
    ('male', 'Male'),
    ('female', 'Female'),
    ('non-binary', 'Non-binary'),
    ('intersex', 'Intersex'),
    ('other', 'Other'),
    ('unknown', 'Unknown'),
]

# ---------------------------------------------------------------------------
# Date precision and granularity
# ---------------------------------------------------------------------------

DATE_PRECISION_CHOICES = [
    ('exact',  'Exact'),
    ('circa',  'Circa (c.)'),
    ('before', 'Before (bef.)'),
    ('after',  'After (aft.)'),
    ('decade', 'Decade (e.g. 1840s)'),
]

DATE_GRANULARITY_CHOICES = [
    ('day',     'Day  (June 1, 1847)'),
    ('month',   'Month  (June 1847)'),
    ('year',    'Year  (1847)'),
    ('decade',  'Decade  (1840s)'),
    ('century', 'Century  (19th c.)'),
]




def _fmt_date(date, granularity, bce_year=None):
    """
    Formats a ``datetime.date`` (or JDN / ISO string) at the requested granularity.
    """
    from .dates import format_historical_date
    if bce_year is not None and date is not None:
        from .dates import astro_to_jdn
        astro_yr = 1 - abs(int(bce_year))
        m = getattr(date, 'month', 1)
        d = getattr(date, 'day', 1)
        return format_historical_date(astro_to_jdn(astro_yr, m, d), 'exact', granularity)
    return format_historical_date(date, 'exact', granularity)


def format_date_with_precision(date, precision='exact', granularity='day', calendar_config=None):
    """
    Returns a human-readable date string combining precision (certainty),
    granularity (resolution), BCE/CE support, and optional custom calendar skin.
    """
    from .dates import format_historical_date
    return format_historical_date(date, precision or 'exact', granularity or 'day', calendar_config=calendar_config)


class HistoricalDateSyncMixin(models.Model):
    """
    Keeps ``DateField`` columns (for CE 1..9999 Django admin & legacy compatibility)
    in two-way sync with lossless astronomical ``*_jdn`` BigIntegerField sort keys
    that also support BCE and distant-future dates.
    """
    HISTORICAL_DATE_FIELDS = ()

    class Meta:
        abstract = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._snapshot_date_state()

    def _snapshot_date_state(self):
        self._orig_date_state = {}
        for field_name in self.HISTORICAL_DATE_FIELDS:
            jdn_attr = f'{field_name}_jdn'
            self._orig_date_state[field_name] = (
                self.__dict__.get(field_name),
                self.__dict__.get(jdn_attr),
            )

    def _sync_historical_dates(self):
        from .dates import astro_to_jdn, date_to_jdn, jdn_to_astro, jdn_to_date_or_none
        orig_map = getattr(self, '_orig_date_state', {})
        for field_name in self.HISTORICAL_DATE_FIELDS:
            jdn_attr = f'{field_name}_jdn'
            if field_name not in self.__dict__ and jdn_attr not in self.__dict__:
                continue
            cur_d = self.__dict__.get(field_name)
            cur_jdn = self.__dict__.get(jdn_attr)
            orig_d, orig_jdn = orig_map.get(field_name, (None, None))
            if cur_jdn != orig_jdn:
                setattr(self, field_name, jdn_to_date_or_none(cur_jdn))
            elif cur_d != orig_d:
                setattr(self, jdn_attr, date_to_jdn(cur_d))
            elif cur_jdn is not None and cur_d is None:
                ce_d = jdn_to_date_or_none(cur_jdn)
                if ce_d is not None:
                    setattr(self, field_name, ce_d)
            elif cur_d is not None and cur_jdn is None:
                setattr(self, jdn_attr, date_to_jdn(cur_d))

            # Anchor coarse year/month dates and coerce blank/placeholder precision
            synced_jdn = self.__dict__.get(jdn_attr)
            gran_attr = f'{field_name}_granularity'
            prec_attr = f'{field_name}_precision'
            if synced_jdn is not None and gran_attr in self.__dict__ and prec_attr in self.__dict__:
                gran = (self.__dict__.get(gran_attr) or '').strip().lower()
                prec = (self.__dict__.get(prec_attr) or '').strip().lower()
                if gran == 'year':
                    y, _, _ = jdn_to_astro(int(synced_jdn))
                    anchored = astro_to_jdn(y, 1, 1)
                    if anchored != int(synced_jdn):
                        setattr(self, jdn_attr, anchored)
                        setattr(self, field_name, jdn_to_date_or_none(anchored))
                    if prec in ('', 'day', 'year'):
                        setattr(self, prec_attr, 'circa')
                elif gran == 'month':
                    y, m, _ = jdn_to_astro(int(synced_jdn))
                    anchored = astro_to_jdn(y, m, 1)
                    if anchored != int(synced_jdn):
                        setattr(self, jdn_attr, anchored)
                        setattr(self, field_name, jdn_to_date_or_none(anchored))
                    if prec in ('', 'day'):
                        setattr(self, prec_attr, 'month')
        self._snapshot_date_state()

    def set_historical_date(self, field_name, jdn):
        from .dates import jdn_to_date_or_none
        setattr(self, f'{field_name}_jdn', jdn)
        setattr(self, field_name, jdn_to_date_or_none(jdn))
        self._snapshot_date_state()

    def get_historical_jdn(self, field_name):
        from .dates import date_to_jdn
        jdn = getattr(self, f'{field_name}_jdn', None)
        if jdn is not None:
            return jdn
        return date_to_jdn(getattr(self, field_name, None))

    def get_historical_iso(self, field_name):
        from .dates import jdn_to_iso
        jdn = self.get_historical_jdn(field_name)
        return jdn_to_iso(jdn) if jdn is not None else None

    def save(self, *args, **kwargs):
        self._sync_historical_dates()
        super().save(*args, **kwargs)


def _validate_no_parent_cycle(instance):
    """Prevents self-parenting or cyclic parent chains on hierarchical models."""
    if not instance.parent_id:
        return
    if instance.pk and instance.parent_id == instance.pk:
        raise ValidationError({'parent': 'An item cannot be its own parent.'})
    seen = {instance.pk} if instance.pk else set()
    curr = instance.parent
    while curr is not None:
        if curr.pk in seen:
            raise ValidationError({'parent': 'Circular parent hierarchy detected.'})
        seen.add(curr.pk)
        curr = curr.parent


def _format_hierarchy(instance, attr='name', sep=' > '):
    """Cycle-safe hierarchical display string."""
    parts = []
    seen = set()
    curr = instance
    while curr is not None and curr.pk not in seen:
        if curr.pk is not None:
            seen.add(curr.pk)
        parts.append(getattr(curr, attr, ''))
        curr = curr.parent
    return sep.join(reversed(parts))


_HEX6_RE = re.compile(r'^#([0-9a-fA-F]{6})')
_HEX3_RE = re.compile(r'^#([0-9a-fA-F]{3})(?:$|[^0-9a-fA-F])')


def normalize_hex_color(raw_color, default="#3B82F6"):
    """
    Normalizes `#`-prefixed hex colors, stripping legacy Tailwind class suffixes
    (e.g. `#3B82F6bg-red-500` -> `#3B82F6`). Non-`#` values are preserved.
    """
    val = (raw_color or "").strip()
    if not val:
        return default
    if val.startswith("#"):
        m6 = _HEX6_RE.match(val)
        if m6:
            return f"#{m6.group(1)}"
        m3 = _HEX3_RE.match(val)
        if m3:
            return f"#{m3.group(1)}"
        return default
    return val


class Tag(models.Model):
    name = models.CharField(max_length=50, unique=True)
    color = models.CharField(max_length=50, default="#3B82F6", help_text="Hex color code (e.g. #3B82F6)")
    researcher_notes = models.TextField(blank=True, null=True, help_text="Private notes for research follow-up")
    needs_research = models.BooleanField(default=False, help_text="Flag for researcher follow-up")
    created_at = models.DateTimeField(auto_now_add=True, null=True, blank=True)

    def clean(self):
        super().clean()
        self.color = normalize_hex_color(self.color, default="#3B82F6")

    def save(self, *args, **kwargs):
        self.color = normalize_hex_color(self.color, default="#3B82F6")
        super().save(*args, **kwargs)
    
    def __str__(self):
        return self.name

    class Meta:
        ordering = ['name']

SOURCE_TIER_CHOICES = [
    ('primary', 'Primary / Eyewitness'),
    ('contemporary', 'Contemporary Press'),
    ('memoir', 'Late Memoir / Retrospective'),
    ('secondary', 'Secondary Book / Study'),
    ('folklore', 'Folklore / Legend'),
    ('unspecified', 'Unspecified'),
]


class Source(HistoricalDateSyncMixin, models.Model):
    HISTORICAL_DATE_FIELDS = ('original_date',)
    title = models.CharField(max_length=255)
    parent = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='children',
        help_text="Optional parent source for hierarchies like Newspapers / Archives / Anthologies → Articles / Documents (do not create a sub-source per book page; use citation_detail instead).",
    )
    source_tier = models.CharField(
        max_length=20,
        choices=SOURCE_TIER_CHOICES,
        default='unspecified',
        db_index=True,
        help_text="Historiographical reliability/proximity tier of this source",
    )
    url = models.URLField(blank=True, null=True, help_text="Link to the source online")
    author = models.CharField(max_length=255, blank=True, null=True)
    publication_date = models.CharField(max_length=255, blank=True, null=True)
    archive_reference = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        help_text="Archival locator (e.g. Archive / Collection / Box / Folder)",
    )
    original_date = models.DateField(
        blank=True,
        null=True,
        help_text="Date the original document was created/written (distinct from modern reprint publication date)",
    )
    original_date_jdn = models.BigIntegerField(
        blank=True,
        null=True,
        db_index=True,
        help_text="Astronomical JDN sort key for original_date (supports BCE)",
    )
    original_date_precision = models.CharField(
        max_length=10,
        choices=DATE_PRECISION_CHOICES,
        default='exact',
        blank=True,
        null=True,
    )
    original_date_granularity = models.CharField(
        max_length=10,
        choices=DATE_GRANULARITY_CHOICES,
        default='day',
        blank=True,
        null=True,
    )
    needs_research = models.BooleanField(default=False, help_text="Flag for researcher follow-up")
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='sources', null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True, null=True, blank=True)
    tags = models.ManyToManyField(Tag, blank=True, related_name='sources')
    sourced_notes = GenericRelation('SourcedNote')
    history = HistoricalRecords(excluded_fields=['updated_at'])
    is_private = models.BooleanField(default=False, help_text="Check to hide this item from public view")

    def clean(self):
        super().clean()
        _validate_no_parent_cycle(self)

    def __str__(self):
        if self.parent:
            return _format_hierarchy(self, attr='title', sep=' - ')
        if self.author:
            return f"{self.title} by {self.author}"
        return self.title

    class Meta:
        ordering = ['title']

class Location(HistoricalDateSyncMixin, models.Model):
    HISTORICAL_DATE_FIELDS = ('established_date', 'ceased_date')
    name = models.CharField(max_length=255)
    parent = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='children')
    # Storing coordinates as a simple string "lat,long" for now, or JSON if we want more structure.
    coordinates = models.CharField(max_length=255, blank=True, null=True, help_text="e.g. '31.7126,-110.0676'")
    description = models.TextField(blank=True, null=True, help_text=MARKDOWN_HELP_TEXT)
    image = models.ImageField(upload_to='location_images/', blank=True, null=True)
    image_attribution = models.CharField(
        max_length=300,
        blank=True,
        default="",
        help_text="Credit line for the image/file (e.g. 'Photo by Jane Smith, via Wikimedia Commons' or 'Library of Congress')",
    )
    image_source_url = models.URLField(
        max_length=500,
        blank=True,
        default="",
        help_text="Direct URL to the source page (e.g. Wikimedia Commons File:... page or archive record)",
    )
    image_license = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="License or rights statement (e.g. 'Public Domain', 'CC0', 'CC BY 2.0', 'CC BY-SA 4.0', 'Fair Use / Local Archive')",
    )
    link = models.URLField(blank=True, null=True, help_text="Optional external link")
    wikipedia_url = models.URLField(blank=True, null=True, help_text="Optional Wikipedia article URL for background reading")
    established_date = models.DateField(blank=True, null=True, help_text="When this location was founded or built")
    established_date_jdn = models.BigIntegerField(blank=True, null=True, db_index=True, help_text="Astronomical JDN sort key (supports BCE)")
    established_date_precision = models.CharField(max_length=10, choices=DATE_PRECISION_CHOICES, default='exact', blank=True, null=True)
    established_date_granularity = models.CharField(max_length=10, choices=DATE_GRANULARITY_CHOICES, default='day', blank=True, null=True)
    ceased_date = models.DateField(blank=True, null=True, help_text="When this location ceased to exist or was destroyed")
    ceased_date_jdn = models.BigIntegerField(blank=True, null=True, db_index=True, help_text="Astronomical JDN sort key (supports BCE)")
    ceased_date_precision = models.CharField(max_length=10, choices=DATE_PRECISION_CHOICES, default='exact', blank=True, null=True)
    ceased_date_granularity = models.CharField(max_length=10, choices=DATE_GRANULARITY_CHOICES, default='day', blank=True, null=True)
    needs_research = models.BooleanField(default=False, help_text="Flag for researcher follow-up")
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='locations', null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True, null=True, blank=True)
    tags = models.ManyToManyField(Tag, blank=True, related_name='locations')
    timelines = models.ManyToManyField(
        'Timeline',
        blank=True,
        related_name='locations',
        help_text="Optional timelines this location explicitly belongs to (in addition to timelines linked via events)",
    )
    
    disputed_facts = GenericRelation('DisputedFact')
    sourced_notes = GenericRelation('SourcedNote')
    citations = GenericRelation('EntityCitation')
    research_questions = GenericRelation('ResearchQuestion')
    history = HistoricalRecords(excluded_fields=['updated_at'])
    is_private = models.BooleanField(default=False, help_text="Check to hide this item from public view")

    def resolve_alias_at_jdn(self, jdn, aliases=None):
        """
        Returns the historical LocationAlias active at ``jdn`` (or ``None``).
        Accepts an optional ``aliases`` iterable or uses prefetched ``aliases`` cache
        to avoid N+1 queries.
        """
        if jdn is None:
            return None
        from .dates import _coerce_jdn
        target_jdn = _coerce_jdn(jdn)
        if target_jdn is None:
            return None

        if aliases is not None:
            alias_iter = aliases
        elif 'aliases' in getattr(self, '_prefetched_objects_cache', {}):
            alias_iter = self._prefetched_objects_cache['aliases']
        else:
            alias_iter = self.aliases.all()

        for alias in alias_iter:
            vf = alias.get_historical_jdn('valid_from')
            vt = alias.get_historical_jdn('valid_to')
            if vf is None and vt is None:
                continue
            if (vf is None or target_jdn >= vf) and (vt is None or target_jdn <= vt):
                return alias

        return None

    def name_at_jdn(self, jdn, aliases=None):
        """
        Returns the historical LocationAlias.name active at ``jdn`` (or ``self.name``).
        Accepts an optional ``aliases`` iterable or uses prefetched ``aliases`` cache
        to avoid N+1 queries.
        """
        alias = self.resolve_alias_at_jdn(jdn, aliases=aliases)
        return alias.name if alias is not None else self.name

    def clean(self):
        super().clean()
        _validate_no_parent_cycle(self)

    def __str__(self):
        if self.parent:
            return _format_hierarchy(self, attr='name', sep=' > ')
        return self.name

    class Meta:
        ordering = ['name']

class LocationAlias(HistoricalDateSyncMixin, models.Model):
    HISTORICAL_DATE_FIELDS = ('valid_from', 'valid_to')
    location = models.ForeignKey(Location, on_delete=models.CASCADE, related_name='aliases')
    name = models.CharField(max_length=255)
    valid_from = models.DateField(blank=True, null=True, help_text="Start date for this alias (inclusive)")
    valid_from_jdn = models.BigIntegerField(blank=True, null=True, db_index=True)
    valid_to = models.DateField(blank=True, null=True, help_text="End date for this alias (inclusive)")
    valid_to_jdn = models.BigIntegerField(blank=True, null=True, db_index=True)
    
    def __str__(self):
        return f"{self.name} (Alias for {self.location.name})"
    
    class Meta:
        ordering = ['valid_from_jdn', 'name']
        verbose_name_plural = 'Location Aliases'

class Person(HistoricalDateSyncMixin, models.Model):
    HISTORICAL_DATE_FIELDS = ('birth_date', 'death_date')
    name = models.CharField(max_length=255)
    disambiguation = models.CharField(max_length=255, blank=True, null=True, help_text="e.g. 'The Younger' or 'Farmer' to distinguish from others with the same name")
    description = models.TextField(blank=True, null=True, help_text=MARKDOWN_HELP_TEXT)
    image = models.ImageField(upload_to='person_images/', blank=True, null=True)
    image_attribution = models.CharField(
        max_length=300,
        blank=True,
        default="",
        help_text="Credit line for the image/file (e.g. 'Photo by Jane Smith, via Wikimedia Commons' or 'Library of Congress')",
    )
    image_source_url = models.URLField(
        max_length=500,
        blank=True,
        default="",
        help_text="Direct URL to the source page (e.g. Wikimedia Commons File:... page or archive record)",
    )
    image_license = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="License or rights statement (e.g. 'Public Domain', 'CC0', 'CC BY 2.0', 'CC BY-SA 4.0', 'Fair Use / Local Archive')",
    )
    link = models.URLField(blank=True, null=True, help_text="Optional external link")
    wikipedia_url = models.URLField(blank=True, null=True, help_text="Optional Wikipedia article URL for background reading")
    birth_date = models.DateField(blank=True, null=True)
    birth_date_jdn = models.BigIntegerField(blank=True, null=True, db_index=True)
    birth_date_precision = models.CharField(max_length=10, choices=DATE_PRECISION_CHOICES, default='exact', blank=True, null=True)
    birth_date_granularity = models.CharField(max_length=10, choices=DATE_GRANULARITY_CHOICES, default='day', blank=True, null=True)
    birth_location = models.ForeignKey(Location, on_delete=models.SET_NULL, null=True, blank=True, related_name='births')
    death_date = models.DateField(blank=True, null=True)
    death_date_jdn = models.BigIntegerField(blank=True, null=True, db_index=True)
    death_date_precision = models.CharField(max_length=10, choices=DATE_PRECISION_CHOICES, default='exact', blank=True, null=True)
    death_date_granularity = models.CharField(max_length=10, choices=DATE_GRANULARITY_CHOICES, default='day', blank=True, null=True)
    death_location = models.ForeignKey(Location, on_delete=models.SET_NULL, null=True, blank=True, related_name='deaths')
    burial_location = models.CharField(max_length=255, blank=True, null=True, help_text="Free-form text for burial site (e.g. 'Boot Hill Cemetery, Tombstone, AZ')")
    
    gender = models.CharField(max_length=20, choices=GENDER_CHOICES, default='unknown', blank=True, null=True)
    gender_custom = models.CharField(max_length=100, blank=True, null=True, help_text="Specific gender identity if 'Other' is selected")
    
    needs_research = models.BooleanField(default=False, help_text="Flag for researcher follow-up")
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='people', null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True, null=True, blank=True)
    tags = models.ManyToManyField(Tag, blank=True, related_name='people')
    timelines = models.ManyToManyField(
        'Timeline',
        blank=True,
        related_name='people',
        help_text="Optional timelines this person explicitly belongs to (in addition to timelines linked via events)",
    )
    
    disputed_facts = GenericRelation('DisputedFact')
    sourced_notes = GenericRelation('SourcedNote')
    citations = GenericRelation('EntityCitation')
    research_questions = GenericRelation('ResearchQuestion')
    history = HistoricalRecords(excluded_fields=['updated_at'])
    is_private = models.BooleanField(default=False, help_text="Check to hide this item from public view")

    def __str__(self):
        return self.name

    class Meta:
        ordering = ['name']

    def get_relationships(self, relationship_cache=None):
        """
        Returns a list of relationship objects, including explicit, inverse,
        and automatically detected sibling relationships.
        
        Args:
            relationship_cache: Optional list or dict index of relevant
                              PersonRelationship objects to avoid per-call queries.
        """
        relationships = []
        seen = set()
        seen_pairs = set()

        inverses = PersonRelationship.INVERSE_TYPES
        labels = PersonRelationship.LABEL_MAP
        familial_types = PersonRelationship.FAMILIAL_TYPES

        # 1. Process relationships (supports both indexed dict cache and flat list cache)
        if relationship_cache is not None:
            if isinstance(relationship_cache, dict):
                from_rels = relationship_cache['from'].get(self.id, [])
                to_rels = relationship_cache['to'].get(self.id, [])
            else:
                from_rels = [r for r in relationship_cache if r.from_person_id == self.id]
                to_rels = [r for r in relationship_cache if r.to_person_id == self.id]
        else:
            from_rels = self.relationships_from.select_related('to_person', 'source').all()
            to_rels = self.relationships_to.select_related('from_person', 'source').all()

        for rel in from_rels:
            target_role = inverses.get(rel.relationship_type, 'other')
            s_jdn = rel.get_historical_jdn('start_date')
            e_jdn = rel.get_historical_jdn('end_date')
            dedup_key = (rel.to_person_id, target_role, s_jdn, e_jdn)
            if dedup_key not in seen:
                relationships.append({
                    'id': rel.id,
                    'to_person': rel.to_person,
                    'relationship_type': target_role,
                    'relationship_label': labels.get(target_role, target_role.replace('_', ' ').title()),
                    'is_familial': target_role in familial_types,
                    'start_date': rel.start_date,
                    'start_date_jdn': s_jdn,
                    'start_date_iso': rel.get_historical_iso('start_date'),
                    'start_date_precision': getattr(rel, 'start_date_precision', 'exact'),
                    'start_date_granularity': getattr(rel, 'start_date_granularity', 'day'),
                    'end_date': rel.end_date,
                    'end_date_jdn': e_jdn,
                    'end_date_iso': rel.get_historical_iso('end_date'),
                    'end_date_precision': getattr(rel, 'end_date_precision', 'exact'),
                    'end_date_granularity': getattr(rel, 'end_date_granularity', 'day'),
                    'notes': rel.notes,
                    'source': rel.source if getattr(rel, 'source_id', None) else None,
                    'citation_detail': rel.citation_detail,
                    'raw_relationship_type': rel.relationship_type,
                    'is_from_self': True,
                    'is_auto': False
                })
                seen.add(dedup_key)
                seen_pairs.add((rel.to_person_id, target_role))

        for rel in to_rels:
            source_role = rel.relationship_type
            s_jdn = rel.get_historical_jdn('start_date')
            e_jdn = rel.get_historical_jdn('end_date')
            dedup_key = (rel.from_person_id, source_role, s_jdn, e_jdn)
            if dedup_key not in seen:
                relationships.append({
                    'id': rel.id,
                    'to_person': rel.from_person,
                    'relationship_type': source_role,
                    'relationship_label': labels.get(source_role, source_role.replace('_', ' ').title()),
                    'is_familial': source_role in familial_types,
                    'start_date': rel.start_date,
                    'start_date_jdn': s_jdn,
                    'start_date_iso': rel.get_historical_iso('start_date'),
                    'start_date_precision': getattr(rel, 'start_date_precision', 'exact'),
                    'start_date_granularity': getattr(rel, 'start_date_granularity', 'day'),
                    'end_date': rel.end_date,
                    'end_date_jdn': e_jdn,
                    'end_date_iso': rel.get_historical_iso('end_date'),
                    'end_date_precision': getattr(rel, 'end_date_precision', 'exact'),
                    'end_date_granularity': getattr(rel, 'end_date_granularity', 'day'),
                    'notes': rel.notes,
                    'source': rel.source if getattr(rel, 'source_id', None) else None,
                    'citation_detail': rel.citation_detail,
                    'raw_relationship_type': inverses.get(rel.relationship_type, 'other'),
                    'is_from_self': False,
                    'is_auto': True
                })
                seen.add(dedup_key)
                seen_pairs.add((rel.from_person_id, source_role))

        # 2. Automatic Sibling Detection (Shared parents)
        # To keep this optimized, we only do this if we have the cache or a small number of parents
        parent_ids = set()
        for rel in relationships:
            if rel['relationship_type'] == 'parent':
                parent_ids.add(rel['to_person'].id)

        if parent_ids:
            if relationship_cache is not None:
                # Find siblings from cache (supports dict index or flat list)
                potential_siblings = set()
                if isinstance(relationship_cache, dict):
                    for pid in parent_ids:
                        for rel in relationship_cache['from'].get(pid, []):
                            if rel.relationship_type == 'parent':
                                potential_siblings.add(rel.to_person)
                        for rel in relationship_cache['to'].get(pid, []):
                            if rel.relationship_type == 'child':
                                potential_siblings.add(rel.from_person)
                else:
                    for rel in relationship_cache:
                        if rel.relationship_type in ['parent', 'child']:
                            if rel.relationship_type == 'parent' and rel.from_person_id in parent_ids:
                                potential_siblings.add(rel.to_person)
                            elif rel.relationship_type == 'child' and rel.to_person_id in parent_ids:
                                potential_siblings.add(rel.from_person)
                
                for sibling in potential_siblings:
                    if sibling.id != self.id and (sibling.id, 'sibling') not in seen_pairs:
                        relationships.append({
                            'id': None,
                            'to_person': sibling,
                            'relationship_type': 'sibling',
                            'relationship_label': 'Sibling',
                            'is_familial': True,
                            'source': None,
                            'raw_relationship_type': 'sibling',
                            'is_from_self': False,
                            'is_auto': True,
                            'notes': 'Automatically detected via shared parents (cached)'
                        })
                        seen_pairs.add((sibling.id, 'sibling'))
            else:
                # Fallback to query if no cache
                siblings = Person.objects.filter(
                    models.Q(relationships_to__from_person_id__in=parent_ids, relationships_to__relationship_type='parent') |
                    models.Q(relationships_from__to_person_id__in=parent_ids, relationships_from__relationship_type='child')
                ).exclude(id=self.id).distinct()

                for sibling in siblings:
                    if (sibling.id, 'sibling') not in seen_pairs:
                        relationships.append({
                            'id': None,
                            'to_person': sibling,
                            'relationship_type': 'sibling',
                            'relationship_label': 'Sibling',
                            'is_familial': True,
                            'source': None,
                            'raw_relationship_type': 'sibling',
                            'is_from_self': False,
                            'is_auto': True,
                            'notes': 'Automatically detected via shared parents'
                        })
                        seen_pairs.add((sibling.id, 'sibling'))
        return relationships

    def get_family_tree_data(self, relationship_cache=None):
        """
        Builds a 5-generation family tree snapshot centred on this person:

            grandparents → parents → (self + siblings) → children → grandchildren

        Spouses at each tier are included as well. The crawl is strictly
        bounded so response size is predictable regardless of dataset size.

        Args:
            relationship_cache: Optional pre-built index ``{'from': {id: [rel, ...]},
                                'to': {id: [rel, ...]}}`` created by the view layer
                                to avoid per-person database queries. If omitted,
                                the method issues its own queries.
        """
        nodes = {}   # person_id → {id, name, dates}
        links = set()  # (source_id, target_id, 'parent'|'spouse')

        # ------------------------------------------------------------------
        # Cache-aware helpers
        # ------------------------------------------------------------------

        def _rels_from(person):
            """All PersonRelationship rows where this person is the subject."""
            if relationship_cache is not None:
                return relationship_cache['from'].get(person.id, [])
            return list(person.relationships_from.select_related('to_person').all())

        def _rels_to(person):
            """All PersonRelationship rows where this person is the object."""
            if relationship_cache is not None:
                return relationship_cache['to'].get(person.id, [])
            return list(person.relationships_to.select_related('from_person').all())

        def _node(p):
            """Register a person in the nodes dict if not already present."""
            if p and p.id not in nodes:
                dates = ""
                if p.birth_date or p.death_date:
                    birth = p.birth_date.year if p.birth_date else ""
                    death = p.death_date.year if p.death_date else ""
                    dates = f" ({birth}–{death})"
                nodes[p.id] = {'id': p.id, 'name': p.name, 'dates': dates}

        def _link_parent(parent_id, child_id):
            links.add((parent_id, child_id, 'parent'))

        def _link_spouse(a_id, b_id):
            # Deterministic ordering prevents duplicate undirected spouse edges.
            ids = sorted([a_id, b_id])
            links.add((ids[0], ids[1], 'spouse'))

        def _parents_of(person):
            """
            Returns persons who are parents of ``person``.

            DB convention: PersonRelationship(from_person=Parent, type='parent', to_person=Child).
              - from_rels where type='child'  → self IS child OF to_person  → to_person is a parent
              - to_rels   where type='parent' → from_person IS parent OF self → from_person is a parent
            """
            parents = []
            for r in _rels_from(person):
                if r.relationship_type == 'child':
                    parents.append(r.to_person)
            for r in _rels_to(person):
                if r.relationship_type == 'parent':
                    parents.append(r.from_person)
            return parents

        def _children_of(person):
            """
            Returns persons who are children of ``person``.

            DB convention: PersonRelationship(from_person=Parent, type='parent', to_person=Child).
              - from_rels where type='parent' → self IS parent OF to_person → to_person is a child
              - to_rels   where type='child'  → from_person IS child OF self  → from_person is a child
            """
            children = []
            for r in _rels_from(person):
                if r.relationship_type == 'parent':
                    children.append(r.to_person)
            for r in _rels_to(person):
                if r.relationship_type == 'child':
                    children.append(r.from_person)
            return children

        def _spouses_of(person):
            """Returns persons who are spouses of ``person``."""
            spouses = []
            for r in _rels_from(person):
                if r.relationship_type == 'spouse':
                    spouses.append(r.to_person)
            for r in _rels_to(person):
                if r.relationship_type == 'spouse':
                    spouses.append(r.from_person)
            return spouses

        # ------------------------------------------------------------------
        # Build the tree tier by tier
        # ------------------------------------------------------------------

        _node(self)

        # Spouses of self
        for spouse in _spouses_of(self):
            _node(spouse)
            _link_spouse(self.id, spouse.id)

        # Tier +1: Parents (and their spouses / step-parents)
        parents = _parents_of(self)
        for parent in parents:
            _node(parent)
            _link_parent(parent.id, self.id)
            for ps in _spouses_of(parent):
                if ps.id != self.id:
                    _node(ps)
                    _link_spouse(parent.id, ps.id)

            # Siblings: other children of this parent
            for sibling in _children_of(parent):
                if sibling.id != self.id:
                    _node(sibling)
                    _link_parent(parent.id, sibling.id)
                    for ss in _spouses_of(sibling):
                        _node(ss)
                        _link_spouse(sibling.id, ss.id)

            # Tier +2: Grandparents (and their spouses)
            for gp in _parents_of(parent):
                _node(gp)
                _link_parent(gp.id, parent.id)
                for gs in _spouses_of(gp):
                    if gs.id != parent.id:
                        _node(gs)
                        _link_spouse(gp.id, gs.id)

        # Tier −1: Children (and co-parents, spouses)
        children = _children_of(self)
        for child in children:
            _node(child)
            _link_parent(self.id, child.id)
            # Include other parent(s) of this child
            for other_parent in _parents_of(child):
                if other_parent.id != self.id:
                    _node(other_parent)
                    _link_parent(other_parent.id, child.id)
                    _link_spouse(self.id, other_parent.id)
            for cs in _spouses_of(child):
                _node(cs)
                _link_spouse(child.id, cs.id)

            # Tier −2: Grandchildren (and their spouses)
            for gc in _children_of(child):
                _node(gc)
                _link_parent(child.id, gc.id)
                for gs in _spouses_of(gc):
                    _node(gs)
                    _link_spouse(gc.id, gs.id)

        return {
            'nodes': list(nodes.values()),
            'links': [{'source': l[0], 'target': l[1], 'type': l[2]} for l in links],
            'current_person_id': self.id
        }

    def resolve_alias_at_jdn(self, jdn, aliases=None):
        """
        Returns the historical PersonAlias active at ``jdn`` (or ``None``).
        Accepts an optional ``aliases`` iterable or uses prefetched ``aliases`` cache
        to avoid N+1 queries.
        """
        if jdn is None:
            return None
        from .dates import _coerce_jdn
        target_jdn = _coerce_jdn(jdn)
        if target_jdn is None:
            return None

        if aliases is not None:
            alias_iter = aliases
        elif 'aliases' in getattr(self, '_prefetched_objects_cache', {}):
            alias_iter = self._prefetched_objects_cache['aliases']
        else:
            alias_iter = self.aliases.all()

        best_bounded = None
        best_bounded_key = None

        for alias in alias_iter:
            vf = alias.get_historical_jdn('valid_from')
            vt = alias.get_historical_jdn('valid_to')
            if vf is None and vt is None:
                continue
            if (vf is None or target_jdn >= vf) and (vt is None or target_jdn <= vt):
                # Prefer aliases bounded on both ends and with narrower date spans
                bounded_both = 0 if (vf is not None and vt is not None) else 1
                span = (vt - vf) if (vf is not None and vt is not None) else float('inf')
                key = (bounded_both, span)
                if best_bounded is None or key < best_bounded_key:
                    best_bounded = alias
                    best_bounded_key = key

        if best_bounded is not None:
            return best_bounded
        return None

    def name_at_jdn(self, jdn, aliases=None):
        """
        Returns the historical PersonAlias.name active at ``jdn`` (or ``self.name``).
        Accepts an optional ``aliases`` iterable or uses prefetched ``aliases`` cache
        to avoid N+1 queries.
        """
        alias = self.resolve_alias_at_jdn(jdn, aliases=aliases)
        return alias.name if alias is not None else self.name


PERSON_ALIAS_TYPE_CHOICES = [
    ('birth_name', 'Birth / Maiden Name'),
    ('nickname', 'Nickname / Epithet'),
    ('title', 'Title / Honorific'),
    ('variant', 'Spelling Variant'),
    ('other', 'Other'),
]


class PersonAlias(HistoricalDateSyncMixin, models.Model):
    HISTORICAL_DATE_FIELDS = ('valid_from', 'valid_to')
    person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name='aliases')
    name = models.CharField(max_length=255)
    alias_type = models.CharField(max_length=20, choices=PERSON_ALIAS_TYPE_CHOICES, default='other')
    valid_from = models.DateField(blank=True, null=True, help_text="Start date for this alias (inclusive)")
    valid_from_jdn = models.BigIntegerField(blank=True, null=True, db_index=True)
    valid_from_precision = models.CharField(max_length=10, choices=DATE_PRECISION_CHOICES, default='exact', blank=True, null=True)
    valid_from_granularity = models.CharField(max_length=10, choices=DATE_GRANULARITY_CHOICES, default='day', blank=True, null=True)
    valid_to = models.DateField(blank=True, null=True, help_text="End date for this alias (inclusive)")
    valid_to_jdn = models.BigIntegerField(blank=True, null=True, db_index=True)
    valid_to_precision = models.CharField(max_length=10, choices=DATE_PRECISION_CHOICES, default='exact', blank=True, null=True)
    valid_to_granularity = models.CharField(max_length=10, choices=DATE_GRANULARITY_CHOICES, default='day', blank=True, null=True)

    def __str__(self):
        return f"{self.name} ({self.get_alias_type_display()} for {self.person.name})"

    class Meta:
        ordering = ['valid_from_jdn', 'name']
        verbose_name_plural = 'Person Aliases'


class PersonRelationship(HistoricalDateSyncMixin, models.Model):
    HISTORICAL_DATE_FIELDS = ('start_date', 'end_date')
    FAMILIAL_TYPES = {'parent', 'child', 'spouse', 'sibling', 'relative', 'guardian', 'ward'}

    RELATIONSHIP_CHOICES = [
        ('parent', 'Parent'),
        ('child', 'Child'),
        ('spouse', 'Spouse'),
        ('sibling', 'Sibling'),
        ('relative', 'Extended Relative / Kin'),
        ('guardian', 'Guardian'),
        ('ward', 'Ward'),
        ('romantic_partner', 'Romantic Partner / Companion'),
        ('friend', 'Friend / Confidant'),
        ('ally', 'Ally'),
        ('rival', 'Rival / Enemy'),
        ('business_partner', 'Business Partner'),
        ('colleague', 'Colleague / Peer'),
        ('associate', 'Associate'),
        ('employer', 'Employer'),
        ('employee', 'Employee'),
        ('commanding_officer', 'Commanding Officer'),
        ('subordinate', 'Subordinate'),
        ('mentor', 'Mentor / Teacher'),
        ('student', 'Student / Apprentice'),
        ('attorney', 'Attorney / Counsel'),
        ('client', 'Client'),
        ('witness', 'Witness'),
        ('other', 'Other'),
    ]

    LABEL_MAP = dict(RELATIONSHIP_CHOICES)

    INVERSE_TYPES = {
        'parent': 'child',
        'child': 'parent',
        'spouse': 'spouse',
        'sibling': 'sibling',
        'relative': 'relative',
        'guardian': 'ward',
        'ward': 'guardian',
        'romantic_partner': 'romantic_partner',
        'friend': 'friend',
        'ally': 'ally',
        'rival': 'rival',
        'business_partner': 'business_partner',
        'colleague': 'colleague',
        'associate': 'associate',
        'employer': 'employee',
        'employee': 'employer',
        'commanding_officer': 'subordinate',
        'subordinate': 'commanding_officer',
        'mentor': 'student',
        'student': 'mentor',
        'attorney': 'client',
        'client': 'attorney',
        'witness': 'witness',
        'other': 'other',
    }

    from_person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name='relationships_from')
    to_person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name='relationships_to')
    relationship_type = models.CharField(max_length=32, choices=RELATIONSHIP_CHOICES)
    start_date = models.DateField(blank=True, null=True, help_text="e.g. Marriage date or partnership start")
    start_date_jdn = models.BigIntegerField(blank=True, null=True, db_index=True)
    start_date_precision = models.CharField(max_length=10, choices=DATE_PRECISION_CHOICES, default='exact', blank=True, null=True)
    start_date_granularity = models.CharField(max_length=10, choices=DATE_GRANULARITY_CHOICES, default='day', blank=True, null=True)
    end_date = models.DateField(blank=True, null=True, help_text="e.g. Divorce date or partnership end")
    end_date_jdn = models.BigIntegerField(blank=True, null=True, db_index=True)
    end_date_precision = models.CharField(max_length=10, choices=DATE_PRECISION_CHOICES, default='exact', blank=True, null=True)
    end_date_granularity = models.CharField(max_length=10, choices=DATE_GRANULARITY_CHOICES, default='day', blank=True, null=True)
    notes = models.TextField(blank=True, null=True)
    source = models.ForeignKey(
        'Source',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='person_relationships',
        help_text="Optional source documenting this relationship",
    )
    citation_detail = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        help_text="Optional pinpoint citation, e.g. 'p. 214', 'col. 3'",
    )
    created_at = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True, null=True, blank=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._snapshot_rel_state()

    def _snapshot_rel_state(self):
        self._orig_rel_key = (
            self.__dict__.get('from_person_id'),
            self.__dict__.get('to_person_id'),
            self.__dict__.get('relationship_type'),
            self.__dict__.get('start_date_jdn'),
            self.__dict__.get('end_date_jdn'),
        )

    @classmethod
    def get_inverse_type(cls, rel_type):
        return cls.INVERSE_TYPES.get(rel_type, rel_type or 'other')

    def save(self, *args, sync_inverse=True, **kwargs):
        super().save(*args, **kwargs)
        if (
            not sync_inverse
            or getattr(self, '_syncing_inverse', False)
            or not self.from_person_id
            or not self.to_person_id
            or self.from_person_id == self.to_person_id
        ):
            self._snapshot_rel_state()
            return

        self._syncing_inverse = True
        try:
            inv_type = self.get_inverse_type(self.relationship_type)
            orig_from, orig_to, orig_type, orig_s_jdn, orig_e_jdn = getattr(
                self, '_orig_rel_key', (None, None, None, None, None)
            )
            cur_key = (
                self.from_person_id,
                self.to_person_id,
                self.relationship_type,
                self.start_date_jdn,
                self.end_date_jdn,
            )

            inv = None
            if orig_from and orig_to and orig_type and (orig_from, orig_to, orig_type, orig_s_jdn, orig_e_jdn) != cur_key:
                inv = PersonRelationship.objects.filter(
                    from_person_id=orig_to,
                    to_person_id=orig_from,
                    relationship_type=self.get_inverse_type(orig_type),
                    start_date_jdn=orig_s_jdn,
                    end_date_jdn=orig_e_jdn,
                ).first()
            if inv is None:
                inv = PersonRelationship.objects.filter(
                    from_person_id=self.to_person_id,
                    to_person_id=self.from_person_id,
                    relationship_type=inv_type,
                    start_date_jdn=self.start_date_jdn,
                    end_date_jdn=self.end_date_jdn,
                ).first()
            if inv is None and (self.start_date_jdn is not None or self.end_date_jdn is not None) and orig_s_jdn is None and orig_e_jdn is None:
                inv = PersonRelationship.objects.filter(
                    from_person_id=self.to_person_id,
                    to_person_id=self.from_person_id,
                    relationship_type=inv_type,
                    start_date_jdn__isnull=True,
                    end_date_jdn__isnull=True,
                ).first()

            target_vals = {
                'from_person_id': self.to_person_id,
                'to_person_id': self.from_person_id,
                'relationship_type': inv_type,
                'start_date': self.start_date,
                'start_date_jdn': self.start_date_jdn,
                'start_date_precision': self.start_date_precision,
                'start_date_granularity': self.start_date_granularity,
                'end_date': self.end_date,
                'end_date_jdn': self.end_date_jdn,
                'end_date_precision': self.end_date_precision,
                'end_date_granularity': self.end_date_granularity,
                'source_id': self.source_id,
                'citation_detail': self.citation_detail,
                'notes': self.notes,
            }

            if inv is None:
                inv = PersonRelationship(**target_vals)
                inv.save(sync_inverse=False)
            else:
                changed = any(getattr(inv, k) != v for k, v in target_vals.items())
                if changed:
                    for k, v in target_vals.items():
                        setattr(inv, k, v)
                    inv.save(sync_inverse=False)
        finally:
            self._syncing_inverse = False
            self._snapshot_rel_state()

    def delete(self, *args, sync_inverse=True, **kwargs):
        from_id = self.from_person_id
        to_id = self.to_person_id
        rel_type = self.relationship_type
        s_jdn = self.start_date_jdn
        e_jdn = self.end_date_jdn
        res = super().delete(*args, **kwargs)
        if sync_inverse and from_id and to_id and from_id != to_id:
            inv = PersonRelationship.objects.filter(
                from_person_id=to_id,
                to_person_id=from_id,
                relationship_type=self.get_inverse_type(rel_type),
                start_date_jdn=s_jdn,
                end_date_jdn=e_jdn,
            ).first()
            if inv is not None:
                inv.delete(sync_inverse=False)
        return res

    def __str__(self):
        return f"{self.from_person} is {self.get_relationship_type_display()} of {self.to_person}"

MAP_BASEMAP_CHOICES = [
    ('default', 'Earth — Classic Street (Default)'),
    ('terrain', 'Earth — Historical Terrain'),
    ('satellite', 'Earth — Satellite'),
    ('minimal', 'Earth — Minimal Atlas'),
    ('parchment', 'Canvas — Parchment (No Earth Tiles)'),
    ('ocean', 'Canvas — Ocean Blue (No Earth Tiles)'),
    ('dark_canvas', 'Canvas — Dark Slate (No Earth Tiles)'),
    ('blank', 'Canvas — Clean Blank (No Earth Tiles)'),
]


def normalize_default_window_bounds(start_raw, end_raw, calendar_config=None):
    """Validates and normalizes a Timeline's optional default opening viewport range."""
    from .dates import (
        astro_to_jdn,
        days_in_astro_month,
        jdn_to_astro,
        jdn_to_iso,
        parse_historical_date,
    )

    s_txt = (str(start_raw) if start_raw is not None else '').strip()
    e_txt = (str(end_raw) if end_raw is not None else '').strip()

    if not s_txt and not e_txt:
        return '', ''
    if bool(s_txt) != bool(e_txt):
        raise ValidationError(
            "Please provide both a default view start date and end date, or leave both blank for auto-fit."
        )

    start_jdn, _ = parse_historical_date(s_txt, calendar_config=calendar_config)
    if start_jdn is None:
        raise ValidationError("Invalid default view start date. Try YYYY-MM-DD, a year, or '44 BCE'.")

    end_jdn, end_gran = parse_historical_date(e_txt, calendar_config=calendar_config)
    if end_jdn is None:
        raise ValidationError("Invalid default view end date. Try YYYY-MM-DD, a year, or '44 BCE'.")

    ey, em, _ = jdn_to_astro(end_jdn)
    if end_gran == 'year':
        end_jdn = astro_to_jdn(ey, 12, 31)
    elif end_gran == 'month':
        end_jdn = astro_to_jdn(ey, em, days_in_astro_month(ey, em))

    if end_jdn < start_jdn:
        raise ValidationError("Default view end date must be on or after the start date.")

    return jdn_to_iso(start_jdn) or '', jdn_to_iso(end_jdn) or ''


class Timeline(models.Model):
    name = models.CharField(max_length=255)
    parent = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='children')
    description = models.TextField(blank=True, null=True, help_text=MARKDOWN_HELP_TEXT)
    map_basemap = models.CharField(
        max_length=20,
        choices=MAP_BASEMAP_CHOICES,
        default='default',
        help_text="Default map basemap or non-Earth canvas (Parchment, Ocean, Dark Slate, Blank)",
    )
    calendar_config = models.JSONField(
        default=dict,
        blank=True,
        help_text="Optional custom calendar/era display skin (eras, custom months, year offset)",
    )
    default_window_start = models.CharField(
        max_length=32,
        blank=True,
        default='',
        help_text="Optional default opening timeline start date (e.g. 1880-01-01 or 44 BCE). Leave blank to auto-fit all events.",
    )
    default_window_end = models.CharField(
        max_length=32,
        blank=True,
        default='',
        help_text="Optional default opening timeline end date (e.g. 1881-12-31). Leave blank to auto-fit all events.",
    )
    is_default = models.BooleanField(default=False, help_text="If true, this timeline will automatically load for new visitors.")
    needs_research = models.BooleanField(default=False, help_text="Flag for researcher follow-up")
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='timelines', null=True, blank=True)
    cloned_from = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='clones')
    created_at = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True, null=True, blank=True)
    sourced_notes = GenericRelation('SourcedNote')
    is_private = models.BooleanField(default=False, help_text="Check to hide this item from public view")

    def clean(self):
        super().clean()
        _validate_no_parent_cycle(self)
        norm_start, norm_end = normalize_default_window_bounds(
            self.default_window_start,
            self.default_window_end,
            calendar_config=self.calendar_config or None,
        )
        self.default_window_start = norm_start
        self.default_window_end = norm_end

    def __str__(self):
        if self.parent:
            return _format_hierarchy(self, attr='name', sep=' > ')
        return self.name

    class Meta:
        ordering = ['name']


COLLABORATOR_ROLE_CHOICES = [
    ('editor', 'Editor (Can View & Edit)'),
    ('viewer', 'Viewer (Read-Only)'),
]


class TimelineCollaborator(models.Model):
    """
    Grants a specific user per-timeline collaboration rights (`editor` or `viewer`).
    Permissions cascade downward to child sub-timelines (`Timeline.parent`) and to
    events, overlays, map markup, stories, and team-owned linked entities belonging
    to the timeline.
    """
    timeline = models.ForeignKey(Timeline, on_delete=models.CASCADE, related_name='collaborators')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='timeline_collaborations')
    role = models.CharField(max_length=16, choices=COLLABORATOR_ROLE_CHOICES, default='editor')
    added_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='added_timeline_collaborators',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['user__username']
        constraints = [
            models.UniqueConstraint(fields=['timeline', 'user'], name='unique_timeline_collaborator'),
        ]

    def __str__(self):
        return f"{self.user.username} ({self.get_role_display()}) on {self.timeline.name}"


class TimelineEvent(HistoricalDateSyncMixin, models.Model):
    HISTORICAL_DATE_FIELDS = ('start_date', 'end_date')
    title = models.CharField(max_length=255)
    parent = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='sub_events',
        help_text="Optional parent event (e.g. a battle or expedition containing this event)",
    )
    description = models.TextField(blank=True, default='', help_text=MARKDOWN_HELP_TEXT)
    start_date = models.DateField(blank=True, null=True, help_text="Requires at least a start date (leave blank for BCE when start_date_jdn is set)", db_index=True)
    start_date_jdn = models.BigIntegerField(blank=True, null=True, db_index=True, help_text="Astronomical JDN sort key (supports BCE)")
    start_date_precision = models.CharField(max_length=10, choices=DATE_PRECISION_CHOICES, default='exact', blank=True, null=True)
    start_date_granularity = models.CharField(max_length=10, choices=DATE_GRANULARITY_CHOICES, default='day', blank=True, null=True)
    start_time = models.TimeField(blank=True, null=True, help_text="Optional time of day for sub-day reconstructions (HH:MM)")
    end_date = models.DateField(blank=True, null=True, help_text="Leave empty for a point event")
    end_date_jdn = models.BigIntegerField(blank=True, null=True, db_index=True)
    end_date_precision = models.CharField(max_length=10, choices=DATE_PRECISION_CHOICES, default='exact', blank=True, null=True)
    end_date_granularity = models.CharField(max_length=10, choices=DATE_GRANULARITY_CHOICES, default='day', blank=True, null=True)
    end_time = models.TimeField(blank=True, null=True, help_text="Optional end time of day (HH:MM)")
    day_order = models.IntegerField(blank=True, null=True, help_text="Optional sequence order when multiple events occur on the same date without exact times")
    is_era_band = models.BooleanField(default=False, help_text="Render duration event as a shaded background era band on the timeline")
    location = models.ForeignKey(Location, on_delete=models.SET_NULL, blank=True, null=True, related_name='events')
    end_location = models.ForeignKey(Location, on_delete=models.SET_NULL, blank=True, null=True, related_name='events_ending_here', help_text="Optional destination for travel/journeys")
    is_approximate_route = models.BooleanField(
        default=True,
        help_text="Render journey arc on the map as dashed/approximate (uncheck for known exact route with directional arrowhead)",
    )
    people = models.ManyToManyField(Person, through='EventParticipant', blank=True, related_name='events')
    timelines = models.ManyToManyField(Timeline, blank=True, related_name='events')
    image = models.ImageField(upload_to='event_images/', blank=True, null=True)
    link = models.URLField(blank=True, null=True, help_text="Primary external link")
    wikipedia_url = models.URLField(blank=True, null=True, help_text="Optional Wikipedia article URL for background reading")
    needs_research = models.BooleanField(default=False, help_text="Flag for researcher follow-up")
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='events', null=True, blank=True)
    cloned_from = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='clones')
    created_at = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True, null=True, blank=True)
    tags = models.ManyToManyField(Tag, blank=True, related_name='tagged_events')
    
    disputed_facts = GenericRelation('DisputedFact')
    sourced_notes = GenericRelation('SourcedNote')
    citations = GenericRelation('EntityCitation')
    research_questions = GenericRelation('ResearchQuestion')
    history = HistoricalRecords(excluded_fields=['updated_at'])
    is_private = models.BooleanField(default=False, help_text="Check to hide this item from public view")

    def clean(self):
        super().clean()
        _validate_no_parent_cycle(self)

    def __str__(self):
        return self.title

    class Meta:
        ordering = [
            '-start_date_jdn',
            models.F('start_time').asc(nulls_last=True),
            models.F('day_order').asc(nulls_last=True),
            'title',
        ]


class EventParticipant(models.Model):
    """
    Through-model linking a Person to a TimelineEvent with an optional role
    and optional source citation.
    """
    event = models.ForeignKey('TimelineEvent', on_delete=models.CASCADE, related_name='participants')
    person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name='event_participations')
    role = models.CharField(
        max_length=100,
        blank=True,
        default='',
        help_text="Optional role in this event (e.g. Eyewitness, Sheriff, Defendant)",
    )
    source = models.ForeignKey('Source', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    def __str__(self):
        if self.role:
            return f"{self.person.name} ({self.role}) — {self.event.title}"
        return f"{self.person.name} — {self.event.title}"

    class Meta:
        ordering = ['id']
        constraints = [
            models.UniqueConstraint(fields=['event', 'person'], name='unique_event_participant')
        ]


class Story(models.Model):
    title = models.CharField(max_length=255)
    subtitle = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        help_text="Optional subtitle for Story Tours and published essays",
    )
    timeline = models.ForeignKey(
        Timeline,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='stories',
        help_text="Optional primary timeline this story belongs to (enables timeline collaborator editing even for narrative-only stories)",
    )
    description = models.TextField(blank=True, null=True, help_text=MARKDOWN_HELP_TEXT)
    cover_image = models.ImageField(
        upload_to='story_images/',
        blank=True,
        null=True,
        help_text="Optional cover photograph for the Guided Story Tour opening slide",
    )
    conclusion = models.TextField(
        blank=True,
        null=True,
        help_text=MARKDOWN_HELP_TEXT,
    )
    color = models.CharField(max_length=50, default="#8B5CF6", help_text="Hex color code (e.g. #8B5CF6)")
    needs_research = models.BooleanField(default=False, help_text="Flag for researcher follow-up")
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='stories', null=True, blank=True)
    cloned_from = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='clones')
    created_at = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True, null=True, blank=True)
    tags = models.ManyToManyField(Tag, blank=True, related_name='stories')
    is_private = models.BooleanField(default=False, help_text="Check to hide this item from public view")
    
    sourced_notes = GenericRelation('SourcedNote')
    research_questions = GenericRelation('ResearchQuestion')

    def clean(self):
        super().clean()
        self.color = normalize_hex_color(self.color, default="#8B5CF6")

    def save(self, *args, **kwargs):
        self.color = normalize_hex_color(self.color, default="#8B5CF6")
        super().save(*args, **kwargs)
    
    def __str__(self):
        return self.title

    class Meta:
        ordering = ['title']
        verbose_name_plural = "Stories"

class StoryEvent(models.Model):
    """
    Ordered stop within a Story. May link to a TimelineEvent (optionally framed
    with chapter headings, narrative commentary, archival imagery, or a pinned
    MapOverlay) or stand alone as a narrative / chapter interlude (``event=None``).
    """
    story = models.ForeignKey(Story, on_delete=models.CASCADE)
    event = models.ForeignKey(
        TimelineEvent,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        help_text="Optional linked event; leave blank for a narrative or chapter interlude slide",
    )
    sequence = models.IntegerField(default=0, help_text="Manual override for ordering story stops cleanly")
    heading = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        help_text="Optional chapter heading or title for a narrative interlude slide",
    )
    narrative = models.TextField(blank=True, null=True, help_text=MARKDOWN_HELP_TEXT)
    replace_event_description = models.BooleanField(
        default=False,
        help_text="Show only this custom narrative on the tour slide (keeping the linked event description collapsible)",
    )
    image = models.ImageField(
        upload_to='story_images/',
        blank=True,
        null=True,
        help_text="Optional archival image specific to this stop or chapter slide",
    )
    image_caption = models.CharField(max_length=255, blank=True, null=True)
    map_overlay = models.ForeignKey(
        'MapOverlay',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='story_steps',
        help_text="Optional historical map overlay to spotlight on this tour stop",
    )
    map_zoom = models.PositiveSmallIntegerField(
        blank=True,
        null=True,
        help_text="Optional map zoom override (1–21, e.g. 17 for street-level Sanborn maps)",
    )

    def clean(self):
        super().clean()
        if not self.event_id and not (self.heading or '').strip() and not (self.narrative or '').strip():
            raise ValidationError("A story stop must either link to an event or provide a heading/narrative.")
        if self.map_zoom is not None and not (1 <= int(self.map_zoom) <= 21):
            raise ValidationError({'map_zoom': 'Map zoom must be between 1 and 21.'})

    def __str__(self):
        if self.heading and self.event_id:
            return f"{self.story} #{self.sequence}: {self.heading} ({self.event})"
        if self.event_id:
            return f"{self.story} #{self.sequence}: {self.event}"
        return f"{self.story} #{self.sequence}: {self.heading or 'Narrative Interlude'}"

    class Meta:
        ordering = ['sequence', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['story', 'event'],
                condition=models.Q(event__isnull=False),
                name='unique_story_event_when_linked',
            )
        ]


class EventImage(models.Model):
    """
    An additional image attached to a TimelineEvent.
    The primary event image lives on ``TimelineEvent.image``; this model holds
    the gallery of supplementary images accessible via ``related_name='additional_images'``.
    """
    event = models.ForeignKey(TimelineEvent, on_delete=models.CASCADE, related_name='additional_images')
    image = models.ImageField(upload_to='event_images/')
    image_attribution = models.CharField(
        max_length=300,
        blank=True,
        default="",
        help_text="Credit line for the image/file (e.g. 'Photo by Jane Smith, via Wikimedia Commons' or 'Library of Congress')",
    )
    image_source_url = models.URLField(
        max_length=500,
        blank=True,
        default="",
        help_text="Direct URL to the source page (e.g. Wikimedia Commons File:... page or archive record)",
    )
    image_license = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="License or rights statement (e.g. 'Public Domain', 'CC0', 'CC BY 2.0', 'CC BY-SA 4.0', 'Fair Use / Local Archive')",
    )
    caption = models.CharField(max_length=255, blank=True, null=True)

    def __str__(self):
        return f"Image for {self.event.title}"

class Attachment(models.Model):
    """
    A file attachment that can be linked to multiple entity types simultaneously.

    The M2M relationships to ``TimelineEvent``, ``Person``, ``Location``, and
    ``Source`` use ``blank=True`` so an attachment can belong to any combination
    of entity types (e.g. an audio recording that is both a primary source and
    associated with an event). Ownership (``owner``) controls edit permissions.
    """
    FILE_TYPES = [
        ('document', 'Document'),
        ('audio', 'Audio'),
        ('video', 'Video'),
        ('other', 'Other'),
    ]

    title = models.CharField(max_length=255)
    file = models.FileField(upload_to='attachments/')
    file_type = models.CharField(max_length=20, choices=FILE_TYPES)
    description = models.TextField(blank=True, null=True, help_text=MARKDOWN_HELP_TEXT)
    image_attribution = models.CharField(
        max_length=300,
        blank=True,
        default="",
        help_text="Credit line for the image/file (e.g. 'Photo by Jane Smith, via Wikimedia Commons' or 'Library of Congress')",
    )
    image_source_url = models.URLField(
        max_length=500,
        blank=True,
        default="",
        help_text="Direct URL to the source page (e.g. Wikimedia Commons File:... page or archive record)",
    )
    image_license = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="License or rights statement (e.g. 'Public Domain', 'CC0', 'CC BY 2.0', 'CC BY-SA 4.0', 'Fair Use / Local Archive')",
    )

    events = models.ManyToManyField(TimelineEvent, blank=True, related_name='attachments')
    people = models.ManyToManyField(Person, blank=True, related_name='attachments')
    locations = models.ManyToManyField(Location, blank=True, related_name='attachments')
    sources = models.ManyToManyField('Source', blank=True, related_name='attachments')

    created_at = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True, null=True, blank=True)
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='attachments', null=True, blank=True)

    def __str__(self):
        return f"{self.get_file_type_display()}: {self.title}"


class DisputedFact(models.Model):
    """
    Records a secondary or disputed claim (e.g., an alternative date, location, or spelling)
    linked to any entity (Person, Location, TimelineEvent).
    """
    DISPUTED_FIELD_CHOICES = [
        ('start_date', 'Start Date'),
        ('end_date', 'End Date'),
        ('established_date', 'Established Date'),
        ('ceased_date', 'Ceased Date'),
        ('birth_date', 'Birth Date'),
        ('death_date', 'Death Date'),
        ('description', 'Description'),
        ('location', 'Location'),
        ('end_location', 'End Location'),
        ('name', 'Name'),
        ('title', 'Title'),
        ('claim', 'Specific Claim / Detail'),
    ]

    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.PositiveIntegerField()
    content_object = GenericForeignKey('content_type', 'object_id')
    
    field_name = models.CharField(max_length=50, choices=DISPUTED_FIELD_CHOICES, help_text="Select the field that is disputed")
    claim_label = models.CharField(
        max_length=120,
        blank=True,
        null=True,
        help_text="Sub-topic or contested question, e.g. 'Who fired first?'",
    )
    disputed_note = models.ForeignKey(
        'SourcedNote',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='disputes',
        help_text="Optional specific sourced fact/quote being contested",
    )
    alternative_value = models.TextField(help_text="The contested value or interpretation")
    source = models.ForeignKey('Source', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    citation_detail = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        help_text="Optional pinpoint reference within the source (e.g. 'p. 214', 'col. 3')",
    )
    notes = models.TextField(blank=True, null=True, help_text="Explanation of the dispute")
    
    is_resolved = models.BooleanField(default=False, help_text="Check if this dispute has been settled")
    
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='disputed_facts', null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    
    history = HistoricalRecords()

    def __str__(self):
        return f"Disputed {self.field_name}: {self.alternative_value}"

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=["content_type", "object_id"]),
        ]


class ResearchQuestion(models.Model):
    """
    Open tasks or questions a Researcher creates for their own follow-up.
    """
    STATUS_CHOICES = [
        ('open', 'Open'),
        ('answered', 'Answered/Resolved'),
        ('deferred', 'Deferred'),
    ]

    PRIORITY_CHOICES = [
        ('low', 'Low'),
        ('medium', 'Medium'),
        ('high', 'High'),
    ]

    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.PositiveIntegerField()
    content_object = GenericForeignKey('content_type', 'object_id')

    question = models.TextField()
    answer = models.TextField(blank=True, null=True)
    
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='open', db_index=True)
    priority = models.CharField(max_length=10, choices=PRIORITY_CHOICES, default='medium', db_index=True)
    
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='research_questions', null=True, blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.get_status_display()} Question"

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=["content_type", "object_id"]),
        ]


SOURCED_NOTE_TYPE_CHOICES = [
    ('fact', 'Statement / Fact'),
    ('quote', 'Direct Quote'),
    ('note', 'Analysis / Note'),
]


class SourcedNote(models.Model):
    """
    Individual, source-attributed statement, verbatim quote, or historiographical
    note attached to a Person, Location, or TimelineEvent.
    """
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.PositiveIntegerField()
    content_object = GenericForeignKey('content_type', 'object_id')

    note_type = models.CharField(max_length=16, choices=SOURCED_NOTE_TYPE_CHOICES, default='fact')
    label = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        help_text="Optional topic/category (e.g. Occupation, Appearance, Ownership, Architecture)",
    )
    date_context = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        help_text="Optional period or date context (e.g. '1880', 'Spring 1882')",
    )
    text = models.TextField(help_text="Statement, observation, or verbatim quote (Markdown supported)")
    source = models.ForeignKey(
        'Source',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='cited_in_notes',
    )
    citation_detail = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        help_text="Optional pinpoint reference (e.g. 'p. 42', 'col. 3', '1880 Census, sheet 14')",
    )
    dispute_group = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        help_text="Shared topic slug/label grouping directly conflicting primary quotes side-by-side",
    )
    sequence = models.IntegerField(default=0, help_text="Display order within this entity")
    is_private = models.BooleanField(
        default=False,
        help_text="Hide this note from public/unauthenticated views and exports",
    )
    staged_passage = models.ForeignKey(
        'StagedPassage',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='sourced_notes',
        help_text="Optional originating StagedPassage for full-passage back-link",
    )
    passage_meta = models.JSONField(
        default=dict,
        blank=True,
        help_text="Optional passage provenance metadata (passage_id, citation_detail, page_range, full_quote, batch_id)",
    )

    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='sourced_notes', null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True, null=True, blank=True)

    history = HistoricalRecords(excluded_fields=['updated_at'])

    def __str__(self):
        snippet = (self.text or '').strip()
        if len(snippet) > 60:
            snippet = snippet[:57] + '...'
        if self.label:
            return f"[{self.label}] {snippet}"
        return snippet or f"SourcedNote #{self.pk}"

    class Meta:
        ordering = ['sequence', 'id']
        indexes = [
            models.Index(fields=['content_type', 'object_id']),
        ]


class EntityCitation(models.Model):
    """
    Pinpoint locator (e.g. 'p. 214', 'col. 3, p. 2') for a specific
    (entity, field_name, source) link on a TimelineEvent, Person, or Location.
    """
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.PositiveIntegerField()
    content_object = GenericForeignKey('content_type', 'object_id')

    field_name = models.CharField(
        max_length=50,
        default='description',
        help_text="Field being cited (e.g. description, start_date, birth_date, location)",
    )
    source = models.ForeignKey(
        'Source',
        on_delete=models.CASCADE,
        related_name='entity_citations',
    )
    citation_detail = models.CharField(
        max_length=255,
        blank=True,
        default='',
        help_text="Pinpoint locator within the source (e.g. 'p. 214', 'col. 3, p. 2')",
    )
    created_at = models.DateTimeField(auto_now_add=True, null=True, blank=True)

    def __str__(self):
        loc = f" ({self.citation_detail})" if self.citation_detail else ""
        return f"{self.field_name}: {self.source.title}{loc}"

    class Meta:
        ordering = ['field_name', 'id']
        indexes = [
            models.Index(fields=['content_type', 'object_id']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['content_type', 'object_id', 'field_name', 'source'],
                name='unique_entity_citation',
            )
        ]
# ---------------------------------------------------------------------------
# Help & Documentation
# ---------------------------------------------------------------------------

class HelpCategory(models.Model):
    """
    Groups help topics (e.g., 'Getting Started', 'Advanced Features').
    """
    name = models.CharField(max_length=100)
    order = models.IntegerField(default=0)
    
    class Meta:
        verbose_name_plural = "Help Categories"
        ordering = ['order', 'name']
    
    def __str__(self):
        return self.name

class HelpTopic(models.Model):
    """
    Individual help pages with markdown content.
    """
    category = models.ForeignKey(HelpCategory, on_delete=models.CASCADE, related_name='topics')
    title = models.CharField(max_length=200)
    slug = models.SlugField(unique=True)
    content = models.TextField(help_text="Markdown supported")
    order = models.IntegerField(default=0)
    is_published = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['category__order', 'category__name', 'order', 'title']

    def __str__(self):
        return f"{self.category} > {self.title}"

class HelpImage(models.Model):
    """
    Images/Screenshots associated with a help topic.
    """
    topic = models.ForeignKey(HelpTopic, on_delete=models.CASCADE, related_name='images')
    image = models.ImageField(upload_to='help_images/')
    caption = models.CharField(max_length=255, blank=True)
    
    def __str__(self):
        return f"Image for {self.topic.title}"


MAP_TYPE_CHOICES = [
    ('survey', 'Survey / Platted Map'),
    ('sketch', 'Hand-Drawn Sketch (Approx.)'),
]


def map_overlay_upload_to(instance, filename):
    """
    Generates a short, collision-free media path for MapOverlay images.
    Preserves both head and tail of long filenames (e.g. Library of Congress
    sheet suffixes like -1 / -2) and appends a 12-char random hex UUID so
    repeated crops or long similar filenames never collide.
    """
    from django.utils.text import slugify
    base, ext = os.path.splitext(os.path.basename(filename or 'map'))
    ext = (ext or '.jpg').lower()
    if ext not in ('.jpg', '.jpeg', '.png', '.webp', '.gif'):
        ext = '.jpg'
    slug = slugify(base) or 'map'
    if len(slug) > 56:
        slug = f"{slug[:32]}-{slug[-20:]}"
    return f"map_overlays/{slug}_{uuid.uuid4().hex[:12]}{ext}"


class MapOverlay(HistoricalDateSyncMixin, models.Model):
    HISTORICAL_DATE_FIELDS = ('map_date',)
    """
    A georeferenced historical map or sketch image overlaid onto the Leaflet map
    via a 3-point affine transform (top-left, top-right, bottom-left lat/lng corners).
    """
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True, null=True)
    map_type = models.CharField(max_length=20, choices=MAP_TYPE_CHOICES, default='survey')
    timeline = models.ForeignKey(
        Timeline,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='map_overlays',
    )
    source = models.ForeignKey(
        'Source',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='map_overlays',
    )
    map_date = models.DateField(blank=True, null=True, help_text="Date or year depicted by this map")
    map_date_jdn = models.BigIntegerField(blank=True, null=True, db_index=True)
    map_date_granularity = models.CharField(
        max_length=10,
        choices=DATE_GRANULARITY_CHOICES,
        default='year',
        blank=True,
        null=True,
    )
    image = models.ImageField(upload_to=map_overlay_upload_to, max_length=255)
    corners = models.JSONField(
        default=dict,
        blank=True,
        help_text='Affine control corners: {"tl": [lat, lng], "tr": [lat, lng], "bl": [lat, lng]}',
    )
    default_opacity = models.FloatField(default=0.75)
    z_order = models.IntegerField(default=0)
    folder_path = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Optional slash-separated drawer path, e.g. 'Bisbee/1902' or 'Tombstone'",
    )
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='map_overlays', null=True, blank=True)
    is_private = models.BooleanField(default=False, help_text="Check to hide this map overlay from public view")
    created_at = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True, null=True, blank=True)

    @staticmethod
    def normalize_folder_path(raw_path):
        if raw_path is None:
            return ""
        parts = [seg.strip() for seg in str(raw_path).replace('\\', '/').split('/')]
        return '/'.join(seg for seg in parts if seg)

    def clean(self):
        super().clean()
        self.folder_path = self.normalize_folder_path(self.folder_path)

    def save(self, *args, **kwargs):
        self.folder_path = self.normalize_folder_path(self.folder_path)
        super().save(*args, **kwargs)

    def format_map_date(self, calendar_config=None):
        jdn = self.get_historical_jdn('map_date')
        if jdn is None:
            return ''
        return _fmt_date(jdn, self.map_date_granularity or 'year') if not calendar_config else format_date_with_precision(jdn, 'exact', self.map_date_granularity or 'year', calendar_config=calendar_config)

    def __str__(self):
        label = self.format_map_date()
        return f"{self.title} ({label})" if label else self.title

    class Meta:
        ordering = ['z_order', 'map_date_jdn', 'title']


ANNOTATION_KIND_CHOICES = [
    ('pin', 'Pin / Label'),
    ('photo', 'Photo / View'),
    ('path', 'Path / Arrow'),
    ('zone', 'Zone / Area'),
]


class MapAnnotation(models.Model):
    """
    Tactical or historiographical map markup (pin/label, photo/view, path/arrow, or zone)
    stored in geographic [lat, lng] coordinates. Can be completely freeform
    and/or linked to any combination of People, Event, Location, Source, and
    an optional MapOverlay (for overlay-specific visibility).
    """
    timeline = models.ForeignKey(
        Timeline,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='map_annotations',
    )
    overlay = models.ForeignKey(
        MapOverlay,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='legacy_annotations',
        help_text="Optional: show this markup only when the selected historical map overlay is active.",
    )
    map_overlays = models.ManyToManyField(
        MapOverlay,
        blank=True,
        related_name='annotations',
        help_text="Optional: associate this markup with zero, one, or multiple historical map overlays.",
    )
    folder_path = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Optional slash-separated drawer path, e.g. 'Bisbee/1902' or 'Routes'",
    )
    kind = models.CharField(max_length=16, choices=ANNOTATION_KIND_CHOICES, default='pin')
    label = models.CharField(max_length=255)
    notes = models.TextField(blank=True, null=True)
    image = models.ImageField(
        upload_to='map_annotation_photos/',
        blank=True,
        null=True,
        help_text="Optional photograph attached to a Photo / View map pin",
    )
    image_attribution = models.CharField(
        max_length=300,
        blank=True,
        default="",
        help_text="Credit line for the image/file (e.g. 'Photo by Jane Smith, via Wikimedia Commons' or 'Library of Congress')",
    )
    image_source_url = models.URLField(
        max_length=500,
        blank=True,
        default="",
        help_text="Direct URL to the source page (e.g. Wikimedia Commons File:... page or archive record)",
    )
    image_license = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="License or rights statement (e.g. 'Public Domain', 'CC0', 'CC BY 2.0', 'CC BY-SA 4.0', 'Fair Use / Local Archive')",
    )
    color = models.CharField(max_length=32, default='#2563eb')
    style = models.JSONField(
        default=dict,
        blank=True,
        help_text='Visual flags such as {"show_label": true, "dashed": false, "arrow": true, "icon": "pin", "bearing": 90}',
    )
    geometry = models.JSONField(
        default=dict,
        help_text='{"point": [lat, lng]} for pin/photo, or {"points": [[lat, lng], ...]} for path/zone',
    )
    people = models.ManyToManyField(Person, blank=True, related_name='map_annotations')
    event = models.ForeignKey(
        TimelineEvent,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='map_annotations',
    )
    location = models.ForeignKey(
        Location,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='map_annotations',
    )
    source = models.ForeignKey(
        'Source',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='map_annotations',
    )
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name='map_annotations', null=True, blank=True)
    is_private = models.BooleanField(default=False, help_text="Check to hide this annotation from public view")
    created_at = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True, null=True, blank=True)

    @staticmethod
    def normalize_folder_path(raw_path):
        if raw_path is None:
            return ""
        parts = [seg.strip() for seg in str(raw_path).replace('\\', '/').split('/')]
        return '/'.join(seg for seg in parts if seg)

    def clean(self):
        super().clean()
        self.folder_path = self.normalize_folder_path(self.folder_path)

    def save(self, *args, **kwargs):
        self.folder_path = self.normalize_folder_path(self.folder_path)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"[{self.get_kind_display()}] {self.label}"

    class Meta:
        ordering = ['created_at', 'id']


class UserPreference(models.Model):
    """
    Stores per-user workspace preferences such as default active timelines.
    """
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='timeline_preferences')
    default_timelines = models.ManyToManyField(Timeline, blank=True, related_name='preferred_by_users')
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Preferences for {self.user.username}"


MERGE_ENTITY_TYPE_CHOICES = [
    ('person', 'Person'),
    ('location', 'Location'),
    ('event', 'Event'),
    ('source', 'Source'),
    ('tag', 'Tag'),
]


class MergeAuditLog(models.Model):
    """
    Immutable provenance record written whenever two duplicate entities
    (Person, Location, Event, Source, or Tag) are merged into a single survivor.
    """
    entity_type = models.CharField(max_length=20, choices=MERGE_ENTITY_TYPE_CHOICES, db_index=True)
    survivor_id = models.PositiveIntegerField(db_index=True)
    survivor_label = models.CharField(max_length=255)
    absorbed_id = models.PositiveIntegerField()
    absorbed_label = models.CharField(max_length=255)
    snapshot_json = models.JSONField(default=dict, blank=True)
    summary = models.JSONField(default=dict, blank=True)
    merged_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='merge_audit_logs',
    )
    merged_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-merged_at', '-id']

    def __str__(self):
        return (
            f"Merged {self.entity_type} '{self.absorbed_label}' (#{self.absorbed_id}) "
            f"-> '{self.survivor_label}' (#{self.survivor_id})"
        )


INGESTION_BATCH_STATUS_CHOICES = [
    ('draft', 'Draft'),
    ('committed', 'Committed'),
    ('archived', 'Archived'),
]

STAGED_RECORD_TYPE_CHOICES = [
    ('person', 'Person'),
    ('location', 'Location'),
    ('event', 'Event'),
    ('sourced_note', 'Sourced Note'),
    ('relationship', 'Relationship'),
    ('dispute', 'Disputed Fact'),
]

STAGED_RECORD_REVIEW_STATUS_CHOICES = [
    ('pending', 'Pending Review'),
    ('approved', 'Approved'),
    ('rejected', 'Rejected'),
    ('committed', 'Committed'),
]

STAGED_PASSAGE_RELEVANCE_CHOICES = [
    ('high', 'High'),
    ('medium', 'Medium'),
    ('low', 'Low'),
]


class IngestionBatch(models.Model):
    """
    Transient pre-commit staging container for passage-grouped historical records
    awaiting human fact-checking and approval.
    """
    title = models.CharField(max_length=255)
    theme = models.CharField(max_length=255, blank=True, default='')
    source = models.ForeignKey(
        Source,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='ingestion_batches',
    )
    source_meta = models.JSONField(default=dict, blank=True)
    raw_json = models.JSONField(default=dict, blank=True)
    reconcile_meta = models.JSONField(default=dict, blank=True)
    status = models.CharField(
        max_length=20,
        choices=INGESTION_BATCH_STATUS_CHOICES,
        default='draft',
        db_index=True,
    )
    timeline = models.ForeignKey(
        Timeline,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='ingestion_batches',
    )
    owner = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='ingestion_batches',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at', '-id']
        verbose_name_plural = 'Ingestion Batches'

    def __str__(self):
        return f"{self.title} ({self.get_status_display()})"


class StagedPassage(models.Model):
    """
    Source passage within an IngestionBatch holding verbatim quote provenance,
    citation metadata, relevance, and inclusion state for derived records.
    """
    batch = models.ForeignKey(
        IngestionBatch,
        on_delete=models.CASCADE,
        related_name='passages',
    )
    passage_id = models.CharField(max_length=120, db_index=True)
    order = models.PositiveIntegerField(default=0, db_index=True)
    page_range = models.CharField(max_length=120, blank=True, default='')
    source_images = models.JSONField(default=list, blank=True)
    citation_detail = models.CharField(max_length=255, blank=True, default='')
    quote = models.TextField(blank=True, default='')
    passage_summary = models.TextField(blank=True, default='')
    relevance = models.CharField(
        max_length=20,
        choices=STAGED_PASSAGE_RELEVANCE_CHOICES,
        default='medium',
        db_index=True,
    )
    included = models.BooleanField(default=True)

    class Meta:
        ordering = ['order', 'id']

    def __str__(self):
        return f"{self.passage_id} ({self.get_relevance_display()}) in Batch #{self.batch_id}"


class StagedRecord(models.Model):
    """
    Individual staged entity, note, relationship, or dispute extracted from a
    source passage, preserving verbatim quote provenance and inference flags.
    """
    batch = models.ForeignKey(
        IngestionBatch,
        on_delete=models.CASCADE,
        related_name='records',
    )
    passage = models.ForeignKey(
        StagedPassage,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='extractions',
    )
    record_type = models.CharField(
        max_length=20,
        choices=STAGED_RECORD_TYPE_CHOICES,
        db_index=True,
    )
    payload = models.JSONField(default=dict)
    verbatim_quote = models.TextField(blank=True, default='')
    citation_detail = models.CharField(max_length=255, blank=True, default='')
    is_inferred = models.BooleanField(default=False)
    track_as_record = models.BooleanField(default=True)
    coalesce_key = models.CharField(max_length=255, blank=True, default='', db_index=True)
    order = models.PositiveIntegerField(default=0)
    matched_entity_id = models.PositiveIntegerField(null=True, blank=True)
    reconcile_meta = models.JSONField(default=dict, blank=True)
    review_status = models.CharField(
        max_length=20,
        choices=STAGED_RECORD_REVIEW_STATUS_CHOICES,
        default='pending',
        db_index=True,
    )
    reviewer_notes = models.TextField(blank=True, default='')

    class Meta:
        ordering = ['order', 'id']

    def __str__(self):
        return f"[{self.get_record_type_display()}] {self.get_review_status_display()} (Batch #{self.batch_id})"
