from django.db.models import Q

from .models import (
    Attachment,
    DisputedFact,
    Location,
    MapAnnotation,
    MapOverlay,
    Person,
    ResearchQuestion,
    Source,
    SourcedNote,
    Story,
    StoryEvent,
    Timeline,
    TimelineCollaborator,
    TimelineEvent,
)


def is_global_researcher(user):
    """Superusers and members of the global 'Researchers' group have site-wide edit rights."""
    if not user or not user.is_authenticated:
        return False
    return bool(user.is_superuser or user.groups.filter(name='Researchers').exists())


def can_use_workspace_editor(user):
    """
    Returns True when a user is allowed to use inline editing endpoints:
    staff users, global Researchers, or anyone invited as an 'editor' on at least one timeline.
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_staff or is_global_researcher(user):
        return True
    if Timeline.objects.filter(owner=user).exists():
        return True
    return TimelineCollaborator.objects.filter(user=user, role='editor').exists()


def _build_timeline_graph():
    children_map = {}
    parent_map = {}
    for tl_id, parent_id in Timeline.objects.values_list('id', 'parent_id'):
        parent_map[tl_id] = parent_id
        if parent_id is not None:
            children_map.setdefault(parent_id, []).append(tl_id)
    return children_map, parent_map


def get_descendant_timeline_ids(root_ids):
    """Cycle-safe downward expansion of Timeline IDs across Timeline.parent."""
    seeds = {int(tid) for tid in (root_ids or []) if tid is not None}
    if not seeds:
        return set()
    children_map, _ = _build_timeline_graph()
    result = set()
    stack = list(seeds)
    while stack:
        curr = stack.pop()
        if curr in result:
            continue
        result.add(curr)
        for child_id in children_map.get(curr, ()):
            if child_id not in result:
                stack.append(child_id)
    return result


def get_ancestor_timeline_ids(timeline_ids):
    """Cycle-safe upward expansion of Timeline IDs across Timeline.parent."""
    seeds = {int(tid) for tid in (timeline_ids or []) if tid is not None}
    if not seeds:
        return set()
    _, parent_map = _build_timeline_graph()
    result = set()
    stack = list(seeds)
    while stack:
        curr = stack.pop()
        if curr in result:
            continue
        result.add(curr)
        pid = parent_map.get(curr)
        if pid is not None and pid not in result:
            stack.append(pid)
    return result


def get_editable_timeline_ids(user):
    """Returns all Timeline IDs that `user` may edit (direct ownership, editor collab, or child cascade)."""
    if not user or not user.is_authenticated:
        return set()
    if is_global_researcher(user):
        return set(Timeline.objects.values_list('id', flat=True))
    owned_ids = set(Timeline.objects.filter(owner=user).values_list('id', flat=True))
    collab_ids = set(
        TimelineCollaborator.objects.filter(user=user, role='editor').values_list('timeline_id', flat=True)
    )
    return get_descendant_timeline_ids(owned_ids | collab_ids)


def get_viewable_private_timeline_ids(user):
    """Returns all Timeline IDs whose private records `user` may view (owners, editors, viewers, and descendants)."""
    if not user or not user.is_authenticated:
        return set()
    if is_global_researcher(user):
        return set(Timeline.objects.values_list('id', flat=True))
    owned_ids = set(Timeline.objects.filter(owner=user).values_list('id', flat=True))
    collab_ids = set(TimelineCollaborator.objects.filter(user=user).values_list('timeline_id', flat=True))
    return get_descendant_timeline_ids(owned_ids | collab_ids)


def get_timeline_team_user_ids(timeline_ids):
    """
    Returns user IDs of owners and editor collaborators across `timeline_ids` and
    their ancestor parent timelines.
    """
    all_ids = get_ancestor_timeline_ids(timeline_ids)
    if not all_ids:
        return set()
    owners = {
        uid for uid in Timeline.objects.filter(id__in=all_ids, owner__isnull=False).values_list('owner_id', flat=True)
        if uid is not None
    }
    editors = {
        uid for uid in TimelineCollaborator.objects.filter(timeline_id__in=all_ids, role='editor').values_list('user_id', flat=True)
        if uid is not None
    }
    return owners | editors


def can_manage_timeline(user, timeline):
    """Only direct Timeline owners and superusers can manage collaborators or delete a timeline."""
    if not user or not user.is_authenticated or timeline is None:
        return False
    return bool(user.is_superuser or getattr(timeline, 'owner_id', None) == user.id)


def can_edit_timeline(user, timeline):
    if not user or not user.is_authenticated or timeline is None:
        return False
    if is_global_researcher(user) or getattr(timeline, 'owner_id', None) == user.id:
        return True
    return timeline.id in get_editable_timeline_ids(user)


def get_user_timeline_role(user, timeline):
    """Returns 'owner', 'editor', 'viewer', or None (resolving parent timeline inheritance)."""
    if not user or not user.is_authenticated or timeline is None:
        return None
    if user.is_superuser or getattr(timeline, 'owner_id', None) == user.id:
        return 'owner'
    ancestors = get_ancestor_timeline_ids([timeline.id])
    if Timeline.objects.filter(id__in=ancestors, owner=user).exists():
        return 'editor'
    roles = set(
        TimelineCollaborator.objects.filter(timeline_id__in=ancestors, user=user).values_list('role', flat=True)
    )
    if 'editor' in roles:
        return 'editor'
    if 'viewer' in roles:
        return 'viewer'
    return None


def _linked_timeline_ids_for_entity(obj, scoped_tl_ids):
    """Returns scoped Timeline IDs linked to a Person, Location, or Source."""
    if not scoped_tl_ids:
        return set()
    if isinstance(obj, Person):
        ev_tls = TimelineEvent.objects.filter(people=obj, timelines__id__in=scoped_tl_ids).values_list('timelines__id', flat=True)
        ann_tls = MapAnnotation.objects.filter(people=obj, timeline_id__in=scoped_tl_ids).values_list('timeline_id', flat=True)
        return {tid for tid in ev_tls if tid} | {tid for tid in ann_tls if tid}
    if isinstance(obj, Location):
        ev_tls = TimelineEvent.objects.filter(
            Q(location=obj) | Q(end_location=obj), timelines__id__in=scoped_tl_ids
        ).values_list('timelines__id', flat=True)
        ann_tls = MapAnnotation.objects.filter(location=obj, timeline_id__in=scoped_tl_ids).values_list('timeline_id', flat=True)
        return {tid for tid in ev_tls if tid} | {tid for tid in ann_tls if tid}
    if isinstance(obj, Source):
        ev_tls = TimelineEvent.objects.filter(
            Q(description_sources=obj)
            | Q(start_date_source=obj)
            | Q(end_date_source=obj)
            | Q(location_source=obj)
            | Q(end_location_source=obj)
            | Q(sourced_notes__source=obj),
            timelines__id__in=scoped_tl_ids,
        ).values_list('timelines__id', flat=True)
        ov_tls = MapOverlay.objects.filter(source=obj, timeline_id__in=scoped_tl_ids).values_list('timeline_id', flat=True)
        ann_tls = MapAnnotation.objects.filter(source=obj, timeline_id__in=scoped_tl_ids).values_list('timeline_id', flat=True)
        return {tid for tid in ev_tls if tid} | {tid for tid in ov_tls if tid} | {tid for tid in ann_tls if tid}
    return set()


def _story_editable_by_tl(story, editable_tl_ids):
    if not editable_tl_ids:
        return False
    if story.timeline_id and story.timeline_id in editable_tl_ids:
        return True
    linked_tls = {
        tid for tid in StoryEvent.objects.filter(
            story=story, event__timelines__id__in=editable_tl_ids
        ).values_list('event__timelines__id', flat=True)
        if tid
    }
    if not linked_tls:
        return False
    owner_id = getattr(story, 'owner_id', None)
    return owner_id is None or owner_id in get_timeline_team_user_ids(linked_tls)


def can_edit_entity(user, obj=None):
    """Authoritative edit permission check combining ownership, global Researchers, and TimelineCollaborator."""
    if not user or not user.is_authenticated:
        return False
    if obj is None:
        return can_use_workspace_editor(user)
    if is_global_researcher(user):
        return True
    if getattr(obj, 'owner_id', None) == user.id:
        return True

    editable_tl_ids = get_editable_timeline_ids(user)
    if not editable_tl_ids:
        return False

    if isinstance(obj, Timeline):
        return obj.id in editable_tl_ids
    if isinstance(obj, MapOverlay):
        return bool(obj.timeline_id and obj.timeline_id in editable_tl_ids)
    if isinstance(obj, MapAnnotation):
        return bool(
            (obj.timeline_id and obj.timeline_id in editable_tl_ids)
            or (obj.overlay_id and obj.overlay and obj.overlay.timeline_id in editable_tl_ids)
        )
    if isinstance(obj, TimelineEvent):
        return obj.timelines.filter(id__in=editable_tl_ids).exists()
    if isinstance(obj, Story):
        return _story_editable_by_tl(obj, editable_tl_ids)
    if isinstance(obj, (Person, Location, Source)):
        linked_tl_ids = _linked_timeline_ids_for_entity(obj, editable_tl_ids)
        if not linked_tl_ids:
            return False
        owner_id = getattr(obj, 'owner_id', None)
        return owner_id is None or owner_id in get_timeline_team_user_ids(linked_tl_ids)
    if isinstance(obj, (DisputedFact, ResearchQuestion, SourcedNote)):
        target = getattr(obj, 'content_object', None)
        return bool(target and can_edit_entity(user, target))
    if isinstance(obj, Attachment):
        if obj.events.filter(timelines__id__in=editable_tl_ids).exists():
            return True
        if any(can_edit_entity(user, p) for p in obj.people.all()):
            return True
        if any(can_edit_entity(user, loc) for loc in obj.locations.all()):
            return True
        if any(can_edit_entity(user, s) for s in obj.sources.all()):
            return True
        return False
    return False


def can_delete_entity(user, obj):
    """
    Deletion is stricter than editing for shared resources:
    - Only owner/superuser can delete a Timeline.
    - Only owner/superuser/global Researchers can delete shared Person/Location/Source nodes.
    """
    if not user or not user.is_authenticated or obj is None:
        return False
    if isinstance(obj, Timeline):
        return can_manage_timeline(user, obj)
    if isinstance(obj, (Person, Location, Source)):
        return is_global_researcher(user) or getattr(obj, 'owner_id', None) == user.id
    return can_edit_entity(user, obj)


def can_view_private_record(obj, user):
    """Checks whether `user` may view a private record via ownership, global role, or timeline collaboration."""
    if obj is None:
        return False
    if not getattr(obj, 'is_private', False):
        return True
    if not user or not user.is_authenticated:
        return False
    if is_global_researcher(user) or getattr(obj, 'owner_id', None) == user.id:
        return True

    view_tl_ids = get_viewable_private_timeline_ids(user)
    if not view_tl_ids:
        return False

    if isinstance(obj, Timeline):
        return obj.id in view_tl_ids
    if isinstance(obj, MapOverlay):
        if not (obj.timeline_id and obj.timeline_id in view_tl_ids):
            return False
        owner_id = getattr(obj, 'owner_id', None)
        return owner_id is None or owner_id in get_timeline_team_user_ids([obj.timeline_id])
    if isinstance(obj, MapAnnotation):
        cand_tls = set()
        if obj.timeline_id and obj.timeline_id in view_tl_ids:
            cand_tls.add(obj.timeline_id)
        if obj.overlay_id and obj.overlay and obj.overlay.timeline_id in view_tl_ids:
            cand_tls.add(obj.overlay.timeline_id)
        if not cand_tls:
            return False
        owner_id = getattr(obj, 'owner_id', None)
        return owner_id is None or owner_id in get_timeline_team_user_ids(cand_tls)
    if isinstance(obj, TimelineEvent):
        ev_tls = {tid for tid in obj.timelines.filter(id__in=view_tl_ids).values_list('id', flat=True) if tid}
        if not ev_tls:
            return False
        owner_id = getattr(obj, 'owner_id', None)
        return owner_id is None or owner_id in get_timeline_team_user_ids(ev_tls)
    if isinstance(obj, Story):
        cand_tls = set()
        if obj.timeline_id and obj.timeline_id in view_tl_ids:
            cand_tls.add(obj.timeline_id)
        cand_tls.update(
            tid for tid in StoryEvent.objects.filter(
                story=obj, event__timelines__id__in=view_tl_ids
            ).values_list('event__timelines__id', flat=True)
            if tid
        )
        if not cand_tls:
            return False
        owner_id = getattr(obj, 'owner_id', None)
        return owner_id is None or owner_id in get_timeline_team_user_ids(cand_tls)
    if isinstance(obj, (Person, Location, Source)):
        linked_tl_ids = _linked_timeline_ids_for_entity(obj, view_tl_ids)
        if not linked_tl_ids:
            return False
        owner_id = getattr(obj, 'owner_id', None)
        return owner_id is None or owner_id in get_timeline_team_user_ids(linked_tl_ids)
    return False
