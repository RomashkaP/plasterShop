import uuid

from django.db import models


class PendingRegistration(models.Model):
    class Delivery(models.TextChoices):
        SENDING = 'sending'
        SENT = 'sent'
        FAILED = 'failed'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField()
    username = models.CharField(max_length=50)
    first_name = models.CharField(max_length=35)
    last_name = models.CharField(max_length=35)
    password_hash = models.CharField(max_length=128)
    code_digest = models.CharField(max_length=64)
    delivery = models.CharField(max_length=7, choices=Delivery, default=Delivery.SENDING)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    sends = models.PositiveSmallIntegerField(default=0)


class RegistrationEvent(models.Model):
    kind = models.CharField(max_length=8)
    email_key = models.CharField(max_length=64, db_index=True)
    source_key = models.CharField(max_length=64, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
