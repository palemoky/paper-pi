#!/bin/bash
# launchd entry point for the token sync (see com.paper-pi.sync-tokens.plist).
#
# Why this is a shell loop and not `sync_ai_tokens_to_pi.py --daemon`:
# macOS Local Network privacy blocks LAN connections made under launchd by a
# Homebrew python, and by anything it spawns (ssh included) — they fail with
# "No route to host". The grant is tied to the python binary, so it is lost on
# every python upgrade. System binaries are not subject to it, so python only
# prepares the tokens (--emit-plan) and this script does the SSH push.

set -u

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PYTHON3="${PYTHON3:-python3}"
# Must be the system ssh: a Homebrew ssh would be blocked like python is
SSH_BIN="${SSH_BIN:-/usr/bin/ssh}"
PI_TARGET="${PI_TARGET:-pi}"
PI_SSH_OPTS="${PI_SSH_OPTS:-}"
POLL_INTERVAL="${POLL_INTERVAL:-3600}"
RETRY_INTERVAL="${RETRY_INTERVAL:-300}"
SYNC_LOG="${SYNC_LOG-/tmp/sync_ai_tokens.log}"

# Same line format as the python script, which appends to the same file
log() {
  local line
  line="[$(date '+%Y-%m-%d %H:%M:%S')] [$1] $2"
  if [[ -n "$SYNC_LOG" ]]; then
    echo "$line" >>"$SYNC_LOG"
  else
    echo "$line" >&2
  fi
}

pi_ssh() {
  # shellcheck disable=SC2086  # PI_SSH_OPTS is a list of options, split on purpose
  "$SSH_BIN" -o BatchMode=yes -o ConnectTimeout=10 $PI_SSH_OPTS "$PI_TARGET" "$@"
}

# One sync round. Sets sleep_sec; returns non-zero if the push did not complete.
sync_once() {
  local plan out rc line updated="" done_seen=0

  # The plan holds the tokens: keep it in a variable and a pipe, never in a file
  # or argv (bash 3.2 backs here-strings with temp files, so none of those either)
  if ! plan="$("$PYTHON3" "$SCRIPT_DIR/sync_ai_tokens_to_pi.py" --emit-plan)"; then
    log ERROR "Token extraction failed (python exited non-zero)"
    return 1
  fi

  sleep_sec="$POLL_INTERVAL"
  if [[ "${plan%%$'\n'*}" =~ ^#\ next-sync-in:\ ([0-9]+)$ ]]; then
    sleep_sec="${BASH_REMATCH[1]}"
  fi

  out="$(printf '%s\n' "$plan" | pi_ssh bash 2>&1)"
  rc=$?

  while IFS= read -r line; do
    if [[ "$line" == "updated "* ]]; then
      log INFO "[sync] ${line#updated } updated on $PI_TARGET"
      updated="${updated:+$updated, }${line#updated }"
    elif [[ "$line" == "sync-done" ]]; then
      done_seen=1
    fi
  done <<<"$out"

  if [[ $rc -ne 0 || $done_seen -eq 0 ]]; then
    # Remote output holds error text only; the script never echoes token values
    log ERROR "Failed to sync secrets to Pi (ssh exit $rc): $(grep -v '^updated ' <<<"$out" | tr '\n' ' ')"
    return 1
  fi

  if [[ -n "$updated" ]]; then
    log INFO "Sync completed with changes: $updated"
  else
    log INFO "Sync completed, all tokens up-to-date"
  fi
}

log INFO "===== sync_ai_tokens_daemon starting ====="
log INFO "PI_TARGET=$PI_TARGET  POLL=${POLL_INTERVAL}s  RETRY=${RETRY_INTERVAL}s  PYTHON3=$PYTHON3"

pi_down=0
while :; do
  # Check the Pi first so tokens are not refreshed when there is nowhere to send them
  if err="$(pi_ssh true 2>&1)"; then
    if [[ $pi_down -eq 1 ]]; then
      log INFO "Pi ($PI_TARGET) is reachable again"
      pi_down=0
    fi
    if sync_once; then
      log INFO "Sleeping ${sleep_sec}s until next sync..."
    else
      sleep_sec="$RETRY_INTERVAL"
      log WARNING "Retrying in ${sleep_sec}s"
    fi
  else
    # Logged once per outage, not on every retry
    if [[ $pi_down -eq 0 ]]; then
      log WARNING "Cannot reach Pi ($PI_TARGET), retrying every ${RETRY_INTERVAL}s: $err"
      pi_down=1
    fi
    sleep_sec="$RETRY_INTERVAL"
  fi
  sleep "$sleep_sec"
done
