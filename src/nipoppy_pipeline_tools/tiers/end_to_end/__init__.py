"""End-to-end tier: end-to-end/* checks.

Importing this package registers the checks of its modules.
"""

from nipoppy_pipeline_tools.tiers.end_to_end import checks  # noqa: F401

# Set to True once every catalog id of this tier is registered.
COMPLETE = True
