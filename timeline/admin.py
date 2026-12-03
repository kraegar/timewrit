from django.contrib import admin
from django.db.models import Q
from django.utils.safestring import mark_safe
from django.utils.translation import gettext_lazy as _
from simple_history.admin import SimpleHistoryAdmin
from django.contrib.contenttypes.admin import GenericTabularInline
from .models import Location, LocationAlias, MapAnnotation, MapOverlay, Person, TimelineEvent, Timeline, TimelineCollaborator, EventImage, PersonRelationship, Source, Tag, Attachment, Story, StoryEvent, DisputedFact, SourcedNote, PublicComment, ResearchQuestion, HelpCategory, HelpTopic, HelpImage
from .permissions import can_delete_entity, can_edit_entity, can_manage_timeline, get_editable_timeline_ids


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    list_display = ('name', 'color', 'needs_research')
    list_filter = ('needs_research',)
    search_fields = ('name',)
    fieldsets = (
        ('Basic Information', {
            'fields': ('name', 'color')
        }),
        ('Research & Internal Notes', {
            'fields': ('needs_research', 'researcher_notes')
        }),
    )

class DiscoveryFilter(admin.SimpleListFilter):
    title = _('Discovery')
    parameter_name = 'discovery'

    def lookups(self, request, model_admin):
        return (
            ('others', _("Show others' items")),
        )

    def queryset(self, request, queryset):
        if self.value() == 'others':
            return queryset.exclude(owner=request.user)
        return queryset

class ViewModeFilter(admin.SimpleListFilter):
    title = _('View Mode')
    parameter_name = 'view'

    def lookups(self, request, model_admin):
        return (
            ('rels', _('Relationships (Timelines/People)')),
            ('research', _('Research (Notes/Status)')),
        )

    def queryset(self, request, queryset):
        return queryset

