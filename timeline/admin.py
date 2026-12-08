from django.contrib import admin
from django.db.models import Q
from django.utils.translation import gettext_lazy as _
from simple_history.admin import SimpleHistoryAdmin
from django.contrib.contenttypes.admin import GenericTabularInline
from .models import IngestionBatch, Location, LocationAlias, MapAnnotation, MapOverlay, MergeAuditLog, Person, PersonAlias, StagedPassage, StagedRecord, TimelineEvent, EventParticipant, Timeline, TimelineCollaborator, EventImage, PersonRelationship, Source, Tag, Attachment, Story, StoryEvent, DisputedFact, SourcedNote, EntityCitation, ResearchQuestion, HelpCategory, HelpTopic, HelpImage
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
                    if field.name not in ['id', 'pk', 'owner', 'created_at', 'updated_at', 'needs_research']:
                        initial[field.name] = getattr(obj, field.name)
                
                # Explicitly clear research fields for clones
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
            if 'needs_research' in field_names:
                obj.needs_research = False
            obj.save()
            new_obj = obj

            if isinstance(orig_obj, TimelineEvent):
                for ep in orig_obj.participants.all():
                    EventParticipant.objects.get_or_create(
                        event=new_obj,
                        person_id=ep.person_id,
                        defaults={'role': ep.role, 'source_id': ep.source_id},
                    )
            elif hasattr(orig_obj, 'people'):
                new_obj.people.set(orig_obj.people.all())
            if hasattr(orig_obj, 'timelines'):
                # ONLY keep links to timelines owned by the current user
                # to avoid polluting other people's timelines with clones
                new_obj.timelines.set(orig_obj.timelines.filter(owner=request.user))
            if hasattr(orig_obj, 'tags'):
                new_obj.tags.set(orig_obj.tags.all())
            if hasattr(orig_obj, 'citations'):
                from django.contrib.contenttypes.models import ContentType
                ct = ContentType.objects.get_for_model(self.model)
                for cit in orig_obj.citations.all():
                    EntityCitation.objects.get_or_create(
                        content_type=ct,
                        object_id=new_obj.pk,
                        field_name=cit.field_name,
                        source=cit.source,
                        defaults={'citation_detail': cit.citation_detail},
                    )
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
                        dispute_group=sn.dispute_group,
                        sequence=sn.sequence,
                        is_private=sn.is_private,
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

class SourcedNoteInline(GenericTabularInline):
    model = SourcedNote
    extra = 1
    fields = ('sequence', 'note_type', 'label', 'date_context', 'text', 'source', 'citation_detail', 'dispute_group', 'is_private')
    autocomplete_fields = ('source',)


@admin.register(Source)
class SourceAdmin(OwnedAdmin):
    list_select_related = ('owner', 'parent')
    inlines = [SourcedNoteInline]
    list_display = ('title', 'source_tier', 'parent', 'author', 'publication_date', 'needs_research', 'is_private', 'owner_display')
    search_fields = ('title', 'author', 'archive_reference', 'url', 'owner__username')
    list_filter = (DiscoveryFilter, 'source_tier', 'owner', 'needs_research', 'is_private', 'tags')
    autocomplete_fields = ('parent',)
    filter_horizontal = ('tags',)
    actions = ['clone_to_my_collection']
    fieldsets = (
        ('Source Details', {
            'fields': ('title', 'parent', 'source_tier', 'author', 'publication_date', 'archive_reference', 'original_date', 'original_date_precision', 'original_date_granularity', 'url', 'is_private', 'tags')
        }),
        ('Research Flag', {
            'fields': ('needs_research',)
        }),
    )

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


@admin.register(Timeline)
class TimelineAdmin(OwnedAdmin):
    list_select_related = ('owner', 'parent')
    inlines = [TimelineCollaboratorInline, SourcedNoteInline]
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
            'fields': ('name', 'parent', 'description', 'map_basemap', 'calendar_config', 'default_window_start', 'default_window_end', 'is_default', 'is_private')
        }),
        ('Research Flag', {
            'fields': ('needs_research',)
        }),
    )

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

class PersonAliasInline(admin.TabularInline):
    model = PersonAlias
    extra = 1
    fields = ('name', 'alias_type', 'valid_from', 'valid_to')

class DisputedFactInline(GenericTabularInline):
    model = DisputedFact
    extra = 1
    fields = ('field_name', 'claim_label', 'alternative_value', 'source', 'citation_detail', 'disputed_note', 'notes', 'is_resolved')
    autocomplete_fields = ('source',)

class EntityCitationInline(GenericTabularInline):
    model = EntityCitation
    extra = 1
    fields = ('field_name', 'source', 'citation_detail')
    autocomplete_fields = ('source',)

class EventParticipantInline(admin.TabularInline):
    model = EventParticipant
    extra = 1
    fields = ('person', 'role', 'source')
    autocomplete_fields = ('person', 'source')

class ResearchQuestionInline(GenericTabularInline):
    model = ResearchQuestion
    extra = 1
    fields = ('question', 'status', 'priority')

