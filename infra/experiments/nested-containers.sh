#!/usr/bin/env bash
# Experiment: can an end-to-end job run inside a container that itself runs the
# pipeline container with Apptainer? Tests two outer runtimes:
#   apptainer  - Apptainer inside Apptainer (unprivileged, user namespaces)
#   podman     - Apptainer inside rootless Podman
# Run on the end-to-end VM as the unprivileged job user (not root):
#   ./nested-containers.sh [apptainer|podman|all]
# Prints PASS/FAIL per check and exits non-zero if any check fails.
# Variants whose runtime isn't installed are reported as SKIP.
# Set KEEP_LOGS=1 to keep the build and run logs.

set -uo pipefail

SPIKE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/nested-experiment.XXXXXX")"
CACHE="$WORK/cache"          # stands in for the VM's read-only caches
MOUNT=/opt/pipeline-tools   # where the caches appear in the containers
# Pin to a digest on the VM, e.g. INNER_IMAGE=docker://busybox@sha256:<digest>.
INNER_IMAGE="${INNER_IMAGE:-docker://busybox:1.36}"
HOME_MARKER="$HOME/.nested-experiment-marker-$$"

results=()
failed=0

record() {  # record VARIANT CHECK STATUS [DETAIL]
    results+=("$(printf '%-10s %-28s %-4s %s' "$1" "$2" "$3" "${4:-}")")
    [[ "$3" == FAIL ]] && failed=1
    return 0
}

# shellcheck disable=SC2329  # called by the EXIT trap
cleanup() {
    rm -f "$HOME_MARKER"
    if [[ "${KEEP_LOGS:-0}" == 1 ]]; then
        echo "Logs kept in $WORK" >&2
    else
        rm -rf "$WORK"
    fi
}
trap cleanup EXIT

if [[ "$(id -u)" -eq 0 ]]; then
    echo "Run this as the unprivileged job user, not root." >&2
    exit 2
fi

mkdir -p "$CACHE/data" "$WORK/job"
echo "cache-ok" > "$CACHE/data/marker.txt"
touch "$HOME_MARKER"

# Commands run inside the outer container. They check the outer level, then run
# the inner pipeline container with the same restrictions the VM will use.
read -r -d '' INSIDE <<EOF
set -u
status() { echo "RESULT \$1 \$2 \${3:-}"; }

# Outer level: caches read-only, host home hidden.
if [ "\$(cat $MOUNT/data/marker.txt 2>/dev/null)" = cache-ok ]; then
    status outer-cache-visible PASS
else
    status outer-cache-visible FAIL
fi
if touch $MOUNT/data/write-test 2>/dev/null; then
    status outer-cache-read-only FAIL "write succeeded"
else
    status outer-cache-read-only PASS
fi
if [ -e "$HOME_MARKER" ]; then
    status outer-host-home-hidden FAIL "$HOME_MARKER visible"
else
    status outer-host-home-hidden PASS
fi

# Inner level: pipeline container from a SIF pinned by digest.
export APPTAINER_CACHEDIR=/job/cache APPTAINER_TMPDIR=/job/tmp
mkdir -p /job/cache /job/tmp
if apptainer pull -q /job/inner.sif "$INNER_IMAGE" >/job/pull.log 2>&1; then
    status inner-pull PASS
else
    status inner-pull FAIL "\$(tail -n 2 /job/pull.log | tr '\n' ' ')"
fi
INNER="apptainer exec --containall --cleanenv --no-home --bind $MOUNT:$MOUNT:ro"
if out=\$(\$INNER /job/inner.sif echo ok 2>&1) && [ "\$out" = ok ]; then
    status inner-runs PASS
else
    status inner-runs FAIL "\$out"
fi
if out=\$(\$INNER --net --network none /job/inner.sif cat /proc/net/dev 2>&1); then
    ifaces=\$(echo "\$out" | awk 'NR>2 {sub(":","",\$1); print \$1}' | tr '\n' ' ')
    if [ "\$ifaces" = "lo " ]; then
        status inner-no-network PASS
    else
        status inner-no-network FAIL "interfaces: \$ifaces"
    fi
else
    status inner-no-network FAIL "\$out"
