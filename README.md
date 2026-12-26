<div align="center">
  <img src="fluxer_notifier/assets/icon.png" alt="Fluxer Message Notifier icon" width="110">
  <h1>Fluxer Message Notifier</h1>
  <p>Sends you new messages from Fluxer servers that match your searches, by email or to Discord.</p>
  <p>
    <a href="#run-with-docker-compose">Run with Docker Compose</a> ·
    <a href="#monitors">Monitors</a> ·
    <a href="#discord">Discord</a> ·
    <a href="#settings">Settings</a> ·
    <a href="#troubleshooting">Troubleshooting</a>
  </p>
</div>

## What it does

You define any number of monitors. Each one is a Fluxer message search, for example "messages from
these users", "messages that mention a release and have an image", or both. Every three hours, or at
an interval that you set per monitor, the notifier runs the searches and sends one digest email per
monitor that has new messages:

- Messages are listed newest first with channel, time, author avatar and nickname, and a link
  that opens the message in Fluxer.
- Replies quote the full message they answer and name its files, and forwards show the forwarded text and files.
- Attached images are embedded in the email, so they stay visible. Large ones are resized to 1200
  pixels wide. Clicking an image opens the message.
- Other files, spoilers and explicit images are linked. Fluxer's file links expire after about
  24 hours; message links do not.
- A monitor emails every message once, also when Fluxer's search index publishes it late. A
  message that matches two monitors is in both emails.
