from django.contrib import admin
from django.contrib.auth.admin import GroupAdmin, UserAdmin
from django.contrib.auth.models import Group, User
from django.db import connections, router, transaction

from .lifecycle_authorization import share_locked_first


def _lock_editor_users(editor_id, *, using, target_id=None):
    user_ids = {editor_id} if target_id is None else {editor_id, target_id}
    for user_id in sorted(user_ids):
        rows = User.objects.using(using).filter(pk=user_id)
        if user_id == target_id:
            rows.select_for_update().get()
        elif connections[using].vendor == "mysql":
            share_locked_first(rows)


class LockAuthorizationBeforeDelete:
    # Django admin saves the User or Group before writing its M2M grants.
    # Deletion's collector removes through rows first, so lock the parent
    # explicitly for both delete paths to use the same lock order.
    def delete_model(self, request, obj):
        using = router.db_for_write(self.model, instance=obj)
        with transaction.atomic(using=using):
            self.model._base_manager.using(using).select_for_update().get(pk=obj.pk)
            super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        with transaction.atomic(using=queryset.db):
            list(queryset.order_by("pk").select_for_update().values_list("pk", flat=True))
            super().delete_queryset(request, queryset)


admin.site.unregister(User)
admin.site.unregister(Group)


@admin.register(User)
class LifecycleUserAdmin(LockAuthorizationBeforeDelete, UserAdmin):
    def save_model(self, request, obj, form, change):
        # Admin logs reference the editor. Lock both Users before M2M changes,
        # in the same order as operations that consume their authority.
        using = router.db_for_write(self.model, instance=obj)
        _lock_editor_users(request.user.pk, using=using, target_id=obj.pk if change else None)
        super().save_model(request, obj, form, change)


@admin.register(Group)
class LifecycleGroupAdmin(LockAuthorizationBeforeDelete, GroupAdmin):
    def save_model(self, request, obj, form, change):
        # Keep the editor's audit FK on the User side of the User -> Group order.
        using = router.db_for_write(self.model, instance=obj)
        _lock_editor_users(request.user.pk, using=using)
        super().save_model(request, obj, form, change)