fi
if \$INNER --net --network none /job/inner.sif wget -q -T 3 -O /dev/null http://example.com 2>/dev/null; then
    status inner-network-blocked FAIL "download succeeded"
else
    status inner-network-blocked PASS
fi
if out=\$(\$INNER /job/inner.sif cat $MOUNT/data/marker.txt 2>&1) && [ "\$out" = cache-ok ]; then
    status inner-cache-visible PASS
else
    status inner-cache-visible FAIL "\$out"
fi
if \$INNER /job/inner.sif touch $MOUNT/data/inner-write 2>/dev/null; then
    status inner-cache-read-only FAIL "write succeeded"
else
    status inner-cache-read-only PASS
fi
EOF

collect() {  # collect VARIANT < output: turn RESULT lines into records
    local variant="$1" seen=0 line check status detail
    while IFS= read -r line; do
        if [[ "$line" == RESULT\ * ]]; then
            read -r _ check status detail <<<"$line"
            record "$variant" "$check" "$status" "$detail"
            seen=1
        fi
    done
    [[ "$seen" -eq 1 ]] || record "$variant" outer-starts FAIL "no results from the outer container"
}

leftovers() {  # leftovers VARIANT: processes or files left after the job
    local procs
    procs="$(pgrep -u "$(id -u)" -f 'squashfuse|fuse-overlayfs|starter|conmon' || true)"
    if [[ -n "$procs" ]]; then
        record "$1" cleanup-processes FAIL "pids: $(echo "$procs" | tr '\n' ' ')"
    else
        record "$1" cleanup-processes PASS
    fi
    rm -rf "$WORK/job" && mkdir -p "$WORK/job"
    if [[ -n "$(ls -A "$WORK/job")" ]]; then
        record "$1" cleanup-job-dir FAIL
    else
        record "$1" cleanup-job-dir PASS
    fi
}

run_apptainer() {
    if ! command -v apptainer >/dev/null; then
        record apptainer all SKIP "apptainer not installed"
        return
    fi
    local outer="$WORK/outer.sif"
    if ! apptainer build --fakeroot "$outer" "$SPIKE_DIR/outer.def" >"$WORK/build-apptainer.log" 2>&1; then
        record apptainer outer-build FAIL "see $WORK/build-apptainer.log (needs /etc/subuid for fakeroot)"
        return
    fi
    record apptainer outer-build PASS
    apptainer exec --containall --cleanenv --no-home \
        --bind "$CACHE:$MOUNT:ro" --bind "$WORK/job:/job" \
        "$outer" bash -c "$INSIDE" 2>"$WORK/run-apptainer.log" | collect apptainer
    leftovers apptainer
}

run_podman() {
    if ! command -v podman >/dev/null; then
        record podman all SKIP "podman not installed"
        return
    fi
    local tag=localhost/nested-experiment-outer
    if ! podman build -q -t "$tag" -f "$SPIKE_DIR/Containerfile" "$SPIKE_DIR" >"$WORK/build-podman.log" 2>&1; then
        record podman outer-build FAIL "see $WORK/build-podman.log"
        return
    fi
    record podman outer-build PASS
    # Minimal flags first. If inner checks fail, rerun by hand adding one of
    # --security-opt seccomp=unconfined, --security-opt apparmor=unconfined or
    # --security-opt unmask=/proc/* and record which one was needed.
    podman run --rm --userns=keep-id --device /dev/fuse \
        --security-opt label=disable \
        -v "$CACHE:$MOUNT:ro" -v "$WORK/job:/job" \
        "$tag" bash -c "$INSIDE" 2>"$WORK/run-podman.log" | collect podman
    leftovers podman
    podman image rm -f "$tag" >/dev/null 2>&1 || true
}

case "${1:-all}" in
    apptainer) run_apptainer ;;
    podman) run_podman ;;
    all) run_apptainer; run_podman ;;
    *) echo "usage: $0 [apptainer|podman|all]" >&2; exit 2 ;;
esac

printf '%-10s %-28s %-4s %s\n' VARIANT CHECK STAT DETAIL
printf '%s\n' "${results[@]}"
exit "$failed"
