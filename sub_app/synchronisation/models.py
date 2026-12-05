from django.db import models


class SyncState(models.Model):
    source = models.CharField(max_length=100, unique=True)
    revision = models.PositiveBigIntegerField(default=0)
    snapshot = models.JSONField(default=dict)
    pending = models.JSONField(default=dict)
    digest = models.CharField(max_length=64, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
