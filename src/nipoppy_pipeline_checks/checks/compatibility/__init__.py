"""Compatibility tier: compatibility/* checks.

Importing this package registers the checks of its modules. The tier is report
only.
"""

from nipoppy_pipeline_checks.checks.compatibility import (  # noqa: F401
    deprecated,
    nipoppy_warnings,
)

# Set to True once every catalog id of this tier is registered.
COMPLETE = True
