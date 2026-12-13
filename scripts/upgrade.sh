#!/usr/bin/env bash
# Upgrade a compatible installed Compose bridge without changing its state path.
set -Eeuo pipefail
umask 077
cd /opt/max2tg
NEW="${1:?Pass the full verified candidate commit SHA}"
[[ "$NEW" =~ ^[0-9a-f]{40}$ ]]
git cat-file -e "$NEW^{commit}"
exec 9>/run/lock/max2tg-upgrade.lock
flock -n 9
OLD="$(git rev-parse HEAD)"
[[ "$NEW" != "$OLD" ]]
git merge-base --is-ancestor "$OLD" "$NEW"
git diff --quiet
git diff --cached --quiet
test -f .env
test -d state
dc() { docker compose -p max2tg "$@"; }
STAMP="$(date -u +%Y%m%dT%H%M%SZ)-$$"
BACKUP="/opt/max2tg-backup-$STAMP"
STAGE=""
PHASE=preflight
CID="$(dc ps -q max2tg)"
test -n "$CID"
test "$(docker inspect -f '{{.State.Health.Status}}' "$CID")" = healthy
OLD_IMAGE="$(docker inspect -f '{{.Image}}' "$CID")"
OLD_TAG="$(dc config --images)"
test -n "$OLD_TAG"
[[ "$OLD_TAG" != *$'\n'* ]]
docker image tag "$OLD_IMAGE" "max2tg-rollback:$STAMP"
cleanup() {
    rc=$?
    trap - EXIT INT TERM
    set +e
    if [[ -n "$STAGE" ]]; then
        git worktree remove "$STAGE" >/dev/null 2>&1 || true
    fi
    if [[ "$rc" != 0 ]]; then
        echo "FAILED: $PHASE"
        if [[ "$PHASE" == stopped || "$PHASE" == candidate ]]; then
            dc stop -t 30 max2tg
            if git checkout --detach "$OLD" &&
               docker image tag "$OLD_IMAGE" "$OLD_TAG" &&
               dc up -d --no-build --pull never --wait --wait-timeout 120 max2tg; then
                echo "ROLLBACK: PASS (current state retained)"
            else
                echo "ROLLBACK NOT CONFIRMED. State preserved. Inspect service."
            fi
        fi
        [[ ! -d "$BACKUP" ]] || echo "BACKUP: $BACKUP"
    fi
    exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
echo "===== BUILD VERIFIED CANDIDATE ====="
STAGE="$(mktemp -d /opt/max2tg-candidate-XXXXXX)"
git worktree add --detach "$STAGE" "$NEW"
VERSION="$(tr -d '[:space:]' < "$STAGE/VERSION")"
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-rc\.[0-9]+)?$ ]]
IMAGE="max2tg-bridge:$VERSION"
grep -Fxq "    image: $IMAGE" "$STAGE/docker-compose.yml"
docker build --target runtime -t "$IMAGE" "$STAGE"
docker run --rm --network none --entrypoint python "$IMAGE" -m pip check
NEW_IMAGE="$(docker image inspect -f '{{.Id}}' "$IMAGE")"
git worktree remove "$STAGE"
STAGE=""
echo "===== CONSISTENT BACKUP ====="
PHASE=stopped
dc stop -t 30 max2tg
test "$(docker inspect -f '{{.State.Running}}' "$CID")" = false
mkdir -m 700 "$BACKUP"
tar -czf "$BACKUP/state.tar.gz" .env state
tar -tzf "$BACKUP/state.tar.gz" >/dev/null
(cd "$BACKUP"; sha256sum state.tar.gz > SHA256SUMS; sha256sum -c SHA256SUMS)
printf 'OLD=%s\nOLD_IMAGE=%s\nOLD_TAG=%s\nNEW=%s\n' "$OLD" "$OLD_IMAGE" "$OLD_TAG" "$NEW" > "$BACKUP/versions.txt"
echo "===== ACTIVATE ====="
git checkout --detach "$NEW"
PHASE=candidate
dc up -d --no-build --pull never --wait --wait-timeout 120 max2tg
CID="$(dc ps -q max2tg)"
test "$(docker inspect -f '{{.Image}}' "$CID")" = "$NEW_IMAGE"
test "$(docker inspect -f '{{.State.Health.Status}}' "$CID")" = healthy
dc exec -T max2tg python -c 'from app.config import load_settings; from app.pymax_auth import require_saved_session; require_saved_session(load_settings()); print("SESSION: PASS")'
dc ps
echo "BACKUP: $BACKUP"
echo "VERSION: $(cat VERSION)"
echo "UPGRADE: PASS"
PHASE=complete
