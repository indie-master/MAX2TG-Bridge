# MAX2TG Bridge

![MAX2TG Bridge](assets/banner-new-year.gif)

A two-way bridge between MAX and Telegram. Each MAX conversation is mapped to a forum topic in a private Telegram supergroup. One MAX account is shared by the authorized Telegram users.

[Русский README](README.md) · [Installation](INSTALL.md) · [Configuration](CONFIGURATION.md) · [Upgrade](UPGRADE.md) · [Troubleshooting](TROUBLESHOOTING.md)

## Features

- Automatic topic creation, pinned profile cards, routing to multiple Telegram groups, conversation list and binding by link, phone number or ID.
- Text, supported formatting, photos, full videos, files, albums, voice and round videos; GIF and animated sticker conversions, custom emoji representations, contacts and locations where supported.
- Replies, forwards, quotes, edits, reactions and read/delivery indications using persistent message mappings. Service and call-status notices, history backfill, reconnect catch-up, recreation of deleted topics and suppression of the bridge's own echoes.
- Compatible MAX polls as native Telegram polls, with a refresh button for authoritative MAX results and one shared-account vote. Telegram-origin ordinary polls can be created in MAX, with vote-change notifications.
- Native incoming locations and contacts where data is available; outgoing Telegram locations, contacts and dice results use text representations.
- SQLite delivery queues in both directions. Failed or ambiguous operations may still produce duplicates on retry; delivery is not exactly-once.
- Saved-session-only normal startup, required Telegram user allowlist for replies, opt-in destructive actions, bounded downloads and animation conversion, health endpoint.
- Published Linux amd64/arm64 Docker images; stable channel or pinned versions.

A native Telegram poll's tally is local, not the MAX tally. Telegram copies must be non-anonymous to relay individual answers; the bot discloses this. MAX's original anonymity is unchanged. Normal Telegram deletion and read events are not available to the Bot API; use explicit commands where applicable.

## Project history

