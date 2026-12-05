from django.db import models


class SyncState(models.Model):
    source = models.CharField(max_length=100, unique=True)
    revision = models.PositiveBigIntegerField(default=0)
    snapshot = models.JSONField(default=dict)
    pending = models.JSONField(default=dict)
    digest = models.CharField(max_length=64, blank=True)
    updated_at = models.DateTimeField(auto_now=True)


class SyncMonitor(models.Model):
    source = models.CharField(max_length=100, unique=True)
    phase = models.CharField(max_length=20, default='idle')
    heartbeat = models.DateTimeField(auto_now=True)
    last_success = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    sent_changes = models.PositiveIntegerField(default=0)
    sent_deletes = models.PositiveIntegerField(default=0)