class OwnedAdmin(admin.ModelAdmin):
    readonly_fields = ('owner',)
    """
    Mixin to enforce ownership in the admin.
    Users only see their own data by default, unless they are superusers or discovery is on.
    Provides a 'Clone to My Collection' action.
    """
    def save_model(self, request, obj, form, change):
        if not obj.owner_id:
            obj.owner = request.user
        super().save_model(request, obj, form, change)

    def save_formset(self, request, form, formset, change):
        instances = formset.save(commit=False)
        for instance in instances:
            if hasattr(instance, 'owner') and not instance.owner_id:
                instance.owner = request.user
            if isinstance(instance, TimelineCollaborator) and not instance.added_by_id:
                instance.added_by = request.user
            instance.save()
        for obj in getattr(formset, 'deleted_objects', ()):
            obj.delete()
        formset.save_m2m()

    def get_changeform_initial_data(self, request):
        initial = super().get_changeform_initial_data(request)
        clone_id = request.GET.get('clone_from')
        if clone_id:
            try:
                obj = self.model.objects.get(pk=clone_id)
                for field in obj._meta.fields:
                    if field.name not in ['id', 'pk', 'owner', 'created_at', 'updated_at', 'researcher_notes', 'needs_research']:
                        initial[field.name] = getattr(obj, field.name)
                
                # Explicitly clear research fields for clones
                initial['researcher_notes'] = ""
                initial['needs_research'] = False
                
                # Special handling for M2M if needed (though initial doesn't support list of IDs easily for all widgets)
                if hasattr(obj, 'people'):
                    initial['people'] = [p.pk for p in obj.people.all()]
                if hasattr(obj, 'timelines'):
                    initial['timelines'] = [t.pk for t in obj.timelines.all()]
                    
            except self.model.DoesNotExist:
                pass
        return initial

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        if request.user.is_superuser:
            return qs
        
        # If 'others' filter is active, it's handled by DiscoveryFilter.queryset
        # But we need a default behavior: show only own + shared timeline items if NO filter is set.
        if 'discovery' in request.GET:
            return qs

        editable_tl_ids = get_editable_timeline_ids(request.user)
        if not editable_tl_ids:
            return qs.filter(owner=request.user)
        if self.model is Timeline:
            return qs.filter(Q(owner=request.user) | Q(id__in=editable_tl_ids)).distinct()
        if self.model is TimelineEvent:
            return qs.filter(Q(owner=request.user) | Q(timelines__id__in=editable_tl_ids)).distinct()
        if self.model is MapOverlay:
            return qs.filter(Q(owner=request.user) | Q(timeline_id__in=editable_tl_ids)).distinct()
        if self.model is MapAnnotation:
            return qs.filter(
                Q(owner=request.user) | Q(timeline_id__in=editable_tl_ids) | Q(overlay__timeline_id__in=editable_tl_ids)
            ).distinct()
        if self.model is Story:
            return qs.filter(
                Q(owner=request.user) | Q(timeline_id__in=editable_tl_ids) | Q(storyevent__event__timelines__id__in=editable_tl_ids)
            ).distinct()
        return qs.filter(owner=request.user)

    def has_change_permission(self, request, obj=None):
        if obj is not None and not can_edit_entity(request.user, obj):
            return False
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        if obj is not None and not can_delete_entity(request.user, obj):
            return False
        return super().has_delete_permission(request, obj)

    @admin.display(description='Copy')
    def clone_link(self, obj):
        from django.utils.html import format_html
        from django.urls import reverse
        owner_name = obj.owner.username if obj.owner else "none"
        return format_html('<a class="button clone-btn-list" data-owner="{}" href="{}?clone_from={}" style="background-color: #2563EB; color: white; padding: 2px 8px; border-radius: 4px; font-size: 10px;">Quick Copy</a>', 
                           owner_name, reverse(f'admin:timeline_{obj._meta.model_name}_add'), obj.pk)

    @admin.display(description='Owner')
    def owner_display(self, obj):
        from django.utils.html import format_html
        owner_name = obj.owner.username if obj.owner else "None"
        return format_html('<span class="owner-cell" data-username="{}">{}</span>', owner_name, owner_name)

    @admin.action(description="Quick Copy selected to my collection")
    def clone_to_my_collection(self, request, queryset):
        count = 0
        field_names = {f.name for f in self.model._meta.fields}
        for obj in queryset:
            orig_pk = obj.pk
            orig_obj = self.model.objects.get(pk=orig_pk)
            obj.pk = None
            obj.owner = request.user
            if 'cloned_from' in field_names:
                obj.cloned_from = orig_obj
            if 'is_default' in field_names:
                obj.is_default = False
            if 'researcher_notes' in field_names:
                obj.researcher_notes = ""
            if 'needs_research' in field_names:
                obj.needs_research = False
            obj.save()
            new_obj = obj

            if hasattr(orig_obj, 'people'):
                new_obj.people.set(orig_obj.people.all())
            if hasattr(orig_obj, 'timelines'):
                # ONLY keep links to timelines owned by the current user
                # to avoid polluting other people's timelines with clones
                new_obj.timelines.set(orig_obj.timelines.filter(owner=request.user))
            if hasattr(orig_obj, 'tags'):
                new_obj.tags.set(orig_obj.tags.all())
            if hasattr(orig_obj, 'description_sources'):
                new_obj.description_sources.set(orig_obj.description_sources.all())
            if hasattr(orig_obj, 'sourced_notes'):
                from django.contrib.contenttypes.models import ContentType
                ct = ContentType.objects.get_for_model(self.model)
                for sn in orig_obj.sourced_notes.all():
                    SourcedNote.objects.create(
                        content_type=ct,
                        object_id=new_obj.pk,
                        note_type=sn.note_type,
                        label=sn.label,
                        date_context=sn.date_context,
                        text=sn.text,
                        source=sn.source,
                        citation_detail=sn.citation_detail,
                        sequence=sn.sequence,
                        owner=request.user,
                    )

            count += 1
        self.message_user(request, f"Successfully copied {count} items to your collection.")

class SuperuserOnlyMixin:
    """
    Restrict admin access to superusers only.
    Standard staff or 'Researchers' will not have view/add/change/delete permissions.
    """
    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser

