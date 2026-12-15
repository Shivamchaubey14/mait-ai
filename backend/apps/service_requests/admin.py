from django.contrib import admin

from .models import AIServiceRequest, PushDevice


@admin.register(AIServiceRequest)
class AIServiceRequestAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "member",
        "mpp",
        "mait",
        "reason",
        "priority",
        "status",
        "source",
        "external_ref",
        "created_at",
    )
    list_filter = ("status", "reason", "priority", "source")
    search_fields = (
        "member__member_code",
        "member__member_name",
        "mpp__mpp_code",
        "mait__name",
        "external_ref",
        "caller_mobile",
    )
    raw_id_fields = ("member", "mpp", "mait", "ai_event")
    readonly_fields = ("created_at", "updated_at", "acknowledged_at", "completed_at")
    date_hierarchy = "created_at"


@admin.register(PushDevice)
class PushDeviceAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "platform", "is_active", "last_seen_at")
    list_filter = ("platform", "is_active")
    search_fields = ("user__username", "user__mobile_no", "token")
    raw_id_fields = ("user",)
    readonly_fields = ("created_at", "updated_at", "last_seen_at")
