from django.apps import AppConfig


class SyncFeedConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.sync_feed"
    label = "sync_feed"
    verbose_name = "Master-data sync feed"
