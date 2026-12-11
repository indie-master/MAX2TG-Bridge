# Indie bridge v0.11.5-indie.1

Based on miharoot v0.11.5. Existing deployments should preserve .env and
state, and build/test a separate candidate before switching. Never run two
instances for one MAX session or Telegram bot. The runtime does not request
SMS/QR automatically; when a session is missing or rejected, operator action
is required. Fresh manual authentication: stop the service, then run
`docker compose run --rm -it -e MAX_ALLOW_INTERACTIVE_AUTH=1 max2tg`.
Never persist the interactive flag in .env. With replies enabled, a nonempty
TG_ALLOWED_USER_IDS is required. Anonymous Telegram admins are not supported.
The /rm and /del_max handlers and TG-to-MAX automatic edits are disabled.
MAX_AUTO_ADD_CONTACTS defaults to false. The /del command only removes the
Telegram topic, not the MAX dialog. PyMax 2.5.0 is pinned. Debian slim is used
throughout the image, and tests are available via `docker build --target test .`.
Keep the previous image and a stopped-service backup, including SQLite WAL.
If a candidate refreshes/replaces a MAX token, do not blindly restart the old
snapshot; the old session may no longer be valid.

## Existing v0.9.1 installation on /opt/max2tg

Use a separate clean checkout at /opt/max2tg-candidate-* and run
`bash scripts/upgrade-v091.sh` as root. The script runs offline tests
before downtime, copies state only with the old container stopped,
checks migration offline, and starts a single new container. It retains
the original directory and image. If the candidate may have modified
credentials or the old-format queue, a failed cutover stops safely
instead of blindly replaying old state. Never run both installations.
