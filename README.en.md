# MAX2TG Bridge

![MAX2TG Bridge — New Year](assets/banner-new-year.gif)

[Русский README](README.md) · [Installation](INSTALL.md) · [Configuration](CONFIGURATION.md) · [Changelog](CHANGELOG.md)

An unofficial two-way MAX ↔ Telegram bridge using private forum topics, a Telegram bot, and one shared MAX account. Multiple authorized Telegram users are supported. SQLite retains message mappings, delivery queues and poll watches.

- Text, formatting, images, video, documents, albums, voice and round videos.
- Reactions, replies, edits, history backfill, and reconnect catch-up.
- Native Telegram copies of compatible MAX polls with a MAX-results refresh button; Telegram-origin polls with MAX vote notifications.
- Static stickers as images and animated TGS/WebM stickers converted to GIF; format-specific fallbacks apply.
- Explicit MAX-side deletion via `/rm`; opt-in MAX-to-Telegram deletion of known copies.
- Saved-session-only normal startup. Interactive authentication is an explicit operator action.

The local Telegram tally is not the MAX tally. Bot-created Telegram poll copies must be non-anonymous to relay individual votes; the UI discloses this. MAX anonymity remains unchanged. Ordinary Telegram deletion events are unavailable to Bot API bots, so automatic reverse deletion is not provided. Delivery is not exactly-once; check limitations in the Russian README.

## Install

Create a private Telegram forum supergroup, make the bot an administrator with topic management rights, configure `.env`, pull the published runtime image, explicitly authenticate MAX in a terminal, then start Compose. Follow [INSTALL.md](INSTALL.md) for precise commands and [UPGRADE.md](UPGRADE.md) for backups.

Version 1.0.0 is the first independent stable release. GHCR is the default installation method; local source builds are optional. Offline compatibility tests passed on amd64 and arm64; see [release acceptance](docs/RELEASE-ACCEPTANCE.md).

## Update

```bash
cd /opt/max2tg
docker compose pull max2tg && docker compose up -d --pull never --wait --wait-timeout 120 max2tg
```

The default image tag is `latest` (stable releases only). Set `MAX2TG_VERSION=1.0.0` in `.env` or set the exact tag in `image:` to pin a release. Pulling alone does not recreate the running container. Preserve `.env`, `state/`, `logs/` and the Compose project name. See [UPGRADE.md](UPGRADE.md) for the one-time migration from local images, backup and rollback. [Published images](https://github.com/indie-master/MAX2TG-Bridge/pkgs/container/max2tg-bridge).

## Credits and license

Maintained by [indie-master](https://github.com/indie-master), based on [miharoot/MAX2TG-Bridge](https://github.com/miharoot/MAX2TG-Bridge), [ircitdev/MAX2TG-Bridge](https://github.com/ircitdev/MAX2TG-Bridge) and [Aist/max2tg](https://github.com/Aist/max2tg), with contributions retained in Git history, and using [PyMax](https://github.com/MaxApiTeam/PyMax). [Contributors](https://github.com/indie-master/MAX2TG-Bridge/graphs/contributors). [MIT license](LICENSE).