- A monitor can also post to Discord channels, in addition to the email or instead of it. See
  [Discord](#discord).
- Large runs are split into numbered emails, small enough that Gmail does not cut them off.

## Run with Docker Compose

```bash
cp .env.example .env
# Edit .env: the mail settings.
mkdir -p config
cp monitors.example.toml config/monitors.toml
# Edit config/monitors.toml: what to monitor.
docker compose up -d --build
docker compose logs --tail 100 fluxer-message-notifier
```

The container checks each monitor at its interval, also across restarts. The log says when the next
check is. The container becomes healthy after the first successful poll, and unhealthy when no poll has
succeeded for `POLL_INTERVAL_SECONDS` plus one hour. A failed check is retried after 5 minutes, then
at growing delays up to `POLL_INTERVAL_SECONDS`. Other monitors keep their interval.

For Portainer, deploy this repository as a Git-backed stack and enter the same variables as the
stack environment. Put `monitors.toml` in a folder on the Docker host and set `FLUXER_CONFIG_DIR` to
its absolute path. The file must be readable by everyone on the host (`chmod 644`), because the
container has no special rights. Portainer shows those values to anyone who can view the stack configuration.

## Monitors

`monitors.toml` lists the monitors:

```toml
invites = ["abc123"]     # servers to join
interval = "3 hours"     # time between checks

[[monitor]]
name = "Workshop | New messages from Ada"  # the email subject
users = ["1234567890123456789"]            # Ada
servers = ["9876543210987654321"]          # Workshop
interval = "15 minutes"

[[monitor]]
name = "Release news with pictures"
contains = ["release", "new version"]
has = ["image", "video"]
email_to = ["someone.else@example.com", "another@example.com"]
discord_webhooks = ["https://discord.com/api/webhooks/123/abc"]
```

- A message must match **every setting** of the monitor.
- In a list, **one matching value is enough**. The second monitor finds messages that contain
  "release" or "new version", and that have an image or a video.
- A setting that you leave out matches everything.
- `invites`, `interval` and `discord_name` above the first `[[monitor]]` are for the whole file.

The file is read at every check, so edits need no restart. To apply them at once, restart the
container. A mistake in it stops all monitors and
sends an email that lists every problem.

| Setting | Matches messages |
| --- | --- |
| `name` | Required. The email subject; the number of messages is added to it. |
| `servers` | in these servers. Without it: every server the account has joined. |
| `email_to` | One or more recipients of this monitor's emails, instead of `FLUXER_EMAIL_TO`. They see each other's addresses. |
| `email` | `false`: this monitor sends no emails, only Discord posts. |
| `discord_webhooks` | One or more Discord webhooks that get this monitor's messages. See [Discord](#discord). |
| `discord_name` | Sender of this monitor's Discord posts, instead of the name for the whole file. |
| `interval` | Time between checks, from `"5 minutes"` to `"6 days"`, instead of the interval of the whole file. |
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

Some lists need one search per value, and every combination of them counts. A monitor can use up to
25 searches per server.

Checks more often than every three hours look at recent messages only. Every three hours the last 7
days are searched again, which finds messages that Fluxer's search index published late.

To get an ID, turn on developer mode in Fluxer and copy it from the context menu of the user,
channel or server. Message links contain IDs too:
`https://fluxer.com/channels/<server>/<channel>/<message>`.

When you change the file:

- **New monitor, or new server in one:** it starts with messages posted from now on.
- **Changed filters:** they apply to messages posted since the last check.
- **New name:** the monitor continues where it was, unless you change its filters at the same time.
  Two monitors can also swap names.

After a new monitor or changed filters you get one "Fluxer monitor active" email. It shows how many
messages of the last 7 days match, so you can see whether the filters do what you want. "Up to" means
that the number can include duplicates or messages that `exclude_contains` removes.

## Discord

1. In Discord, open the settings of the channel, then **Integrations**, **Webhooks**, **New Webhook**, and
   copy the webhook's URL.
2. Add it to the monitor:

   ```toml
   discord_webhooks = ["https://discord.com/api/webhooks/123/abc"]
   ```

At the next check, or at once after a restart, the channel gets a short post that shows the webhook
works and links to what is monitored in Fluxer. New messages follow as embeds, oldest first, with the
author, quoted reply, text, images and file links. The channel, server and time are below. The author's
name opens the message in Fluxer.

- Posts come from "Fluxer Monitor". To change the name, set `discord_name` above the first `[[monitor]]`,
  or in a monitor for its posts only.
- Monitors can use the same webhook, for example each with its own `discord_name`.
- A webhook without an icon gets the notifier's icon. To use another one, set it in Discord before you
  add the webhook here, or at any time later.
- Several webhooks are separated by commas. Each one, and the email, gets every message once, also when
  another one fails.
- For a thread, add `?thread_id=` and the thread's ID to the URL.
- Messages from before you added a webhook are not posted.
- Failures are reported by email, also with `email = false`.
- Keep the URL secret: whoever has it can post in the channel.

## Settings

Environment variables, validated at startup:

| Variable | Default | Meaning |
| --- | --- | --- |
| `FLUXER_EMAIL_ADDRESS` / `FLUXER_EMAIL_PASSWORD` | required | Sender account. For Gmail, use an App Password made for this notifier. |
| `FLUXER_EMAIL_TO` | required | Default recipient, or several separated by commas. Also gets error emails. |
| `FLUXER_SMTP_HOST` / `FLUXER_SMTP_PORT` | `smtp.gmail.com` / `587` | SMTP server. Port 465 uses TLS from the start, any other port STARTTLS. |
| `FLUXER_TOKEN` | empty | Session token of an existing Fluxer account. See [Account](#account). |
| `POLL_INTERVAL_SECONDS` | `10800` | Seconds between checks when `monitors.toml` has no `interval`, at most `518400` (6 days). Edits of that file are noticed at the latest after this time. |
| `TZ` | `UTC` (Compose: `Europe/Bratislava`) | Time zone of the times in emails. |
| `FLUXER_CONFIG_DIR` | `./config` | Compose only: folder with `monitors.toml`. |
| `FLUXER_DATA_VOLUME` | `fluxer-message-notifier-data` | Compose only: name of the state volume. |
| `FLUXER_MONITORS_FILE` | `monitors.toml` (Compose: in the folder) | Monitors file. |
| `FLUXER_STATE_FILE` | `data/state.json` (Compose: in the volume) | State file. |

## Account

The notifier reads messages through a normal Fluxer account:

- With `FLUXER_TOKEN`, it uses that account and never creates one.
- Without it, the first poll registers an instant account, solves Fluxer's ALTCHA proof of work
  and stores the session token in the state file.
- When Fluxer rejects the stored token, you get an email. After 6 hours of rejections the notifier
  registers a new account. The old token stays in the state file under `previous_accounts`.

Some servers hide channels until an account has a confirmed email or passes their own
verification. Do that once for the notifier's account; it only sees what the account can read.
Channel threads are not searched.

## Run without Docker

Requires Python 3.11 or newer and no packages. On Windows, also install `tzdata` for time zones.
Prepare `.env` and `config/monitors.toml` as for Docker Compose, then:

```bash
python3 -m fluxer_notifier --env-file .env            # check all monitors once
python3 -m fluxer_notifier --env-file .env --loop     # keep running
python3 -m fluxer_notifier --env-file .env --dry-run out
```

`--dry-run` writes the emails it would send to `out/` as `.eml` files, and Discord posts as `.json` files. It sends nothing and leaves
the state unchanged. It does not use invites either. For a new monitor this is the email with its number of matches.

## State

The state file holds the session token, and for each monitor its progress and the IDs of sent
messages. Keep it private and persistent: without it, the notifier registers a new account and
starts over.

## Troubleshooting

| Symptom | Meaning |
| --- | --- |
| `no new messages` in the log | Normal. `checked 0 of 2 monitor(s)` means that none was due. |
| `INDEXING` in the log | Fluxer is rebuilding its search index. A retry catches up. |

When something fails, you get an email that says what is affected and what to do. Its technical details
are in the container log. The same failure is emailed at most once per 24 hours. Network errors,
temporary mail and Fluxer server errors, and index rebuilds are emailed only when they last longer than
3 hours.

## Development

```bash
python3 -m unittest
```

Default avatars and the emoji map in `fluxer_notifier/assets/` come from the Fluxer project
(AGPL-3.0-or-later).
