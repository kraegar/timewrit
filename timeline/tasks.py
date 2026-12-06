from background_task import background
from django.contrib.auth import get_user_model
from django.db import transaction


@transaction.atomic
def run_full_deep_copy(timeline_id, user_id):
    """
    Synchronously deep-copies a Timeline, its Events, related Stories,
    M2M relations (people, tags, citations, attachments),
    and additional images inside a single atomic transaction.
    """
    from django.contrib.contenttypes.models import ContentType
    from timeline.models import EntityCitation, EventParticipant, MapAnnotation, MapOverlay, Story, StoryEvent, Timeline, TimelineEvent

    User = get_user_model()
    try:
        user = User.objects.get(pk=user_id)
        original_timeline = Timeline.objects.get(pk=timeline_id)
    except (User.DoesNotExist, Timeline.DoesNotExist):
        return None

    # 1. Copy the timeline itself (never inherit is_default on a clone)
    new_timeline = Timeline.objects.get(pk=timeline_id)
    new_timeline.pk = None
    new_timeline.owner = user
    new_timeline.cloned_from = original_timeline
    new_timeline.is_default = False
    new_timeline.needs_research = False
    new_timeline.name = f"{original_timeline.name} (Copy)"
    new_timeline.save()

    # Pre-collect stories to clone them only once per timeline
    events_to_copy = list(
        TimelineEvent.objects.filter(timelines__id=timeline_id).prefetch_related(
            'participants__person', 'participants__source', 'tags', 'citations', 'attachments', 'additional_images'
        )
    )
    story_map = {}  # old_story_id -> new_story

    for event in events_to_copy:
        for story_event in StoryEvent.objects.filter(event=event).select_related('story'):
            old_story = story_event.story
            if old_story.id not in story_map:
                new_story = Story.objects.get(pk=old_story.id)
                new_story.pk = None
                new_story.owner = user
                new_story.cloned_from = old_story
                new_story.timeline = new_timeline if old_story.timeline_id == timeline_id else None
                new_story.needs_research = False
                new_story.save()
                new_story.tags.set(old_story.tags.all())
                story_map[old_story.id] = new_story

    for old_story in Story.objects.filter(timeline=original_timeline):
        if old_story.id not in story_map:
            new_story = Story.objects.get(pk=old_story.id)
            new_story.pk = None
            new_story.owner = user
            new_story.cloned_from = old_story
            new_story.timeline = new_timeline
            new_story.needs_research = False
            new_story.save()
            new_story.tags.set(old_story.tags.all())
            story_map[old_story.id] = new_story

    # 2. Copy all events in this timeline
    event_ct = ContentType.objects.get_for_model(TimelineEvent)
    event_map = {}  # old_event_id -> new_event
    for original_event in events_to_copy:
        old_event_pk = original_event.pk
        participants_list = list(original_event.participants.all())
        tags_list = list(original_event.tags.all())
        citations_list = list(original_event.citations.all())
        attachments_list = list(original_event.attachments.all())
        additional_imgs = list(original_event.additional_images.all())

        new_event = TimelineEvent.objects.get(pk=old_event_pk)
        new_event.pk = None
        new_event.owner = user
        new_event.cloned_from = original_event
        new_event.needs_research = False
        new_event.save()
        event_map[old_event_pk] = new_event

        # Link to the NEW timeline ONLY
        new_event.timelines.set([new_timeline])

        # Copy M2M relationships & citations
        if participants_list:
            EventParticipant.objects.bulk_create([
                EventParticipant(
                    event=new_event,
                    person_id=ep.person_id,
                    role=ep.role,
                    source_id=ep.source_id,
                )
                for ep in participants_list
            ])
        if tags_list:
            new_event.tags.set(tags_list)
        if citations_list:
            EntityCitation.objects.bulk_create([
                EntityCitation(
                    content_type=event_ct,
                    object_id=new_event.pk,
                    field_name=cit.field_name,
                    source_id=cit.source_id,
                    citation_detail=cit.citation_detail,
                )
                for cit in citations_list
            ])
        if attachments_list:
            new_event.attachments.set(attachments_list)

        # Copy additional images if they exist
        for img in additional_imgs:
            img.pk = None
            img.event = new_event
            img.save()

    overlay_map = {}  # old_overlay_id -> new_overlay
    for orig_overlay in MapOverlay.objects.filter(timeline=original_timeline):
        orig_ov_pk = orig_overlay.pk
        new_ov = MapOverlay.objects.get(pk=orig_ov_pk)
        new_ov.pk = None
        new_ov.timeline = new_timeline
        new_ov.owner = user
        new_ov.save()
        overlay_map[orig_ov_pk] = new_ov

    # Reconstruct Story steps (including narrative-only stops & pinned MapOverlays)
    for old_story_id, new_story in story_map.items():
        for old_se in StoryEvent.objects.filter(story_id=old_story_id).order_by('sequence', 'id'):
            if old_se.event_id and old_se.event_id not in event_map:
                continue
            StoryEvent.objects.create(
                story=new_story,
                event=event_map.get(old_se.event_id) if old_se.event_id else None,
                sequence=old_se.sequence,
                heading=old_se.heading,
                narrative=old_se.narrative,
                replace_event_description=old_se.replace_event_description,
                image=old_se.image,
                image_caption=old_se.image_caption,
                map_overlay=overlay_map.get(old_se.map_overlay_id) if old_se.map_overlay_id else None,
                map_zoom=old_se.map_zoom,
            )

    for orig_ann in MapAnnotation.objects.filter(timeline=original_timeline).prefetch_related('people'):
        orig_people = list(orig_ann.people.all())
        new_ann = MapAnnotation.objects.get(pk=orig_ann.pk)
        new_ann.pk = None
        new_ann.timeline = new_timeline
        new_ann.overlay = overlay_map.get(orig_ann.overlay_id) if orig_ann.overlay_id else None
        new_ann.event = event_map.get(orig_ann.event_id, orig_ann.event) if orig_ann.event_id else None
        new_ann.owner = user
        new_ann.save()
        if orig_people:
            new_ann.people.set(orig_people)

    return new_timeline


@background(schedule=1)
def process_full_deep_copy(timeline_id, user_id):
    return run_full_deep_copy(timeline_id, user_id)
