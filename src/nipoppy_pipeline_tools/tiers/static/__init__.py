"""Static tier: static/nipoppy/*, static/convention/* and static/safety/* checks.

Importing this package registers the checks of its modules.
"""

from nipoppy_pipeline_tools.tiers.static import (  # noqa: F401
    checks_convention,
    checks_nipoppy,
    checks_safety,
)

# Set to True once every catalog id of this tier is registered.
COMPLETE = True