@admin.register(Source)
class SourceAdmin(OwnedAdmin):
    list_select_related = ('owner', 'parent')
    list_display = ('title', 'source_tier', 'parent', 'author', 'publication_date', 'needs_research', 'is_private', 'owner_display')
    search_fields = ('title', 'author', 'url', 'owner__username')
    list_filter = (DiscoveryFilter, 'source_tier', 'owner', 'needs_research', 'is_private', 'tags')
    autocomplete_fields = ('parent',)
    filter_horizontal = ('tags',)
    actions = ['clone_to_my_collection']

class TimelineCollaboratorInline(admin.TabularInline):
    model = TimelineCollaborator
    fk_name = 'timeline'
    extra = 1
    fields = ('user', 'role', 'added_by', 'created_at')
    readonly_fields = ('added_by', 'created_at')

    def has_add_permission(self, request, obj=None):
        return obj is None or can_manage_timeline(request.user, obj)

    def has_change_permission(self, request, obj=None):
        return obj is None or can_manage_timeline(request.user, obj)

    def has_delete_permission(self, request, obj=None):
        return obj is None or can_manage_timeline(request.user, obj)


CALENDAR_CONFIG_HELP_TEXT = mark_safe("""
<details style="margin-top: 0.5rem; border: 1px solid #e5e7eb; padding: 0.75rem; border-radius: 0.375rem; background-color: #f9fafb; font-size: 0.85rem;">
    <summary style="cursor: pointer; font-weight: 600; color: #2563eb;">Calendar &amp; Era Skin JSON reference. Click here for guide &amp; copy-paste examples.</summary>
    <div style="margin-top: 0.75rem; color: #374151; line-height: 1.5;">
        <p style="margin: 0 0 0.5rem 0;">Leave as <code>{}</code> for standard Gregorian (<strong>BCE / CE</strong>). Or set <code>"enabled": true</code> to reskin dates visually while keeping chronological sorting intact:</p>
        <ul style="margin: 0 0 0.75rem 1.2rem; padding: 0;">
            <li><code>enabled</code> (bool): Turn custom skin on/off.</li>
            <li><code>name</code> / <code>preset</code>: Display name + preset (<code>gregorian</code>, <code>bc_ad</code>, <code>roman_auc</code>, <code>fantasy_ages</code>, <code>dalereckoning</code>, <code>custom</code>).</li>
            <li><code>bce_label</code> / <code>ce_label</code> / <code>show_ce_label</code>: Epoch suffixes (e.g. <code>"BC"</code>/<code>"AD"</code> or <code>"BDR"</code>/<code>"DR"</code>).</li>
            <li><code>year_offset</code> (int) &amp; <code>hide_zero_year</code> (bool): Shift displayed years (e.g. <code>753</code> for Roman AUC) and skip Year 0 (<code>1 BCE → 1 CE</code>).</li>
            <li><code>months</code> (list of 12 strings, or <code>[]</code>): Rename Jan–Dec cleanly in timeline, cards, and exports.</li>
            <li><code>eras</code> (list): Multi-era cutoffs sorted by <code>start_year</code> with optional year reset per age.</li>
        </ul>
        <div style="font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; white-space: pre-wrap; background: #ffffff; border: 1px solid #e5e7eb; padding: 0.6rem; border-radius: 0.25rem; font-size: 0.78rem;">// 1. Ancient History (BC / AD)
{"enabled": true, "preset": "bc_ad", "name": "Ancient History", "bce_label": "BC", "ce_label": "AD", "show_ce_label": false, "hide_zero_year": true, "year_offset": 0, "months": [], "eras": []}

// 2. Roman Ab Urbe Condita (753 BCE = Year 1 AUC)
{"enabled": true, "preset": "roman_auc", "name": "Roman AUC", "bce_label": "Before Founding", "ce_label": "AUC", "show_ce_label": true, "hide_zero_year": true, "year_offset": 753, "months": [], "eras": []}

// 3. Multi-Era Chronicle Ages (resets numbering at each age)
{"enabled": true, "preset": "fantasy_ages", "name": "Chronicle Ages", "bce_label": "Before Ages", "ce_label": "", "show_ce_label": true, "hide_zero_year": true, "year_offset": 0, "months": [], "eras": [{"name": "First Age", "abbr": "FA", "start_year": 1, "reset_numbering": true}, {"name": "Second Age", "abbr": "SA", "start_year": 1001, "reset_numbering": true}, {"name": "Third Age", "abbr": "TA", "start_year": 2001, "reset_numbering": true}]}

// 4. Custom 12 Month Names (Dalereckoning / Harptos)
{"enabled": true, "preset": "dalereckoning", "name": "Dalereckoning", "bce_label": "BDR", "ce_label": "DR", "show_ce_label": true, "hide_zero_year": true, "year_offset": 0, "months": ["Hammer", "Alturiak", "Ches", "Tarsakh", "Mirtul", "Kythorn", "Flamerule", "Eleasis", "Eleint", "Marpenoth", "Uktar", "Nightal"], "eras": []}</div>
    </div>
</details>
""")


