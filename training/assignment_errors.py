"""Classify MySQL uniqueness errors without exposing SQL to clients."""

import re

from django.db import IntegrityError

from .models import TrainingAssignment


def is_mysql_unique_constraint_conflict(error, model, constraint):
    if (
        not isinstance(error, IntegrityError)
        or len(error.args) < 2
        or error.args[0] != 1062
        or not isinstance(error.args[1], str)
    ):
        return False

    # MySQL reports the key after the duplicate value. Match the whole quoted
    # key at the end, including the expected table if MySQL supplies one.
    match = re.search(r"\bfor key (['`])([^'`]+)\1\Z", error.args[1])
    return bool(match and match.group(2) in {constraint, f"{model._meta.db_table}.{constraint}"})


def is_duplicate_assignment(error):
    return is_mysql_unique_constraint_conflict(error, TrainingAssignment, "unique_employee_version")
