from django.db import models
from django.core.validators import MinValueValidator, MaxValueValidator
from django.utils import timezone


class Provider(models.Model):
    name = models.CharField(max_length=256)
    kind = models.CharField(default="legacy", max_length=16)
    url = models.URLField()
    retry_after = models.DateTimeField(null=True)
    secret_ref = models.CharField(blank=True, max_length=64)

    def __str__(self):
        return self.name


class FrameTV(models.Model):
    name = models.CharField(max_length=256)
    ip_address = models.GenericIPAddressField(protocol="IPv4", null=True)
    api_service = models.ForeignKey(Provider, on_delete=models.PROTECT, related_name="tvs")
    topics = models.TextField(help_text="Comma-separated subjects, such as mountains, forests",
                              blank=True, null=True)
    matte_options = models.CharField(max_length=256, blank=True)
    collections = models.JSONField(default=list, blank=True)

    def __str__(self):
        return self.name


class PhotoModel(models.Model):
    name = models.CharField(max_length=256)
    downloaded_at = models.DateTimeField(default=timezone.now)
    url = models.URLField(max_length=2048)
    tv = models.ForeignKey(FrameTV, on_delete=models.CASCADE, related_name="photos")
    source_id = models.CharField(max_length=64, blank=True)
    creator = models.TextField(blank=True)
    license = models.CharField(max_length=64, blank=True)
    remote_id = models.CharField(max_length=128, blank=True)
    remote_date = models.CharField(max_length=64, blank=True)
    remote_device = models.CharField(max_length=64, blank=True)
    preview = models.BinaryField(default=bytes, blank=True)
    present = models.BooleanField(default=False)
    current = models.BooleanField(default=False)

    class Meta:
        """Permit a single live catalog entry per TV and personal artwork ID."""

        constraints = [
            models.UniqueConstraint(fields=["tv", "remote_id"], condition=models.Q(present=True),
                                    name="one_live_artwork")
        ]

    image = models.FileField(upload_to="photos", blank=True)

    def __str__(self):
        return self.name


class Transfer(models.Model):
    tv = models.ForeignKey(FrameTV, on_delete=models.PROTECT, related_name="jobs")
    photo = models.OneToOneField(PhotoModel, on_delete=models.SET_NULL, null=True)
    action = models.CharField(max_length=16, default="send")
    target = models.ForeignKey(PhotoModel, null=True, on_delete=models.SET_NULL, related_name="actions")
    stage = models.CharField(max_length=24, default="queued")
    active = models.BooleanField(default=True)
    scheduled = models.BooleanField(default=False)
    retry_at = models.DateTimeField(null=True)
    device_key = models.CharField(max_length=64, blank=True)
    upload_date = models.CharField(max_length=32, blank=True)
    pruned = models.BooleanField(default=False)
    attempts = models.PositiveIntegerField(default=0)
    lease_until = models.DateTimeField(null=True)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    error = models.CharField(max_length=256, blank=True)
    content_id = models.CharField(max_length=128, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tv"], condition=models.Q(active=True),
                                    name="one_active_transfer_per_tv")
        ]


class Rotation(models.Model):
    """Store opt-in automation and capacity limits for a single TV."""

    tv = models.OneToOneField(FrameTV, on_delete=models.CASCADE, related_name="rotation")
    enabled = models.BooleanField(default=False, verbose_name="Enable automatic rotation")
    minutes = models.PositiveIntegerField(default=60, validators=[
        MinValueValidator(5), MaxValueValidator(10080)
    ], verbose_name="Interval in minutes (5–10080)")
    next_run = models.DateTimeField(null=True, db_index=True)
    limit = models.PositiveIntegerField(default=50, validators=[
        MinValueValidator(2), MaxValueValidator(1000)
    ], verbose_name="TV photo limit (2–1000)")
    prune = models.BooleanField(default=False, verbose_name="Allow removal of older verified FrameSurfer uploads")
    count = models.PositiveIntegerField(null=True)
    warning = models.CharField(max_length=256, blank=True)
