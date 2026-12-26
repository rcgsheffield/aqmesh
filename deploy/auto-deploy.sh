#!/usr/bin/env bash
#
# Pull-based continuous deployment for the AQMesh pipeline.
#
# Run periodically as root by aqmesh-deploy.timer (see deploy/systemd/). Each run:
#   1. fetches the tracked branch into the dedicated source clone (SRC_DIR);
#   2. if there is a new commit, checks that its CI gate check-run passed on GitHub;
#   3. defers if a pipeline flow run is currently in progress;
#   4. checks out the commit and runs deploy/bootstrap.sh from it;
#   5. if bootstrap fails, rolls back to the previously deployed commit and exits non-zero.
#
# Nothing to do, CI pending, or pipeline busy all exit 0 so the next timer tick retries.
# Manual run:  sudo systemctl start aqmesh-deploy   (logs: journalctl -u aqmesh-deploy)
#
# APP_DIR / DATA_ROOT / SERVICE_USER are not read here: they pass through the environment
# to bootstrap.sh (set them with `systemctl edit aqmesh-deploy` if not using the defaults).
set -euo pipefail

SRC_DIR="${SRC_DIR:-/opt/aqmesh-src}"                  # root-owned clone deployed from
GITHUB_REPO="${GITHUB_REPO:-rcgsheffield/aqmesh}"      # owner/name, for the check-runs API
BRANCH="${BRANCH:-main}"                               # branch to track
CI_CHECK="${CI_CHECK:-ci-ok}"                          # check-run that must have succeeded
STATE_DIR="${STATE_DIR:-/var/lib/aqmesh-deploy}"       # remembers a commit that failed to deploy
LOCK_FILE="${LOCK_FILE:-/run/aqmesh-deploy.lock}"      # prevents overlapping deploys
PREFECT_API="${PREFECT_API:-http://127.0.0.1:4200/api}"
# A flow run that started longer ago than this is treated as stale (e.g. orphaned by a crash)
# and does not block a deploy; otherwise one stuck RUNNING record would block deploys forever.
BUSY_MAX_AGE_HOURS="${BUSY_MAX_AGE_HOURS:-6}"
HTTP_TIMEOUT="${HTTP_TIMEOUT:-30}"                     # seconds, for each API call

FAILED_SHA_FILE="${STATE_DIR}/failed-sha"

log() { echo ">> $*"; }

# Print "<status> <conclusion>" of the latest CI_CHECK run for a commit, "none" if there is
# no such run. Returns non-zero if the GitHub API cannot be queried.
ci_status() {
    local sha="$1" response
    response="$(curl -fsS --max-time "${HTTP_TIMEOUT}" \
        -H 'Accept: application/vnd.github+json' \
        "https://api.github.com/repos/${GITHUB_REPO}/commits/${sha}/check-runs?check_name=${CI_CHECK}")" || return 1
    jq -r '.check_runs | sort_by(.started_at) | last
           | if . == null then "none" else "\(.status) \(.conclusion)" end' <<<"${response}"
}

# Print the number of recent RUNNING flow runs; returns non-zero if Prefect is unreachable.
running_flow_runs() {
    local since body
    since="$(date -u -d "-${BUSY_MAX_AGE_HOURS} hours" +%Y-%m-%dT%H:%M:%SZ)"
    body="$(jq -nc --arg since "${since}" \
        '{flow_runs: {state: {type: {any_: ["RUNNING"]}}, start_time: {after_: $since}}}')"
    curl -fsS --max-time "${HTTP_TIMEOUT}" -X POST -H 'Content-Type: application/json' \
        -d "${body}" "${PREFECT_API}/flow_runs/count"
}

run_bootstrap() {
    bash "${SRC_DIR}/deploy/bootstrap.sh"
}

checkout() {
    git -C "${SRC_DIR}" reset --hard --quiet "$1"
    git -C "${SRC_DIR}" clean -fd --quiet
}

# Everything lives in main() so bash parses the whole script before running it: the checkout
# below may replace this very file on disk.
main() {
    mkdir -p "${STATE_DIR}"
    exec 9>"${LOCK_FILE}"
    if ! flock -n 9; then
        log "Another deploy is in progress; skipping"
        return 0
    fi

    git -C "${SRC_DIR}" fetch --quiet origin "${BRANCH}"
    local current target
    current="$(git -C "${SRC_DIR}" rev-parse HEAD)"
    target="$(git -C "${SRC_DIR}" rev-parse "origin/${BRANCH}")"

    if [[ "${current}" == "${target}" ]]; then
        log "Up to date at ${current:0:12}"
        return 0
    fi
    if [[ -f "${FAILED_SHA_FILE}" && "$(<"${FAILED_SHA_FILE}")" == "${target}" ]]; then
        log "${target:0:12} failed to deploy previously; waiting for a new commit on ${BRANCH}"
        return 0
    fi

    local ci
    if ! ci="$(ci_status "${target}")"; then
        log "Could not query GitHub for CI status of ${target:0:12}; will retry"
        return 0
    fi
    case "${ci}" in
        "completed success") ;;
        completed\ *)
            log "WARNING: ${CI_CHECK} did not succeed for ${target:0:12} (${ci}); not deploying"
            return 0 ;;
        *)
            log "${CI_CHECK} not finished for ${target:0:12} (${ci}); will retry"
            return 0 ;;
    esac

    local busy
    if busy="$(running_flow_runs)" && [[ "${busy}" =~ ^[0-9]+$ ]]; then
        if (( busy > 0 )); then
            log "${busy} flow run(s) in progress; deferring deploy of ${target:0:12}"
            return 0
        fi
    else
        # The deploy restarts the server, which may be exactly what fixes it.
        log "Could not query Prefect for running flows; deploying anyway"
    fi

    log "Deploying ${target:0:12} (was ${current:0:12})"
    checkout "${target}"
    if run_bootstrap; then
        rm -f "${FAILED_SHA_FILE}"
        log "Deployed ${target:0:12}"
        return 0
    fi

    log "ERROR: bootstrap failed for ${target:0:12}; rolling back to ${current:0:12}" >&2
    echo "${target}" >"${FAILED_SHA_FILE}"
    checkout "${current}"
    if run_bootstrap; then
        log "Rolled back to ${current:0:12}" >&2
    else
        log "CRITICAL: rollback to ${current:0:12} also failed; manual attention needed" >&2
    fi
    return 1
}

main "$@"
