<div align="center">
  <img src="fluxer_notifier/assets/icon.png" alt="Fluxer Message Notifier icon" width="110">
  <h1>Fluxer Message Notifier</h1>
  <p>Monitors Fluxer servers for new messages that match your searches and sends them by email or to Discord.</p>
  <p>
    <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0-5b57e0" alt="License: AGPL-3.0"></a>
    <img src="https://img.shields.io/badge/python-3.11%2B-5b57e0" alt="Python 3.11 or newer">
  </p>
  <p>
    <a href="#features">Features</a> ·
    <a href="#screenshots">Screenshots</a> ·
    <a href="#quick-start">Quick start</a> ·
    <a href="#monitors">Monitors</a> ·
    <a href="#discord">Discord</a> ·
    <a href="#troubleshooting">Troubleshooting</a>
  </p>
</div>

## Features

- Any number of monitors, each with its own search, interval and recipients
- Filters for users, servers, channels, words, attachments, links, mentions and more
- One digest email per monitor instead of one email per message
- Discord posts through webhooks, in addition to email or instead of it
- Replies with the full quoted message, forwards, nicknames, avatars and embedded images
- Custom server emojis as pictures in emails
- Every message is sent once, even when Fluxer finds it late or a delivery fails
- Clear emails when something needs your attention, which you can turn off
- No Python packages to install

## Screenshots

Emails from two monitors: one follows a person, the other a word in all servers.

<p align="center">
  <img src="docs/email-person.png" alt="Email with two messages from one person: a text with a link, and a reply with an image" width="49%">
  <img src="docs/email-word.png" alt="Email with messages from two servers that contain the word release: one with an image, one from a bot" width="49%">
</p>

## Quick start

You need Docker and an email account that can send mail through SMTP. For Gmail, create an App Password.

```bash
cp .env.example .env                                  # then enter the mail settings
mkdir -p config
cp monitors.example.toml config/monitors.toml         # then describe what to monitor
docker compose up -d --build
docker compose logs --tail 100 fluxer-message-notifier
```

The notifier creates its own Fluxer account and joins the servers in `invites`. Some servers hide
channels until an account is verified. Do that once for this account, or set `FLUXER_TOKEN` to use an
account that can already read them. The login is stored in the data volume, so keep that volume.

<details>
<summary>Environment variables</summary>

| Variable | Default | Meaning |
| --- | --- | --- |
| `FLUXER_EMAIL_ADDRESS` / `FLUXER_EMAIL_PASSWORD` | required | Sender account. For Gmail, use an App Password made for this notifier. |
| `FLUXER_EMAIL_TO` | required | Default recipient, or several separated by commas. Also gets error emails. |
| `FLUXER_SMTP_HOST` / `FLUXER_SMTP_PORT` | `smtp.gmail.com` / `587` | SMTP server. Port 465 uses TLS from the start, any other port STARTTLS. |
| `FLUXER_TOKEN` | empty | Session token of an existing Fluxer account. Empty: the notifier creates its own account. |
| `POLL_INTERVAL_SECONDS` | `10800` | Seconds between checks when `monitors.toml` has no `interval`, at most `518400` (6 days). Edits of that file are noticed at the latest after this time. |
| `TZ` | `UTC` (Compose: `Europe/Bratislava`) | Time zone of the times in emails. |
| `FLUXER_CONFIG_DIR` | `./config` | Compose only: folder with `monitors.toml`. |
| `FLUXER_DATA_VOLUME` | `fluxer-message-notifier-data` | Compose only: name of the state volume. |
| `FLUXER_MONITORS_FILE` | `monitors.toml` (Compose: in the folder) | Monitors file. |
| `FLUXER_STATE_FILE` | `data/state.json` (Compose: in the volume) | State file. |

</details>

<details>
<summary>Deploy with Portainer</summary>

Deploy this repository as a Git-backed stack and enter the variables above as the stack environment. Put
`monitors.toml` in a folder on the Docker host and set `FLUXER_CONFIG_DIR` to its absolute path. Everyone
on the host must be able to read the file (`chmod 644`), because the container has no special rights.

</details>

<details>
<summary>Run without Docker</summary>

Requires Python 3.11 or newer. On Windows, also install `tzdata` for time zones.

```bash
python3 -m fluxer_notifier --env-file .env --loop         # keep running
python3 -m fluxer_notifier --env-file .env                # check all monitors once
python3 -m fluxer_notifier --env-file .env --dry-run out  # write emails and posts to out/, send nothing
```

</details>

## Monitors

`monitors.toml` lists what to monitor. Edits apply at the next check, or at once after a restart.

```toml
invites = ["abc123"]     # servers to join
interval = "3 hours"     # time between checks

[[monitor]]
name = "Workshop | New messages from Ada"  # the email subject
users = ["1234567890123456789"]            # Ada
servers = ["9876543210987654321"]          # Workshop

[[monitor]]
name = "Release news with pictures"
contains = ["release", "new version"]
has = ["image", "video"]
interval = "15 minutes"
```

A message must match every filter of a monitor. In a list, one matching value is enough. The second
monitor finds messages that contain "release" or "new version" and have an image or a video.

To get an ID, turn on developer mode in Fluxer and copy it from the context menu of a user, channel or
server.

<details>
<summary>All filters</summary>

