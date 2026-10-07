"""Bounded operational metadata; never document contents or identifying URLs."""
import uuid

from django.db import models
from django.utils import timezone


class Detail(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    recorded_on = models.DateField(default=timezone.localdate, db_index=True)
    created_at = models.DateTimeField(default=timezone.now)
    shop_id = models.PositiveBigIntegerField(default=0)

    class Meta:
        abstract = True


class PageView(Detail):
    route = models.CharField(max_length=100)
    audience = models.CharField(max_length=12)
    browser_digest = models.CharField(max_length=64, blank=True)
    confirmed = models.BooleanField(default=False)

    class Meta:
        indexes = [models.Index(fields=['recorded_on', 'audience', 'shop_id']),
                   models.Index(fields=['browser_digest', 'recorded_on'])]


class UploadAttempt(Detail):
    session_digest = models.CharField(max_length=64, blank=True)
    batch_uuid = models.UUIDField(null=True, blank=True)
    mode = models.CharField(max_length=12)
    outcome = models.CharField(max_length=12)
    file_count = models.PositiveSmallIntegerField(default=0)
    bytes = models.PositiveBigIntegerField(default=0)
    preparation_ms = models.FloatField(null=True, blank=True)
    upload_ms = models.FloatField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=['recorded_on', 'shop_id', 'outcome'])]


class FileProcessingSample(Detail):
    attempt_id = models.UUIDField()
    job_uuid = models.UUIDField()
    file_type = models.CharField(max_length=8)
    outcome = models.CharField(max_length=12)
    preparation_ms = models.FloatField()
    conversion_ms = models.FloatField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=['recorded_on', 'shop_id', 'outcome'])]


class DailySummary(models.Model):
    day = models.DateField(db_index=True)
    kind = models.CharField(max_length=8)
    route = models.CharField(max_length=100, blank=True)
    audience = models.CharField(max_length=12, blank=True)
    shop_id = models.PositiveBigIntegerField(default=0)
    mode = models.CharField(max_length=12, blank=True)
    outcome = models.CharField(max_length=12, blank=True)
    stage = models.CharField(max_length=16, blank=True)
    views = models.PositiveBigIntegerField(default=0)
    confirmed_views = models.PositiveBigIntegerField(default=0)
    count = models.PositiveBigIntegerField(default=0)
    total_ms = models.FloatField(default=0)
    min_ms = models.FloatField(null=True)
    max_ms = models.FloatField(null=True)
    bytes = models.PositiveBigIntegerField(default=0)
    file_count = models.PositiveBigIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=['day', 'kind', 'route', 'audience', 'shop_id', 'mode', 'outcome', 'stage'],
            name='analytics_daily_dimensions_unique')]


class CollectionState(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    started_at = models.DateTimeField(default=timezone.now)
    detail_since = models.DateTimeField(default=timezone.now)
    summary_since = models.DateTimeField(default=timezone.now)
    measured_bytes = models.PositiveBigIntegerField(default=0)
    status = models.CharField(max_length=16, default='collecting')
    last_checked_at = models.DateTimeField(null=True)
    last_gap_at = models.DateTimeField(null=True)
