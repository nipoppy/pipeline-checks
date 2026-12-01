"""Publication tier: publication/* checks, run right before the upload.

Importing this package registers the checks of its modules.
"""

from nipoppy_pipeline_tools.tiers.publication import checks  # noqa: F401

# Set to True once every catalog id of this tier is registered.
COMPLETE = True