Based on [Aist/max2tg](https://github.com/Aist/max2tg) (the original bridge), [ircitdev/MAX2TG-Bridge](https://github.com/ircitdev/MAX2TG-Bridge) (forum topics and chat management), and [miharoot/MAX2TG-Bridge](https://github.com/miharoot/MAX2TG-Bridge) (PyMax, multiple groups, persistent queues, history, reactions and native voice).

This fork adds explicit session authorization, mandatory ACL for replies, opt-in destructive actions, expanded media and poll support, delivery fixes, two-architecture CI and published stable images. Aist already creates native Telegram copies of ordinary MAX polls; this fork extends that behavior with vote relay, authoritative result refresh and monitoring. The upstream projects use different transports and do not have identical command sets. The detailed [comparison](docs/UPSTREAM-COMPARISON.md) pins the reviewed source revisions and records what remains uncertain.

## Install

Create a private Telegram forum supergroup and a bot via [BotFather](https://t.me/BotFather). Give the bot administrator rights to manage topics, send messages and, only if needed, delete messages. Disable anonymous administrator mode for allowed users. Linux amd64/arm64, Docker Engine with Compose v2 and Git are required.

```bash
git clone --branch main https://github.com/indie-master/MAX2TG-Bridge.git /opt/max2tg
cd /opt/max2tg
umask 077
cp .env.example .env
mkdir -p state logs
chmod 700 state logs
nano .env
```

Set `TG_BOT_TOKEN`, `TG_CHAT_ID`, `TG_ALLOWED_USER_IDS`, and select QR or SMS authentication. Follow [INSTALL.md](INSTALL.md) for all settings. For first authorization:

```bash
docker compose pull max2tg
docker compose stop max2tg
docker compose run --rm -it --no-deps --pull never -e MAX_ALLOW_INTERACTIVE_AUTH=1 max2tg
```

Stop the interactive instance with Ctrl+C after the session is saved. Start the regular service:

```bash
docker compose up -d --pull never --wait --wait-timeout 120 max2tg
docker compose ps
```

Never run two instances using the same MAX session or Telegram bot. Test delivery in both directions.

## Update

```bash
cd /opt/max2tg
docker compose pull max2tg && docker compose up -d --pull never --wait --wait-timeout 120 max2tg
```

Set `MAX2TG_VERSION=latest` for the latest stable image, or `MAX2TG_VERSION=1.1.0` to pin a release. Pull alone does not recreate a container. Preserve `.env`, `state/`, `logs/` and the Compose project name; see [UPGRADE.md](UPGRADE.md) for stopped-service backups, migration and rollback.

## Commands

| Command | Purpose |
| --- | --- |
| `/help` | Help |
| `/sync [all/private/groups/channels]` | Preview and confirm up to 100 missing topics (main group only; no history import) |
| `/chats [search]` | Pick one missing topic by name or ID, then confirm the target group (main group only) |
| `/list` | Known MAX chats (default Telegram group only) |
| `/bind <chat_id or URL> [title]` | Bind a MAX chat to a topic |
| `/add <link, phone or ID>` | Open/join and bind a chat or contact |
| `/profile`, `/intro` | Profile details and pinned card |
| `/contact` | Add contact in a direct-chat topic |
| `/read` | Mark MAX conversation read |
| `/catchup` | Fetch recent history; requires MAX_BACKFILL |
| `/poll`, `/vote 1 3` | Refresh MAX results / vote on a text poll |
| `/rm` | Delete mapped message, opt-in |
| `/del [ID]` | Delete Telegram topic and unlink it |
| `/del_max [chat_id]` | Leave/delete chat on MAX; opt-in, default group only |

Commands and replies require `REPLY_ENABLED=true` and an authorized user. The [complete command and environment reference](README.md#команды-бота) is maintained in the Russian README; [CONFIGURATION.md](CONFIGURATION.md) explains defaults and examples. The template includes `REPLY_ENABLED=true` and `HEALTH_PORT=8080`, while the application defaults are disabled if omitted.

Use `/chats` to browse missing topics, eight at a time. Names and IDs are visible to the main group. Only the requesting operator can use the buttons. The five-minute menu expires on reconnect. Check the MAX chat ID and the target Telegram group before confirming. The bridge rechecks the listing, title and route, creates at most one topic and skips history. Send messages from that topic as usual.

The `/sync` command previews missing topics from a fresh MAX listing; confirmation is restricted to the requesting authorized user in the main group and expires after five minutes. It respects filters and routing, creates at most 100 per run and does not import history. Cancellation stops further creation; existing mappings remain unchanged. After an ambiguous Telegram timeout, inspect the group before retrying.

Optional settings: `TG_STATUS_CHAT_ID` (exclusive notification target), `TG_SENDER_PREFIX` (attribute outgoing text and media captions), `TG_COMPACT_HEADER` (shorter incoming headers), `TG_SENDER_PROFILE_LINKS` (validated MAX profile links). All are disabled or unset by default.

## Implementation and limits

Python 3.12, PyMax 2.5.0, python-telegram-bot 22.8, SQLite, ffmpeg and librlottie. Topic mappings live in `state/topics.json`, persistent queues in `state/outbox.db`, and authorization in `state/pymax/`. Back up the entire state directory with the service stopped.

Offline tests and native Docker builds run on amd64 and arm64: [CI](https://github.com/indie-master/MAX2TG-Bridge/actions). See [CHANGELOG](CHANGELOG.md), [release acceptance](docs/RELEASE-ACCEPTANCE.md) and [contribution guidelines](CONTRIBUTING.md). Source builds are available through `docker build --target test .` and `docker build --target runtime -t max2tg-bridge:local .`.

The MAX protocol is unofficial and may change. Media fallbacks are not full format parity. Keep account tokens, session databases, QR codes and conversation logs private. No live call bridging is provided. See [SECURITY.md](SECURITY.md).

## Credits and license

Maintained by [indie-master](https://github.com/indie-master). Thanks to Aist, ircitdev, miharoot, [Pmmlabs](https://github.com/Pmmlabs), the [contributors](https://github.com/indie-master/MAX2TG-Bridge/graphs/contributors) and [PyMax](https://github.com/MaxApiTeam/PyMax). Attribution and automated contributions remain in Git history.

[MIT license](LICENSE). Unofficial software, provided without warranty.
