#!/usr/bin/env bash
# Execute from a separate, clean checkout of release/v0.11.5-indie.
# No production credentials are printed or copied into Docker images.
set -Eeuo pipefail
umask 077

LIVE=/opt/max2tg
STAGE="$(cd "$(dirname "$0")/.." && pwd -P)"
PROJECT=max2tg
IMAGE=max2tg-indie:0.11.5-indie.1
STAMP="$(date -u +%Y%m%dT%H%M%SZ)-$$"
BACKUP="/opt/max2tg-backup-v091-$STAMP"
FAILED="/opt/max2tg-failed-v0115-$STAMP"
OLD_SHA=609b56c80ba3c58fb9a4e03f4220a38fd7767134
PHASE=preflight
OLD_ID=""
NEW_ID=""

compose_at() {
    local dir="$1"; shift
    (cd "$dir" && docker compose --project-name "$PROJECT" "$@")
}

# Compare only credentials/legacy state in memory, not via printed hashes.
# If new work has been accepted or credentials rotated, an old-state
# restart is unsafe: preserve both directories and require inspection.
same_legacy_state() {
    python3 - "$1" "$2" <<'PY'
import sqlite3, sys
from contextlib import closing
from pathlib import Path
a, b = map(Path, sys.argv[1:])
try:
    def db(path):
        return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True))
    with db(a/"pymax/pymax-sms.db") as old, db(b/"pymax/pymax-sms.db") as new:
        q = "SELECT token,device_id,phone,mt_instance_id FROM sessions ORDER BY token"
        x, y = old.execute(q).fetchall(), new.execute(q).fetchall()
        if not (len(x) == 1 and x[0][0] and x == y):
            sys.exit(1)
    if (a/"topics.json").read_bytes() != (b/"topics.json").read_bytes():
        sys.exit(1)
    with db(a/"outbox.db") as old, db(b/"outbox.db") as new:
        for t in ("outbox","seen","sent_by_bridge","last_tg_message"):
            cols = [r[1] for r in old.execute(f"PRAGMA table_info({t})")]
            if not cols:
                continue
            quoted = ",".join('"' + c.replace('"','""') + '"' for c in cols)
            q = f"SELECT {quoted} FROM {t} ORDER BY {quoted}"
            if old.execute(q).fetchall() != new.execute(q).fetchall():
                sys.exit(1)
except (OSError, sqlite3.Error):
    sys.exit(1)
PY
}

rollback() {
    local rc=$?
    trap - EXIT INT TERM
    if (( rc == 0 )); then return; fi
    set +e
    echo "UPGRADE FAILED: phase=$PHASE"
    if [[ "$PHASE" == stopped ]]; then
        # The old container and source tree are unchanged.
        compose_at "$LIVE" start max2tg
    elif [[ "$PHASE" == moved || "$PHASE" == candidate ]]; then
        # Stop any new container before moving bind-mount paths.
        if [[ "$PHASE" == candidate ]]; then
            if ! compose_at "$LIVE" stop -t 30 max2tg; then
                echo "CRITICAL: could not stop candidate; directories left untouched."
                return
            fi
            if [[ -n "$(compose_at "$LIVE" ps -q max2tg)" ]]; then
                echo "CRITICAL: service still running; directories left untouched."
                return
            fi
        fi
        if [[ -d "$LIVE" ]]; then
            mv -- "$LIVE" "$FAILED" || return
        fi
        mv -- "$BACKUP" "$LIVE" || return
        # Before startup, rollback is safe. After startup, only if the
        # legacy state is unchanged and no token rejection was reported.
        if [[ "$PHASE" == moved ]] || (
            [[ -d "$FAILED/state" ]] &&
            same_legacy_state "$LIVE/state" "$FAILED/state" &&
            [[ -n "$NEW_ID" ]] &&
            ! docker logs "$NEW_ID" 2>&1 | grep -E 'FAIL_LOGIN_TOKEN|FAIL_LOGOUT_ALL|too-many-auth-request|limit\.violate|ManualAuthRequired' >/dev/null
        ); then
            # Explicit old image is still available under its original tag.
            compose_at "$LIVE" up -d --no-build --pull never
            echo "Old version restored. Check docker compose ps."
        else
            echo "Old source/state restored at $LIVE; service intentionally stopped."
            echo "Candidate data preserved at $FAILED. Do not retry SMS or blindly restart."
        fi
    else
        echo "Production was not stopped or modified."
    fi
}

trap rollback EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
exec 9>/run/lock/max2tg-upgrade.lock
flock -n 9 || { echo "Another upgrade is running"; exit 1; }

[[ "$EUID" == 0 && "$STAGE" == /opt/max2tg-candidate-* && "$STAGE" != "$LIVE" ]]
[[ "$(git -C "$LIVE" rev-parse HEAD)" == "$OLD_SHA" ]]
[[ "$(cat "$STAGE/VERSION")" == 0.11.5-indie.1 ]]
[[ -f "$LIVE/.env" && -d "$LIVE/state" ]]
[[ ! -e "$STAGE/.env" && ! -e "$STAGE/state" && ! -e "$BACKUP" && ! -e "$FAILED" ]]
[[ -z "$(git -C "$STAGE" status --porcelain --untracked-files=all)" ]]
OLD_ID="$(compose_at "$LIVE" ps -q max2tg)"
[[ -n "$OLD_ID" && "$(docker inspect -f '{{.State.Health.Status}}' "$OLD_ID")" == healthy ]]
[[ "$(docker ps -q --filter label=com.docker.compose.project=max2tg --filter label=com.docker.compose.service=max2tg | wc -l)" -eq 1 ]]
OLD_IMAGE_ID="$(docker inspect -f '{{.Image}}' "$OLD_ID")"
OLD_IMAGE_NAME="$(docker inspect -f '{{.Config.Image}}' "$OLD_ID")"
[[ "$OLD_IMAGE_NAME" == max2tg-max2tg || "$OLD_IMAGE_NAME" == max2tg-max2tg:latest ]]
docker image tag "$OLD_IMAGE_ID" "max2tg-rollback:$STAMP"
echo "===== BUILD AND OFFLINE TESTS (production stays online) ====="
docker build --target test -t "max2tg-indie-test:$STAMP" "$STAGE"
docker build --target runtime -t "$IMAGE" "$STAGE"