@admin.register(Timeline)
class TimelineAdmin(OwnedAdmin):
    list_select_related = ('owner', 'parent')
    inlines = [TimelineCollaboratorInline]
    @admin.action(description="🚀 Full Deep Copy (including events and stories)")
    def full_deep_copy(self, request, queryset):
        from .tasks import run_full_deep_copy
        count = 0
        for timeline in queryset:
            run_full_deep_copy(timeline.pk, request.user.pk)
            count += 1
        self.message_user(request, f"Successfully deep-copied {count} timeline(s) to your collection.")

    list_display = ('name', 'owner_display', 'parent', 'is_default', 'is_private', 'needs_research', 'clone_link')
    search_fields = ('name', 'parent__name', 'owner__username')
    list_filter = (DiscoveryFilter, 'owner', 'needs_research', 'is_private', 'parent', 'is_default')
    autocomplete_fields = ('parent',)
    actions = ['clone_to_my_collection', 'full_deep_copy']
    fieldsets = (
        ('Timeline Configuration', {
            'fields': ('name', 'parent', 'description', 'map_basemap', 'calendar_config', 'is_default', 'is_private')
        }),
        ('Research & Internal Notes', {
            'fields': ('needs_research', 'researcher_notes')
        }),
    )

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        formfield = super().formfield_for_dbfield(db_field, request, **kwargs)
        if db_field.name == 'calendar_config' and formfield is not None:
            formfield.help_text = CALENDAR_CONFIG_HELP_TEXT
        return formfield

    def get_readonly_fields(self, request, obj=None):
        readonly = super().get_readonly_fields(request, obj)
        if not request.user.is_superuser:
            if 'is_default' not in readonly:
                return list(readonly) + ['is_default']
        return readonly

class LocationAttachmentInline(admin.TabularInline):
    model = Attachment.locations.through
    extra = 1
    verbose_name = "Attachment"
    verbose_name_plural = "Attachments"

class LocationAliasInline(admin.TabularInline):
    model = LocationAlias
    extra = 1

class DisputedFactInline(GenericTabularInline):
    model = DisputedFact
    extra = 1

class SourcedNoteInline(GenericTabularInline):
    model = SourcedNote
    extra = 1
    fields = ('sequence', 'note_type', 'label', 'date_context', 'text', 'source', 'citation_detail')
    autocomplete_fields = ('source',)

class PublicCommentInline(GenericTabularInline):
    model = PublicComment
    extra = 0
    readonly_fields = ('author_name', 'email', 'body', 'created_at')
    can_delete = False

class ResearchQuestionInline(GenericTabularInline):
    model = ResearchQuestion
    extra = 1
    fields = ('question', 'status', 'priority')

