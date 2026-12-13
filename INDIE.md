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

## Compatibility candidate (indie.2-dev)

- Incoming poll snapshots, actual MAX voting via reply /vote and single-choice buttons,
  explicit refresh via /poll. One shared MAX account means one shared vote.
- Standard Telegram polls can create MAX polls; closed, quiz or members-only polls are rendered as text.
- MAX formatting uses validated UTF-16 offsets; ordinary text/emoji preserved.
- Incoming GIFs, video notes, contacts and coordinates use Telegram native APIs where available.
- Telegram stickers and animations use image/video/file fallbacks (not native MAX stickers).
- Telegram location/contact/dice messages use readable text via the existing durable outbox.
- MAX keyboard URLs are represented as links; other actions are explicitly identified as MAX-only.
- MAX_ALLOW_MESSAGE_DELETE, MAX_ALLOW_CHAT_DELETE, MAX_ALLOW_MESSAGE_EDIT default false,
  explicit opt-in with a configured ACL. Authentication safety is unchanged.
- Live service and account-specific behavior are not certified by unit tests. Do not deploy
  this development branch until CI and the relevant live integration checks pass.

Additional checks: Telegram entities are serialized as UTF-16 MAX elements at the pinned 2.5.0 boundary. Literal Markdown characters are not silently stripped. Transient partial-album upload failure retains the original outbox item. Missed calls are informational only; no voice/video calling bridge.

Additional format coverage: native TGS/WebM/GIF delivery where Telegram accepts the asset, document fallback otherwise. Isolated Telegram custom emoji resolves its sticker through the Bot API; inline custom emoji in mixed text retain their standard Unicode representation. MAX URL and ordinary CALLBACK buttons are interactive; callback payloads are fetched from the original message and checked against the topic/ACL, not accepted from Telegram. Buttons that share a phone/location, launch apps or perform other unsupported actions remain read-only descriptions. Downloads revalidate every redirect against the existing CDN allowlist. No live calling, cross-account voting, or arbitrary custom emoji ID translation is implemented.

Replies with their own media no longer discard it after rendering the quote. An unaccepted Telegram attachment retains the durable outbox row; a rejected album falls back to individual delivery. Network ambiguity can still produce duplicates on retry; exactly-once delivery is not guaranteed by either messenger.

Live acceptance follow-up: keep the shared MAX account's reaction events (both opcodes), include its own reaction in the aggregate, do not filter inline keyboards, preserve signed CDN URLs and existing PyMax TLS verification, refresh stale document URLs, and normalize incoming audio. Exact live failures in outgoing media, animation conversion and reaction delivery still require server evidence; a unit test is not live certification.

Live log follow-up: explicit video.not.found for a freshly uploaded single voice or video note triggers one alternate local representation (audio file or normal video). No fallback on ambiguous timeout or ordinary/remote video rejection. Native delivery remains preferred; alternate representation is not native-format success. Reaction success now requires matching reactionInfo or readback. Already-voted polls report the existing shared-account vote and refresh without another voting request.

Pilot 0.11.5-indie.2-dev.1 keeps explicit FILE attachments as documents, uses the unified audio path for legacy UNSUPPORTED voice, and informs the topic if a native voice/note had to be represented as an ordinary audio file/video. Separate image tag preserves the previous pilot image.

## dev.2 acceptance candidate

- On explicit native voice rejection, try the original PyMax 2.5.0 voice protocol with re-encoded Opus. Do not send an OGG document instead. Native server acceptance is still a live gate.
- TGS/WebM stickers are converted to actual GIF bytes in a bounded subprocess. MAX receives a GIF document; inline animation playback is a live acceptance gate. Invalid conversion remains pending rather than being sent as an unreadable TGS.
- New Telegram-origin polls are monitored every 20 seconds (up to 10 per sweep, 30 days). Notifications are replies in the original topic, using only voter IDs exposed by non-anonymous MAX polls. For an existing Telegram-origin poll, reply /poll once to register it. This does not modify Telegram's independent native poll counters. Partial voter lists cannot establish all identities or removals. Snapshot persists after successful notification; a crash between delivery and DB commit may duplicate a notice.

GIF conversion verifies multiple frames; the 256px/15fps conversion is intentionally bounded (Telegram sticker duration up to 3 seconds). Both conversion processes have CPU/address-space/time limits; external Lottie image paths are rejected. Debian librlottie0-1 uses the ABI-specific library name librlottie.so.0-1.

## dev.3

Use read-only GET_POLL_UPDATES (306) for poll watches rather than treating MSG_GET as live tally. Report total even when MAX hides per-answer counts; do not infer missing votes. Anonymous identity fields are discarded, and the previous anonymity flag is retained. Telegram-origin /poll registers monitoring and reports results instead of attempting to edit an independent Telegram poll. GIF sticker bytes go through PyMax Photo (GIF MIME) instead of File; actual animation playback and live poll response schema remain acceptance gates. Native voice and text paths unchanged.

### dev.4 deletion pilot

`SYNC_DELETE_MAX_TO_TG=true` mirrors explicit MAX delete events for persisted pairs in the currently bound Telegram topic. Default is notification-only. Bot API rights and deletion age limits apply; batches above 100 MAX IDs remain notification-only. `/rm` with `MAX_ALLOW_MESSAGE_DELETE=true` collects mapped copies before clearing mappings. Ordinary Telegram delete events are not available in Bot API. This pilot does not yet include MTProto, durable deletion retries, or retrospective album-part mapping. These limitations must not be advertised as full automatic two-way deletion.

### dev.5 native MAX-origin polls

Represent compatible incoming MAX polls as native Telegram polls (single/multiple answers), with a refresh button for authoritative MAX results. The Telegram copy is explicitly non-anonymous because Bot API only reports individual answers for non-anonymous bot-created polls. MAX anonymity remains unchanged. One permitted user can submit one vote on behalf of the shared account; the bridge attempts it once, persists the attempt before sending, and stops the local poll after confirmed or already-voted response. A timeout is not retried automatically. Telegram's tally is local, not the MAX tally. Quiz, over-limit or malformed polls use the existing interactive text fallback. Old text polls still work. Native option IDs and source topic are validated before sending; new options added in MAX are not silently mapped to old Telegram indexes. Existing TG-origin poll notifications remain unchanged.

## 1.0.0-rc.1

Release candidate. See README, INSTALL, CONFIGURATION, UPGRADE, SECURITY and CHANGELOG. Automatic reverse deletion is deliberately outside this stable scope; `/rm` remains an explicit operation. Both architecture jobs must pass before publishing stable images.

## 1.0.0-rc.2

MAX animated PHOTO wire fields gif/mp4Url are preserved by PyMax CamelModel. Prefer playable MP4 or GIF; do not acknowledge a static poster as a delivered animation. Keep existing download allowlist/TLS checks. All other live-accepted paths unchanged. Reference for wire format: fighxy/Maxly MessageMapping.kt at 0b9dbc67db656f1b0c85a144b143f8e96379b1f4.

## 1.0.0

Stable release based on accepted RC2. No functional changes after RC2 acceptance. See docs/RELEASE-ACCEPTANCE.md for evidence. Original upstream history and MIT license retained.