echo "===== STOP AND COPY CONSISTENT STATE ====="
# The live directory itself is the rollback snapshot (including WAL files).
PHASE=stopped
compose_at "$LIVE" stop -t 30 max2tg
[[ "$(docker inspect -f '{{.State.Running}}' "$OLD_ID")" == false ]]
cp -a -- "$LIVE/state" "$STAGE/state"
install -m 600 "$LIVE/.env" "$STAGE/.env"
# Preserve the old logs in the rollback directory. Start a fresh log here.
mkdir -p "$STAGE/logs"
python3 - "$STAGE/.env" <<'PY'
from pathlib import Path
import sys
p=Path(sys.argv[1])
s=p.read_text()
keys={"MAX_AUTO_ADD_CONTACTS":"false","MAX_ALLOW_INTERACTIVE_AUTH":"0"}
lines=[line for line in s.splitlines() if not any(
    line.lstrip().startswith(k+"=") for k in keys)]
lines.extend(f"{k}={v}" for k,v in keys.items())
p.write_text("\n".join(lines)+"\n")
PY

echo "===== OFFLINE REAL STATE MIGRATION ====="
docker run --rm -i --network none --env-file "$STAGE/.env" \
    -e STATE_DIR=/app/state -e MAX_ALLOW_INTERACTIVE_AUTH=0 \
    --mount "type=bind,src=$STAGE/state,dst=/app/state" \
    "$IMAGE" python - <<'PY'
import asyncio, json, sqlite3
from contextlib import closing
from pathlib import Path
from app.config import load_settings
from app.pymax_auth import require_saved_session
from app.outbox import Outbox

s=load_settings()
assert s.reply_enabled and len(s.tg_allowed_user_ids or ()) == 2, "Expected two allowed Telegram senders"
assert s.max_pymax_auth == "sms", "Unexpected authorization mode"
assert not s.auto_add_contacts
assert Path(s.max_pymax_work_dir, s.max_pymax_session_name).resolve() == Path("/app/state/pymax/pymax-sms.db")
require_saved_session(s)
with closing(sqlite3.connect("file:/app/state/pymax/pymax-sms.db?mode=ro", uri=True)) as db:
    assert db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    assert db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1
with open("/app/state/topics.json", encoding="utf-8") as f:
    json.load(f)
async def migrate():
    o=Outbox("/app/state/outbox.db")
    try:
        conn=await o._get_conn()
        async with conn.execute("PRAGMA quick_check") as c:
            assert (await c.fetchone())[0] == "ok"
        async with conn.execute("SELECT COUNT(*) FROM outbox") as c:
            print("Pending outbox rows:", (await c.fetchone())[0])
    finally:
        await o.close()
asyncio.run(migrate())
print("OFFLINE STATE, SESSION, ACL, MIGRATION: PASS")
PY

echo "===== SWITCH ====="
# Move the complete previous tree (including uncommitted local patches).
mv -- "$LIVE" "$BACKUP"
PHASE=moved
mv -- "$STAGE" "$LIVE"
PHASE=candidate
compose_at "$LIVE" up -d --no-build --pull never
NEW_ID="$(compose_at "$LIVE" ps -q max2tg)"
[[ -n "$NEW_ID" ]]
for ((i=0;i<60;i++)); do
    status="$(docker inspect -f '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}' "$NEW_ID")"
    if docker logs "$NEW_ID" 2>&1 | grep -E 'requesting sms code|starting sms authentication|starting qr authentication|FAIL_LOGIN_TOKEN|FAIL_LOGOUT_ALL|too-many-auth-request|limit\.violate|automatic reauthentication is disabled' >/dev/null; then
        echo "AUTH CHECK FAILED (no automatic reauthentication permitted)"
        exit 1
    fi
    if [[ "$status" == "running healthy" ]] &&
       docker logs "$NEW_ID" 2>&1 | grep -F 'Telegram polling started' >/dev/null; then
        break
    fi
    [[ "$status" == running* ]] || exit 1
    sleep 2
done
[[ "$status" == "running healthy" ]]
docker logs "$NEW_ID" 2>&1 | grep -F 'Telegram polling started' >/dev/null
compose_at "$LIVE" exec -T max2tg python - <<'PY'
from app.config import load_settings
from app.pymax_auth import require_saved_session
from importlib.metadata import version
s=load_settings()
require_saved_session(s)
assert s.reply_enabled and len(s.tg_allowed_user_ids or ()) == 2
assert not s.auto_add_contacts
print("Session: PRESENT")
print("Allowed senders: 2")
print("PyMax:", version("maxapi-python"))
PY
echo "===== ACCEPTANCE ====="
compose_at "$LIVE" ps
echo "BACKUP: $BACKUP"
echo "OLD IMAGE: max2tg-rollback:$STAMP"
echo "UPGRADE: PASS (live message/media tests still required)"
PHASE=complete
