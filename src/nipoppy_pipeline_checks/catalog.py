"""Check ids, tiers and default severities.

Check ids are ``<category>/<name>``. In the static tier the category sets the
policy: ``nipoppy/*`` always blocks, ``convention/*`` severities can be changed in
``policy.yml``, and ``safety/*`` can only be bypassed by a reviewed exemption.
The ``nipoppy/*`` checks wrap Nipoppy's own bundle validation rather than
reimplementing it.

Every check registers under an id from ``CHECK_CATALOG`` and reports findings at
the severity given here. Once a tier module sets ``COMPLETE = True``, the tests
require every catalog id of that tier to be registered.
"""

from nipoppy_pipeline_checks.findings import Severity, Tier

E, W, INFO = Severity.ERROR, Severity.WARNING, Severity.INFO
STATIC, SIMULATION, END_TO_END, PUBLICATION, COMPATIBILITY = (
    Tier.STATIC,
    Tier.SIMULATION,
    Tier.END_TO_END,
    Tier.PUBLICATION,
    Tier.COMPATIBILITY,
)

CHECK_CATALOG: dict[str, tuple[Tier, Severity, str]] = {
    # Nipoppy's own bundle validation
    "nipoppy/config": (STATIC, E, "config.json is valid; SCHEMA_VERSION is set"),
    "nipoppy/descriptor": (STATIC, E, "Descriptors pass bosh validate, no [[...]]"),
    "nipoppy/invocation": (STATIC, E, "Invocations are valid for their descriptor"),
    "nipoppy/step-files": (STATIC, E, "hpc, tracker and PyBIDS ignore files parse"),
    "nipoppy/bundle-layout": (STATIC, E, "Referenced files in bundle, no subdirs"),
    # Conventions
    "convention/legacy-placeholders": (STATIC, W, "No legacy container placeholders"),
    "convention/command-start": (STATIC, W, "Command line starts with executable"),
    "convention/no-default-values": (STATIC, W, "No default-value on inputs"),
    "convention/no-custom-nipoppy": (STATIC, W, "No custom.nipoppy in descriptors"),
    "convention/no-bind-flag": (STATIC, W, "No --bind in config.json"),
    "convention/update-status": (STATIC, W, "Bidsification: one UPDATE_STATUS step"),
    "convention/script-exists": (STATIC, W, "Extraction script_path exists"),
    "convention/unreferenced-files": (STATIC, W, "No files config.json doesn't use"),
    # Safety
    "safety/image-registry": (STATIC, E, "Images in config/descriptors allowlisted"),
    "safety/shell-characters": (STATIC, E, "No shell metacharacters in commands"),
    "safety/mount-paths": (STATIC, E, "Binds and env vars use Nipoppy/variable roots"),
    # Simulation
    "simulation/nipoppy-placeholders": (SIMULATION, E, "No [[NIPOPPY_*]] left"),
    "simulation/variables": (SIMULATION, E, "No [[VARIABLE]] left in invocations"),
    "simulation/runs": (SIMULATION, E, "Every step simulates without error"),
    "simulation/image-digest": (SIMULATION, E, "Image tag resolves to a digest"),
    "simulation/command-diff": (SIMULATION, INFO, "Command line and diff to reference"),
    # End-to-end
    "end-to-end/simulate-all": (END_TO_END, E, "Full-dataset --simulate exits 0"),
    "end-to-end/run": (END_TO_END, E, "Single participant/session run exits 0"),
    "end-to-end/tracker": (END_TO_END, E, "Tracker status is SUCCESS"),
    "end-to-end/log-placeholders": (END_TO_END, E, "No unresolved [[...]] in logs"),
    "end-to-end/runtime": (END_TO_END, W, "Runtime within hpc.json TIME"),
    "end-to-end/outputs": (END_TO_END, INFO, "Untracked outputs, tree diff, resources"),
    # Publication
    "publication/unchanged-files": (PUBLICATION, E, "Files match the tested report"),
    "publication/required-tiers": (PUBLICATION, E, "Required tiers passed"),
    "publication/latest-base": (PUBLICATION, E, "Base is the latest Zenodo revision"),
    "publication/clean-tree": (PUBLICATION, E, "Working tree is clean and on main"),
    # Compatibility (report only)
    "compatibility/nipoppy-warnings": (
        COMPATIBILITY,
        INFO,
        "Nipoppy validation errors and warnings",
    ),
    "compatibility/deprecated-fields": (
        COMPATIBILITY,
        INFO,
        "Per-version deprecations",
    ),
}

# Checks whose severity a repo may change in policy.yml.
OVERRIDABLE_CHECK_IDS = frozenset(
    i for i in CHECK_CATALOG if i.startswith("convention/")
)

# Safety checks: only a reviewed exemption bypasses them, and a blocking one stops
# the end-to-end tier from running a container.
SAFETY_CHECK_IDS = frozenset(i for i in CHECK_CATALOG if i.startswith("safety/"))
EXEMPTABLE_CHECK_IDS = SAFETY_CHECK_IDS