@admin.register(Location)
class LocationAdmin(SimpleHistoryAdmin, OwnedAdmin):
    list_select_related = ('owner', 'parent')
    inlines = [SourcedNoteInline, ResearchQuestionInline, LocationAliasInline, LocationAttachmentInline, DisputedFactInline, PublicCommentInline]
    list_display = ('name', 'owner_display', 'parent', 'status', 'is_private', 'needs_research', 'coordinates', 'has_image', 'clone_link')

    @admin.display(description='Image', boolean=True)
    def has_image(self, obj):
        return bool(obj.image)
    search_fields = ('name', 'parent__name', 'owner__username', 'aliases__name')
    list_filter = (DiscoveryFilter, 'owner', 'needs_research', 'is_private', 'status', 'parent', 'tags')
    autocomplete_fields = ('parent', 'coordinates_source', 'established_date_source', 'ceased_date_source')
    filter_horizontal = ('description_sources', 'tags')
    actions = ['clone_to_my_collection']

    fieldsets = (
        ('Basic Information', {
            'fields': ('name', 'parent', 'status', 'is_private', 'image', 'link', 'wikipedia_url', 'description', 'description_sources', 'tags')
        }),
        ('Geography', {
            'fields': (
                'coordinates',
                'coordinates_source'
            )
        }),
        ('Timeline Dates', {
            'fields': (
                ('established_date', 'established_date_precision', 'established_date_granularity', 'established_date_source'),
                ('ceased_date', 'ceased_date_precision', 'ceased_date_granularity', 'ceased_date_source')
            )
        }),
        ('Research & Internal Notes', {
            'fields': ('needs_research', 'researcher_notes')
        }),
    )


    class Media:
        js = ('timeline/js/admin_ai.js',)
        css = {
            'all': ('timeline/css/admin_ai.css',)
        }

class PersonRelationshipInline(admin.TabularInline):
    model = PersonRelationship
    fk_name = 'from_person'
    extra = 1
    autocomplete_fields = ('to_person', 'source')

class PersonAttachmentInline(admin.TabularInline):
    model = Attachment.people.through
    extra = 1
    verbose_name = "Attachment"
    verbose_name_plural = "Attachments"

@admin.register(Person)
class PersonAdmin(SimpleHistoryAdmin, OwnedAdmin):
    list_select_related = ('owner',)
    list_display = ('name', 'owner_display', 'disambiguation', 'status', 'is_private', 'needs_research', 'birth_date', 'death_date', 'clone_link')
    search_fields = ('name', 'disambiguation', 'owner__username', 'birth_location__aliases__name', 'death_location__aliases__name')
    list_filter = (DiscoveryFilter, 'owner', 'needs_research', 'is_private', 'status', 'tags')
    inlines = [SourcedNoteInline, ResearchQuestionInline, PersonRelationshipInline, PersonAttachmentInline, DisputedFactInline, PublicCommentInline]
    autocomplete_fields = ('birth_location', 'death_location', 'birth_date_source', 'birth_location_source', 'death_date_source', 'death_location_source', 'burial_location_source')
    filter_horizontal = ('description_sources', 'tags')
    actions = ['clone_to_my_collection']

    fieldsets = (
        ('Basic Information', {
            'fields': (('name', 'gender', 'gender_custom'), 'status', 'is_private', 'disambiguation', 'image', 'link', 'wikipedia_url', 'description', 'description_sources', 'tags')
        }),
        ('Birth', {
            'fields': (
                ('birth_date', 'birth_date_precision', 'birth_date_granularity', 'birth_date_source'),
                ('birth_location', 'birth_location_source')
            )
        }),
        ('Death', {
            'fields': (
                ('death_date', 'death_date_precision', 'death_date_granularity', 'death_date_source'),
                ('death_location', 'death_location_source'),
                ('burial_location', 'burial_location_source')
            )
        }),
        ('Research & Internal Notes', {
            'fields': ('needs_research', 'researcher_notes')
        }),
    )


    class Media:
        js = ('timeline/js/admin_ai.js',)
        css = {
            'all': ('timeline/css/admin_ai.css',)
        }

class EventImageInline(admin.TabularInline):
    model = EventImage
    extra = 1

class EventAttachmentInline(admin.TabularInline):
    model = Attachment.events.through
    extra = 1
    verbose_name = "Attachment"
    verbose_name_plural = "Attachments"

class StoryEventInline(admin.TabularInline):
    model = StoryEvent
    extra = 1
    fields = ('story', 'sequence', 'heading')
    autocomplete_fields = ('story',)


