"""Compatibility tier: compatibility/* checks.

Importing this package registers the checks of its modules. The tier is report
only.
"""

from nipoppy_pipeline_tools.tiers.compatibility import checks  # noqa: F401

# Set to True once every catalog id of this tier is registered.
COMPLETE = True