| Filter | Matches messages |
| --- | --- |
| `servers` | in these servers. Without it: every server the account has joined. |
| `users`, `exclude_users` | from these user IDs. |
| `author_types`, `exclude_author_types` | from a `user`, `bot` or `webhook`. |
| `channels`, `exclude_channels` | in these channel IDs. `channels` needs exactly one server. |
| `contains` | with one of these words or phrases. Whole words, upper or lower case. |
| `contains_all` | with all of these words or phrases. |
| `exclude_contains` | without any of these words or phrases, also in forwarded text and in bot messages. Whole words: `leak` excludes "leak's" but not "leaks". |
| `has`, `exclude_has` | with an `image`, `video`, `sound`, `file`, `link`, `embed` or `sticker`, or that are a `forward`. |
| `has_all` | with all of these. |
| `mentions`, `exclude_mentions` | that mention these user IDs. |
| `mention_everyone` | `true`: only messages that mention everyone. `false`: only others. |
| `pinned` | `true`: only pinned messages. `false`: only others. |
| `link_hosts`, `exclude_link_hosts` | with links to these exact hosts. `youtube.com` does not include `www.youtube.com` or `youtu.be`. |
| `file_types`, `exclude_file_types` | with files of these types, such as `pdf`. |
| `file_names`, `exclude_file_names` | with files of exactly these names. |
| `embed_types`, `exclude_embed_types` | with an `article`, `image` or `video` link preview. |
| `embed_providers`, `exclude_embed_providers` | with previews from these sites, such as `YouTube`. Upper and lower case matter. |

Some lists need one search per value, and every combination of them counts. A monitor can use up to 25
searches per server.

</details>

<details>
<summary>All other settings</summary>

For the whole file, above the first `[[monitor]]`:

| Setting | Meaning |
| --- | --- |
| `invites` | Invite codes of servers to join. |
| `interval` | Time between checks, from `"5 minutes"` to `"6 days"`. |
| `discord_name` | Sender of the Discord posts. Default: `"Fluxer Monitor"`. |
| `failure_emails` | `false`: no emails about failures. They are still in the container log. |

For one monitor:

| Setting | Meaning |
| --- | --- |
| `name` | Required. The email subject; the number of messages is added to it. |
| `email_to` | One or more recipients of this monitor's emails, instead of `FLUXER_EMAIL_TO`. They see each other's addresses. |
| `email` | `false`: this monitor sends no emails, only Discord posts. |
| `discord_webhooks` | One or more Discord webhooks that get this monitor's messages. |
| `discord_name` | Sender of this monitor's Discord posts, instead of the name for the whole file. |
| `interval` | Time between checks, from `"5 minutes"` to `"6 days"`, instead of the interval of the whole file. |

</details>

<details>
<summary>What happens when you change a monitor</summary>

- **New monitor or server:** it starts with messages posted from now on.
- **Changed filters:** they apply to messages posted since the last check.
- **New name:** the monitor continues where it was, unless you change its filters at the same time.

After a new monitor or changed filters, one email shows how many messages of the last 7 days match. So
you can see whether the filters do what you want.

</details>

## Discord

In the settings of a Discord channel, open **Integrations**, **Webhooks**, **New Webhook** and copy its URL.
Add it to a monitor:

```toml
discord_webhooks = ["https://discord.com/api/webhooks/123/abc"]
discord_name = "Release news"    # optional
email = false                    # optional: no emails from this monitor
```

A short first post shows that the webhook works. Only messages from then on are posted.

- A monitor can post to several webhooks, and several monitors can share one.
- For a thread, add `?thread_id=` and the thread's ID to the URL.
- To use another icon, change it in the webhook's settings in Discord.
- Keep the URL secret. Whoever has it can post in the channel.

## Troubleshooting

When something fails, you get an email that says what is affected and what to do, at most once a day for
the same failure. Outages are emailed only when they last longer than 3 hours. To turn these emails off,
set `failure_emails = false`.

| In the log | Meaning |
| --- | --- |
| `no new messages` | Normal. `checked 0 of 2 monitor(s)` means that none was due. |
| `INDEXING` | Fluxer is rebuilding its search index. A retry catches up. |

## Support this project

<p align="center"><sub><sub>
  <a href="https://github.com/sponsors/NightMean"><img src="https://raw.githubusercontent.com/NightMean/NightMean/main/assets/sponsors/sponsor-github.png" width="184" height="37" alt="Sponsor NightMean on GitHub"></a>
  <a href="https://www.buymeacoffee.com/nightmean"><img src="https://raw.githubusercontent.com/NightMean/NightMean/main/assets/sponsors/sponsor-buy-me-a-coffee.png" width="132" height="37" alt="Buy me a coffee"></a>
  <a href="https://ko-fi.com/nightmean"><img src="https://raw.githubusercontent.com/NightMean/NightMean/main/assets/sponsors/sponsor-ko-fi.png" width="184" height="37" alt="Support me on Ko-fi"></a>
</sub></sub></p>

## Credits

- [Fluxer](https://github.com/fluxerapp/fluxer) (AGPL-3.0-or-later), the chat app that this project works
  with, and the source of the emoji names and default avatars in `fluxer_notifier/assets/`. This project is
  not affiliated with it.

## License

[AGPL-3.0-or-later](LICENSE), Copyright (C) 2026 NightMean
