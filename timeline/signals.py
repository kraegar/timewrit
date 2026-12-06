import io
import logging
import os

from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import InMemoryUploadedFile, UploadedFile
from django.db.models.signals import post_delete, pre_save
from django.dispatch import receiver
from PIL import Image, ImageOps

from .models import (
    Attachment,
    DisputedFact,
    EntityCitation,
    EventImage,
    HelpImage,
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
    TimelineEvent,
)

logger = logging.getLogger(__name__)

MAX_IMAGE_DIMENSION = 1600
JPEG_QUALITY = 85
MAX_MAP_OVERLAY_DIMENSION = 4096
MAP_OVERLAY_QUALITY = 88

IMAGE_MODELS = (TimelineEvent, Person, Location, EventImage, HelpImage, MapOverlay, MapAnnotation, Story, StoryEvent)
FILE_MODELS = (
    (TimelineEvent, 'image'),
    (Person, 'image'),
    (Location, 'image'),
    (EventImage, 'image'),
    (HelpImage, 'image'),
    (MapOverlay, 'image'),
    (MapAnnotation, 'image'),
    (Story, 'cover_image'),
    (StoryEvent, 'image'),
    (Attachment, 'file'),
)
PROVENANCE_PARENT_MODELS = (TimelineEvent, Person, Location, Source, Timeline)
PROVENANCE_MODELS = (EntityCitation, SourcedNote, DisputedFact, ResearchQuestion)


def _is_file_referenced_elsewhere(model_cls, field_name, file_name, exclude_pk=None):
    """
    Returns True if any other row in the same model (or across shared image models
    like TimelineEvent/EventImage) still references this storage path.
    Prevents deleting shared files used by cloned records.
    """
    if not file_name:
        return True
    qs = model_cls.objects.filter(**{field_name: file_name})
    if exclude_pk is not None:
        qs = qs.exclude(pk=exclude_pk)
    return qs.exists()


def _safe_delete_storage_file(storage, file_name):
    if not file_name:
        return
    try:
        storage.delete(file_name)
    except Exception as exc:
        logger.warning("Failed to delete orphaned media file %s: %s", file_name, exc)


def _optimize_uploaded_image(field_file, max_dim=MAX_IMAGE_DIMENSION, quality=JPEG_QUALITY):
    """
    Resizes newly uploaded images that exceed max_dim
    and strips unnecessary metadata while preserving orientation.
    """
    if not field_file or not isinstance(getattr(field_file, 'file', None), UploadedFile):
        return

    try:
        field_file.file.seek(0)
        img = Image.open(field_file.file)
        img = ImageOps.exif_transpose(img)

        orig_format = (img.format or '').upper()
        if orig_format == 'GIF':
            # Leave GIFs (potentially animated) untouched
            field_file.file.seek(0)
            return

        w, h = img.size
        needs_resize = max(w, h) > max_dim
        if not needs_resize:
            field_file.file.seek(0)
            return

        img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)

        buf = io.BytesIO()
        ext = os.path.splitext(field_file.name)[1].lower()
        if orig_format == 'PNG' or ext == '.png':
            img.save(buf, format='PNG', optimize=True)
            content_type = 'image/png'
        elif orig_format == 'WEBP' or ext == '.webp':
            img.save(buf, format='WEBP', quality=quality)
            content_type = 'image/webp'
        else:
            if img.mode in ('RGBA', 'P'):
                img = img.convert('RGB')
            img.save(buf, format='JPEG', quality=quality, optimize=True)
            content_type = 'image/jpeg'

        buf.seek(0)
        new_file = InMemoryUploadedFile(
            file=buf,
            field_name=field_file.field.name,
            name=os.path.basename(field_file.name),
            content_type=content_type,
            size=buf.getbuffer().nbytes,
            charset=None,
        )
        field_file.file = new_file
    except Exception as exc:
        logger.warning("Image optimization skipped for %s: %s", getattr(field_file, 'name', ''), exc)
        try:
            field_file.file.seek(0)
        except Exception:
            pass


def _handle_pre_save(sender, instance, field_name):
    # 1. Optimize newly uploaded image if oversized
    if field_name in ('image', 'cover_image'):
        field_val = getattr(instance, field_name, None)
        if field_val and not getattr(field_val, '_committed', True):
            max_dim = MAX_MAP_OVERLAY_DIMENSION if sender is MapOverlay else MAX_IMAGE_DIMENSION
            quality = MAP_OVERLAY_QUALITY if sender is MapOverlay else JPEG_QUALITY
            _optimize_uploaded_image(field_val, max_dim=max_dim, quality=quality)

    # 2. If updating an existing row and replacing/clearing the file, clean up old orphan
    if not instance.pk:
        return
    try:
        old_obj = sender.objects.get(pk=instance.pk)
    except sender.DoesNotExist:
        return

    old_file = getattr(old_obj, field_name, None)
    new_file = getattr(instance, field_name, None)
    old_name = old_file.name if old_file else ''
    new_name = new_file.name if new_file else ''

    if old_name and old_name != new_name:
        if not _is_file_referenced_elsewhere(sender, field_name, old_name, exclude_pk=instance.pk):
            _safe_delete_storage_file(old_file.storage, old_name)


def _handle_post_delete(sender, instance, field_name):
    old_file = getattr(instance, field_name, None)
    old_name = old_file.name if old_file else ''
    if old_name and not _is_file_referenced_elsewhere(sender, field_name, old_name):
        _safe_delete_storage_file(old_file.storage, old_name)


def register_media_signals():
    for model_cls, field_name in FILE_MODELS:
        def _make_pre(m, f):
            def _cb(sender, instance, **kwargs):
                _handle_pre_save(m, instance, f)
            return _cb

        def _make_post(m, f):
            def _cb(sender, instance, **kwargs):
                _handle_post_delete(m, instance, f)
            return _cb

        pre_save.connect(
            _make_pre(model_cls, field_name),
            sender=model_cls,
            dispatch_uid=f'tw_pre_save_{model_cls.__name__}_{field_name}',
            weak=False,
        )
        post_delete.connect(
            _make_post(model_cls, field_name),
            sender=model_cls,
            dispatch_uid=f'tw_post_delete_{model_cls.__name__}_{field_name}',
            weak=False,
        )


def _handle_provenance_post_delete(sender, instance, **kwargs):
    if instance.pk is None:
        return
    content_type = ContentType.objects.get_for_model(sender)
    for provenance_model in PROVENANCE_MODELS:
        provenance_model.objects.filter(
            content_type=content_type,
            object_id=instance.pk,
        ).delete()


def register_provenance_signals():
    for model_cls in PROVENANCE_PARENT_MODELS:
        post_delete.connect(
            _handle_provenance_post_delete,
            sender=model_cls,
            dispatch_uid=f'tw_provenance_post_delete_{model_cls.__name__}',
            weak=False,
        )
