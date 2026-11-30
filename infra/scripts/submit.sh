#!/usr/bin/env bash
# Run the end-to-end tier for a workflow job. Runs as the runner user.
#
# Takes the host-wide end-to-end lock (one heavy job at a time), then hands the
# input to run-e2e.sh as the job user over a pipe, so the two users share no
# files: INPUT goes in as a tar on stdin, the outputs come back as a tar on
# stdout and are unpacked into OUTPUT.
#
# Usage: submit.sh --input DIR --output DIR --pipeline-tools SPEC
#                  --timeout-minutes N -- BUNDLE...
# INPUT holds repo/ (the checkout) and optionally config/ (policy.yml, setup.yml).
# Exit code: run-e2e.sh's, i.e. the CLI's (0 pass, 1 blocks, 2 error), 124 timeout.
set -euo pipefail
# shellcheck source=common.sh
source "${BASH_SOURCE[0]%/*}/common.sh"

input="" output="" spec="" minutes=""
while [[ $# -gt 0 ]]; do
    case $1 in
        --input) input=$2; shift 2 ;;
        --output) output=$2; shift 2 ;;
        --pipeline-tools) spec=$2; shift 2 ;;
        --timeout-minutes) minutes=$2; shift 2 ;;
        --) shift; break ;;
        *) die "unknown argument: $1" ;;
    esac
done
bundles=("$@")

[[ -d $input/repo ]] || die "--input must contain repo/"
[[ -d $output ]] || die "--output must be an existing directory"
valid_pipeline_tools_spec "$spec" || die "invalid --pipeline-tools: $spec"
valid_minutes "$minutes" || die "invalid --timeout-minutes: $minutes"
[[ ${#bundles[@]} -gt 0 ]] || die "no bundles given"
for b in "${bundles[@]}"; do valid_bundle "$b" || die "invalid bundle: $b"; done

input=$(realpath -- "$input") output=$(realpath -- "$output")
cd /  # the job user can't enter the runner's directories

exec 9<"$LOCK_FILE" || die "can't open $LOCK_FILE"
if ! flock -n 9; then
    log "another end-to-end job is running; waiting for the lock"
    flock 9
fi
log "lock acquired"

# sudo closes fd 9, so the job user never holds the lock itself.
set +e
tar -C "$input" -cf - . |
    sudo -n -u "$JOB_USER" "$PC_LIB/run-e2e.sh" \
        --pipeline-tools "$spec" --timeout-minutes "$minutes" -- "${bundles[@]}" |
    tar -C "$output" -xf - --no-same-owner --no-same-permissions
status=("${PIPESTATUS[@]}")
set -e

rc=${status[1]}
if [[ ${status[0]} -ne 0 || ${status[2]} -ne 0 ]]; then
    log "passing files to or from the job failed (tar exit codes ${status[0]}, ${status[2]})"
    [[ $rc -eq 0 ]] && rc=2
fi
exit "$rc"
