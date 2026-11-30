"""Container image references and the registry allowlist."""

from __future__ import annotations

DOCKER_SCHEME = "docker://"
DOCKER_HUB = "docker.io"
# Other host names that serve Docker Hub images.
DOCKER_HUB_ALIASES = frozenset({"index.docker.io", "registry-1.docker.io"})


def normalize_image(uri: str) -> str:
    """Return the repository of a container image ``uri``, without tag or digest.

    The result is lowercase, since registries only accept lowercase repository
    names. ``docker://`` is removed, Docker Hub (including its alias host names)
    becomes ``docker.io`` and official images get ``library/``, e.g.
    ``docker://nipreps/fmriprep:24.1.1`` gives ``docker.io/nipreps/fmriprep`` and
    ``ubuntu`` gives ``docker.io/library/ubuntu``. URIs with another scheme (e.g.
    ``library://``) are returned without their tag.
    """
    reference = uri.strip().lower()
    other_scheme = "://" in reference and not reference.startswith(DOCKER_SCHEME)
    reference = reference.removeprefix(DOCKER_SCHEME)
    reference = reference.split("@", 1)[0]
    head, _, last = reference.rpartition("/")
    last = last.split(":", 1)[0]
    reference = f"{head}/{last}" if head else last
    if other_scheme:
        return reference
    first, _, rest = reference.partition("/")
    if first in DOCKER_HUB_ALIASES and rest:
        reference = f"{DOCKER_HUB}/{rest}"
    elif not rest or not ("." in first or ":" in first or first == "localhost"):
        reference = f"{DOCKER_HUB}/{reference}"
    registry, _, path = reference.partition("/")
    if registry == DOCKER_HUB and "/" not in path:
        reference = f"{DOCKER_HUB}/library/{path}"
    return reference


def is_allowed(uri: str, allowlist: list[str]) -> bool:
    """Return True if the repository of ``uri`` starts with an ``allowlist`` entry.

    Entries end with ``/``, so ``docker.io/nipreps/`` doesn't allow
    ``docker.io/nipreps-evil/``.
    """
    repository = normalize_image(uri) + "/"
    return any(repository.startswith(entry) for entry in allowlist)
