"""Serialize prerequisite graph writes and protect assignment boundaries."""

from collections import defaultdict

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import OperationalError, connections, router, transaction
from django.db.transaction import TransactionManagementError
from django.utils.translation import gettext as _

from accounts.lifecycle_authorization import require_lifecycle_permission
from accounts.website_access import website_account_is_eligible
from audit.services import record_event
from organization.development_models import TrainingPrerequisite

from .models import RoleTrainingRequirement, Training, TrainingAssignment, TrainingVersion


CONFIGURE_PATHS = "organization.configure_learning_paths"


def lock_prerequisite_catalog(training_id, *, using):
    # Version-based writers and course authoring may approach the catalog from
    # different directions. Abort on a conflicting lock instead of waiting.
    try:
        return Training.objects.using(using).select_for_update(nowait=True).get(pk=training_id)
    except OperationalError as error:
        if error.args and error.args[0] == 3572:  # MySQL ER_LOCK_NOWAIT
            raise ValidationError(_("This training is being updated. Reload and try again.")) from None
        raise


def _active_edges(training_id, using, *, locked):
    queryset = TrainingPrerequisite.objects.using(using).filter(training_id=training_id, is_active=True)
    if locked:
        if not connections[using].in_atomic_block:
            raise TransactionManagementError("Prerequisite locking requires a transaction.")
        # The caller holds the target catalog row. Current reads also work
        # after waiting in a transaction with an older consistent snapshot.
        queryset = queryset.select_for_update()
    return queryset


def require_assignment_prerequisites(employee_id, training_id, *, using, locked=False):
    required = set(_active_edges(training_id, using, locked=locked).values_list("required_training_id", flat=True))
    if not required:
        return
    completed = set(TrainingAssignment.objects.using(using).filter(
        employee_id=employee_id,
        status=TrainingAssignment.Status.COMPLETED,
        completed_at__isnull=False,
        training_version__training_id__in=required,
    ).values_list("training_version__training_id", flat=True))
    if required - completed:
        raise ValidationError(_("This employee has not completed the required prerequisite training."))


def require_role_prerequisite_compatibility(training_id, *, using, locked=False):
    if _active_edges(training_id, using, locked=locked).exists():
        raise ValidationError(_(
            "Mandatory role training cannot use prerequisites until a company policy for this combination is approved."
        ))


def would_create_cycle(edges, training_id, required_training_id):
    requirements = defaultdict(set)
    for source, target in edges:
        requirements[source].add(target)
    visited = set()
    pending = [required_training_id]
    while pending:
        current = pending.pop()
        if current == training_id:
            return True
        if current not in visited:
            visited.add(current)
            pending.extend(requirements[current] - visited)
    return False


@transaction.atomic
def configure_prerequisite(actor, training_id, required_training_id, *, active=True):
    if not website_account_is_eligible(actor) or not actor.has_perm(CONFIGURE_PATHS):
        raise PermissionDenied
    using = router.db_for_write(Training)
    # Lock in primary-key order so two edits to different parts of the graph
    # cannot validate against each other's previous edges and introduce a cycle.
    catalog = {row.pk: row for row in Training.objects.using(using).order_by("pk").select_for_update()}
    training = catalog.get(training_id)
    required = catalog.get(required_training_id)
    if training is None or required is None:
        raise ValidationError(_("Choose existing training courses."))
    current = require_lifecycle_permission(actor, CONFIGURE_PATHS, using=using)
    if not website_account_is_eligible(current):
        raise PermissionDenied
    edges = TrainingPrerequisite.objects.using(using).select_for_update()
    item = edges.filter(training_id=training_id, required_training_id=required_training_id).first()
    if not active and item is None:
        raise ValidationError(_("Choose an existing prerequisite."))
    if active:
        if not training.is_active or not required.is_active or not required.versions.filter(status=TrainingVersion.Status.PUBLISHED).exists():
            raise ValidationError(_("Use an active course with a published version as the prerequisite."))
        if RoleTrainingRequirement.objects.using(using).filter(
            training_version__training_id=training_id, is_active=True,
        ).exists():
            raise ValidationError(_(
                "Mandatory role training cannot use prerequisites until a company policy for this combination is approved."
            ))
        active_edges = edges.filter(is_active=True).values_list("training_id", "required_training_id")
        if would_create_cycle(active_edges, training_id, required_training_id):
            raise ValidationError(_("This prerequisite would create a cycle."))
    if item is None:
        item = TrainingPrerequisite(training=training, required_training=required, configured_by=current)
        before = {}
    elif item.is_active == active:
        return item
    else:
        before = {"active": item.is_active}
    item.is_active = active
    item.save(using=using)
    record_event(current, "organization.trainingprerequisite.configured", item, before=before, after={
        "training_id": training_id, "required_training_id": required_training_id, "active": active,
    })
    return item