class StoryStepInline(admin.StackedInline):
    model = StoryEvent
    extra = 1
    autocomplete_fields = ('event',)
    fields = (
        ('sequence', 'event', 'heading'),
        'narrative',
        'replace_event_description',
        ('image', 'image_caption'),
        ('map_overlay', 'map_zoom'),
    )

@admin.register(TimelineEvent)
class TimelineEventAdmin(SimpleHistoryAdmin, OwnedAdmin):
    list_select_related = ('owner', 'location', 'parent')
    list_prefetch_related = ('people', 'timelines')
    inlines = [SourcedNoteInline, ResearchQuestionInline, EventImageInline, EventAttachmentInline, StoryEventInline, DisputedFactInline, PublicCommentInline]
    
    def get_list_display(self, request):
        view = request.GET.get('view')
        base = ['title', 'owner_display']
        if view == 'rels':
            return base + ['display_people', 'display_timelines', 'location', 'is_private', 'clone_link']
        elif view == 'research':
            return base + ['status', 'needs_research', 'is_private', 'researcher_notes_summary', 'clone_link']
        return ['title', 'owner_display', 'status', 'needs_research', 'is_private', 'start_date', 'end_date', 'location', 'clone_link']

    @admin.display(description='People')
    def display_people(self, obj):
        return ", ".join([p.name for p in obj.people.all()])

    @admin.display(description='Timelines')
    def display_timelines(self, obj):
        return ", ".join([t.name for t in obj.timelines.all()])

    @admin.display(description='Notes Summary')
    def researcher_notes_summary(self, obj):
        if not obj.researcher_notes:
            return ""
        return (obj.researcher_notes[:75] + '...') if len(obj.researcher_notes) > 75 else obj.researcher_notes

    list_filter = (ViewModeFilter, DiscoveryFilter, 'owner', 'is_private', 'needs_research', 'status', 'timelines', 'people', 'location', 'start_date', 'tags')
    search_fields = ('title', 'description', 'people__name', 'people__birth_location__aliases__name', 'people__death_location__aliases__name', 'timelines__name', 'owner__username', 'location__aliases__name', 'end_location__aliases__name')
    autocomplete_fields = ('parent', 'location', 'end_location', 'people', 'timelines', 'start_date_source', 'end_date_source', 'location_source', 'end_location_source')
    filter_horizontal = ('description_sources', 'tags')
    actions = ['clone_to_my_collection']

    fieldsets = (
        ('Core Event details', {
            'fields': ('title', 'status', 'is_private', 'image', 'link', 'wikipedia_url', 'description', 'description_sources', 'tags')
        }),
        ('Start Date', {
            'fields': (
                ('start_date', 'start_date_precision', 'start_date_granularity', 'start_date_source'),
            )
        }),
        ('End Date', {
            'fields': (
                ('end_date', 'end_date_precision', 'end_date_granularity', 'end_date_source'),
            )
        }),
        ('Location', {
            'fields': (
                ('location', 'location_source'),
                ('end_location', 'end_location_source'),
            )
        }),
        ('Relationships', {
            'fields': ('parent', 'people', 'timelines')
        }),
        ('Advanced Options', {
            'classes': ('collapse',),
            'fields': ('is_auto_generated',)
        }),
        ('Research & Internal Notes', {
            'fields': ('needs_research', 'researcher_notes')
        }),
    )


    class Media:
        js = ('timeline/js/admin_ai.js',)
        css = {
            'all': ('timeline/css/admin_ai.css',)
        }

@admin.register(Attachment)
class AttachmentAdmin(OwnedAdmin):
    list_display = ('title', 'file_type', 'owner')
    list_filter = ('file_type',)
    search_fields = ('title', 'description')
    filter_horizontal = ('events', 'people', 'locations', 'sources')

