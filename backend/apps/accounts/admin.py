"""用户账户 Admin 配置。"""

from django.contrib import admin

from apps.accounts.models import UserProfile


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    """用户资料后台管理视图。"""

    list_display = ("id", "user", "nickname", "auto_tag_on_save", "created_at")
    search_fields = ("user__username", "nickname", "user__email")
    list_filter = ("auto_tag_on_save",)