@admin.register(Location)
class LocationAdmin(SimpleHistoryAdmin, OwnedAdmin):
    list_select_related = ('owner', 'parent')
    inlines = [SourcedNoteInline, EntityCitationInline, ResearchQuestionInline, LocationAliasInline, LocationAttachmentInline, DisputedFactInline]
    list_display = ('name', 'owner_display', 'parent', 'is_private', 'needs_research', 'coordinates', 'has_image', 'clone_link')

    @admin.display(description='Image', boolean=True)
    def has_image(self, obj):
        return bool(obj.image)
    search_fields = ('name', 'parent__name', 'owner__username', 'aliases__name')
    list_filter = (DiscoveryFilter, 'owner', 'needs_research', 'is_private', 'parent', 'tags')
    autocomplete_fields = ('parent',)
    filter_horizontal = ('tags', 'timelines')
    actions = ['clone_to_my_collection']

    fieldsets = (
        ('Basic Information', {
            'fields': ('name', 'parent', 'is_private', 'image', 'image_attribution', 'image_source_url', 'image_license', 'link', 'wikipedia_url', 'description', 'tags', 'timelines')
        }),
        ('Geography', {
            'fields': ('coordinates',)
        }),
        ('Timeline Dates', {
            'fields': (
                ('established_date', 'established_date_precision', 'established_date_granularity'),
                ('ceased_date', 'ceased_date_precision', 'ceased_date_granularity')
            )
        }),
        ('Research Flag', {
            'fields': ('needs_research',)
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
    list_display = ('name', 'owner_display', 'disambiguation', 'is_private', 'needs_research', 'birth_date', 'death_date', 'clone_link')
    search_fields = ('name', 'disambiguation', 'owner__username', 'aliases__name', 'birth_location__aliases__name', 'death_location__aliases__name')
    list_filter = (DiscoveryFilter, 'owner', 'needs_research', 'is_private', 'tags')
    inlines = [SourcedNoteInline, EntityCitationInline, ResearchQuestionInline, PersonAliasInline, PersonRelationshipInline, PersonAttachmentInline, DisputedFactInline]
    autocomplete_fields = ('birth_location', 'death_location')
    filter_horizontal = ('tags', 'timelines')
    actions = ['clone_to_my_collection']

    fieldsets = (
        ('Basic Information', {
            'fields': (('name', 'gender', 'gender_custom'), 'is_private', 'disambiguation', 'image', 'image_attribution', 'image_source_url', 'image_license', 'link', 'wikipedia_url', 'description', 'tags', 'timelines')
        }),
        ('Birth', {
            'fields': (
                ('birth_date', 'birth_date_precision', 'birth_date_granularity'),
                'birth_location'
            )
        }),
        ('Death', {
            'fields': (
                ('death_date', 'death_date_precision', 'death_date_granularity'),
                'death_location',
                'burial_location'
            )
        }),
        ('Research Flag', {
            'fields': ('needs_research',)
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
    inlines = [EventParticipantInline, SourcedNoteInline, EntityCitationInline, ResearchQuestionInline, EventImageInline, EventAttachmentInline, StoryEventInline, DisputedFactInline]
    
    def get_list_display(self, request):
        view = request.GET.get('view')
        base = ['title', 'owner_display']
        if view == 'rels':
            return base + ['display_people', 'display_timelines', 'location', 'is_private', 'clone_link']
        elif view == 'research':
            return base + ['needs_research', 'is_private', 'clone_link']
        return ['title', 'owner_display', 'needs_research', 'is_private', 'start_date', 'end_date', 'location', 'clone_link']

    @admin.display(description='People')
    def display_people(self, obj):
        return ", ".join([p.name for p in obj.people.all()])

    @admin.display(description='Timelines')
    def display_timelines(self, obj):
        return ", ".join([t.name for t in obj.timelines.all()])

    list_filter = (ViewModeFilter, DiscoveryFilter, 'owner', 'is_private', 'needs_research', 'timelines', 'people', 'location', 'start_date', 'tags')
    search_fields = ('title', 'description', 'people__name', 'people__birth_location__aliases__name', 'people__death_location__aliases__name', 'timelines__name', 'owner__username', 'location__aliases__name', 'end_location__aliases__name')
    autocomplete_fields = ('parent', 'location', 'end_location', 'timelines')
    filter_horizontal = ('tags',)
    actions = ['clone_to_my_collection']

    fieldsets = (
        ('Core Event details', {
            'fields': ('title', 'is_private', 'image', 'link', 'wikipedia_url', 'description', 'tags')
        }),
        ('Start Date', {
            'fields': (
                ('start_date', 'start_date_precision', 'start_date_granularity'),
                ('start_time', 'day_order'),
            )
        }),
        ('End Date', {
            'fields': (
                ('end_date', 'end_date_precision', 'end_date_granularity'),
                'end_time',
            )
        }),
        ('Location', {
            'fields': ('location', 'end_location', 'is_approximate_route')
        }),
        ('Relationships', {
            'fields': ('parent', 'timelines')
        }),
        ('Advanced Options', {
            'classes': ('collapse',),
            'fields': ('is_era_band',)
        }),
        ('Research Flag', {
            'fields': ('needs_research',)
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
    inlines = [SourcedNoteInline, ResearchQuestionInline, StoryStepInline]
    fieldsets = (
        ('Story Details', {
            'fields': ('title', 'subtitle', 'timeline', 'description', 'cover_image', 'conclusion', 'color', 'is_private', 'tags')
        }),
        ('Research Flag', {
            'fields': ('needs_research',)
        }),
    )

@admin.register(DisputedFact)
class DisputedFactAdmin(OwnedAdmin):
    list_display = ('field_name', 'claim_label', 'alternative_value', 'citation_detail', 'disputed_note', 'content_type', 'object_id', 'content_object', 'owner_display', 'is_resolved')
    list_filter = ('is_resolved', 'field_name', 'owner', 'content_type')
    search_fields = ('field_name', 'claim_label', 'alternative_value', 'citation_detail', 'notes', 'owner__username')
    autocomplete_fields = ('source',)
    actions = ['clone_to_my_collection']


@admin.register(EntityCitation)
class EntityCitationAdmin(admin.ModelAdmin):
    list_select_related = ('content_type', 'source')
    list_display = ('field_name', 'source', 'citation_detail', 'content_type', 'object_id', 'content_object', 'created_at')
    list_filter = ('field_name', 'content_type')
    search_fields = ('field_name', 'citation_detail', 'source__title')
    raw_id_fields = ('source',)
    readonly_fields = ('created_at',)


@admin.register(SourcedNote)
class SourcedNoteAdmin(OwnedAdmin):
    list_select_related = ('content_type', 'source', 'owner')
    list_display = ('label', 'note_type', 'dispute_group', 'is_private', 'date_context', 'content_type', 'object_id', 'content_object', 'source', 'citation_detail', 'owner_display')
    list_filter = ('note_type', 'is_private', 'content_type', 'owner')
    search_fields = ('label', 'dispute_group', 'text', 'citation_detail', 'date_context', 'source__title', 'owner__username')
    autocomplete_fields = ('source',)
    readonly_fields = ('owner', 'created_at', 'updated_at')
    actions = ['clone_to_my_collection']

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
    list_display = ('title', 'folder_path', 'timeline', 'map_type', 'map_date', 'default_opacity', 'is_private', 'owner')
    list_filter = ('folder_path', 'map_type', 'is_private', 'timeline')
    search_fields = ('title', 'folder_path', 'description')


@admin.register(MapAnnotation)
class MapAnnotationAdmin(OwnedAdmin):
    list_display = ('label', 'folder_path', 'kind', 'timeline', 'overlay', 'color', 'is_private', 'owner')
    list_filter = ('folder_path', 'kind', 'is_private', 'timeline', 'overlay')
    search_fields = ('label', 'folder_path', 'notes')
    filter_horizontal = ('people', 'map_overlays')


@admin.register(MergeAuditLog)
class MergeAuditLogAdmin(admin.ModelAdmin):
    list_display = ('entity_type', 'absorbed_label', 'survivor_label', 'merged_by', 'merged_at')
    list_filter = ('entity_type',)
    search_fields = ('survivor_label', 'absorbed_label')
    readonly_fields = (
        'entity_type',
        'survivor_id',
        'survivor_label',
        'absorbed_id',
        'absorbed_label',
        'snapshot_json',
        'summary',
        'merged_by',
        'merged_at',
    )

    def has_add_permission(self, request):
        return False


class StagedRecordInline(admin.TabularInline):
    model = StagedRecord
    extra = 0
    fields = ('passage', 'record_type', 'review_status', 'track_as_record', 'is_inferred', 'matched_entity_id', 'citation_detail')
    readonly_fields = ('record_type', 'is_inferred')


@admin.register(IngestionBatch)
class IngestionBatchAdmin(admin.ModelAdmin):
    list_select_related = ('source', 'timeline', 'owner')
    list_display = ('title', 'theme', 'status', 'timeline', 'source', 'owner', 'created_at', 'updated_at')
    list_filter = ('status', 'timeline', 'owner')
    search_fields = ('title', 'theme', 'owner__username', 'source__title', 'timeline__name')
    inlines = [StagedRecordInline]


@admin.register(StagedPassage)
class StagedPassageAdmin(admin.ModelAdmin):
    list_select_related = ('batch', 'batch__owner')
    list_display = ('id', 'batch', 'passage_id', 'order', 'page_range', 'relevance', 'included')
    list_filter = ('relevance', 'included')
    search_fields = ('batch__title', 'passage_id', 'quote', 'passage_summary', 'citation_detail')


@admin.register(StagedRecord)
class StagedRecordAdmin(admin.ModelAdmin):
    list_select_related = ('batch', 'passage', 'batch__owner')
    list_display = ('id', 'batch', 'passage', 'record_type', 'review_status', 'track_as_record', 'is_inferred', 'matched_entity_id', 'citation_detail')
    list_filter = ('record_type', 'review_status', 'track_as_record', 'is_inferred')
    search_fields = ('batch__title', 'verbatim_quote', 'citation_detail', 'reviewer_notes')