@admin.register(Story)
class StoryAdmin(OwnedAdmin):
    list_select_related = ('owner', 'timeline')
    list_display = ('title', 'timeline', 'owner_display', 'color', 'is_private', 'needs_research', 'clone_link')
    search_fields = ('title', 'description', 'owner__username')
    list_filter = (DiscoveryFilter, 'timeline', 'owner', 'needs_research', 'is_private', 'tags')
    filter_horizontal = ('tags',)
    actions = ['clone_to_my_collection']
    inlines = [ResearchQuestionInline, StoryStepInline, PublicCommentInline]
    fieldsets = (
        ('Story Details', {
            'fields': ('title', 'timeline', 'description', 'cover_image', 'conclusion', 'color', 'is_private', 'tags')
        }),
        ('Research & Internal Notes', {
            'fields': ('needs_research', 'researcher_notes')
        }),
    )

@admin.register(DisputedFact)
class DisputedFactAdmin(OwnedAdmin):
    list_display = ('field_name', 'alternative_value', 'content_type', 'object_id', 'content_object', 'owner_display', 'is_resolved')
    list_filter = ('is_resolved', 'field_name', 'owner', 'content_type')
    search_fields = ('field_name', 'alternative_value', 'notes', 'owner__username')
    autocomplete_fields = ('source',)
    actions = ['clone_to_my_collection']


@admin.register(SourcedNote)
class SourcedNoteAdmin(OwnedAdmin):
    list_display = ('label', 'note_type', 'date_context', 'content_type', 'content_object', 'source', 'citation_detail', 'owner_display')
    list_filter = ('note_type', 'content_type', 'owner')
    search_fields = ('label', 'text', 'citation_detail', 'date_context', 'source__title', 'owner__username')
    autocomplete_fields = ('source',)
    actions = ['clone_to_my_collection']

@admin.register(PublicComment)
class PublicCommentAdmin(admin.ModelAdmin):
    list_display = ('author_name', 'content_type', 'content_object', 'status', 'created_at', 'target_owner')
    list_filter = ('status', 'content_type', 'target_owner')
    search_fields = ('author_name', 'email', 'body')
    readonly_fields = ('author_name', 'email', 'body', 'content_type', 'object_id', 'target_owner', 'created_at')

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        if request.user.is_superuser:
            return qs
        return qs.filter(target_owner=request.user)

    def has_change_permission(self, request, obj=None):
        if obj is not None and not request.user.is_superuser and obj.target_owner != request.user:
            return False
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        if obj is not None and not request.user.is_superuser and obj.target_owner != request.user:
            return False
        return super().has_delete_permission(request, obj)

@admin.register(ResearchQuestion)
class ResearchQuestionAdmin(OwnedAdmin):
    list_display = ('question', 'content_type', 'content_object', 'status', 'priority', 'owner_display', 'created_at')
    list_filter = ('status', 'priority', 'content_type', 'owner')
    search_fields = ('question', 'answer', 'owner__username')


@admin.register(HelpCategory)
class HelpCategoryAdmin(SuperuserOnlyMixin, admin.ModelAdmin):
    list_display = ('name', 'order')
    list_editable = ('order',)

class HelpImageInline(admin.TabularInline):
    model = HelpImage
    extra = 1

@admin.register(HelpTopic)
class HelpTopicAdmin(SuperuserOnlyMixin, admin.ModelAdmin):
    list_display = ('title', 'category', 'order', 'is_published')
    list_filter = ('category', 'is_published')
    list_editable = ('order', 'is_published')
    search_fields = ('title', 'content')
    prepopulated_fields = {'slug': ('title',)}
    inlines = [HelpImageInline]


@admin.register(MapOverlay)
class MapOverlayAdmin(OwnedAdmin):
    list_display = ('title', 'timeline', 'map_type', 'map_date', 'default_opacity', 'is_private', 'owner')
    list_filter = ('map_type', 'is_private', 'timeline')
    search_fields = ('title', 'description')


@admin.register(MapAnnotation)
class MapAnnotationAdmin(OwnedAdmin):
    list_display = ('label', 'kind', 'timeline', 'overlay', 'color', 'is_private', 'owner')
    list_filter = ('kind', 'is_private', 'timeline', 'overlay')
    search_fields = ('label', 'notes')
    filter_horizontal = ('people',)
