<div align="center">
  <img src="fluxer_notifier/assets/icon.png" alt="Fluxer Message Notifier icon" width="110">
  <h1>Fluxer Message Notifier</h1>
  <p>Monitors Fluxer servers for new messages that match your searches and sends them by email or to Discord.</p>
  <p>
    <a href="https://github.com/NightMean/Fluxer-Message-Notifier/releases/latest"><img src="https://img.shields.io/github/v/release/NightMean/Fluxer-Message-Notifier?color=5b57e0" alt="Latest release"></a>
    <a href="https://github.com/NightMean/Fluxer-Message-Notifier/releases"><img src="https://img.shields.io/github/downloads/NightMean/Fluxer-Message-Notifier/total?color=5b57e0" alt="Downloads"></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0-5b57e0" alt="License: AGPL-3.0"></a>
    <img src="https://img.shields.io/badge/python-3.11%2B-5b57e0" alt="Python 3.11 or newer">
  </p>
  <p>
    <a href="#features">Features</a> ·
    <a href="#screenshots">Screenshots</a> ·
    <a href="#requirements">Requirements</a> ·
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

<p align="center">
  <img src="docs/email-person.png" alt="Email with two messages from one person: a text with a link, and a reply with an image" width="49%">
  <img src="docs/email-word.png" alt="Email with messages from two servers that contain the word release: one with an image, one from a bot" width="49%">
</p>

## Requirements

- **Docker** with Compose 2.23.1 or newer, or Python 3.11 or newer.
- **An email account** that can send mail through SMTP. Gmail needs an
  [App Password](https://myaccount.google.com/apppasswords) instead of your normal password.
- **An invite** to each Fluxer server that you want to monitor.

> [!NOTE]
> You do not need a Fluxer account. The notifier creates its own and joins the servers with your invites. By
> running it, you accept [Fluxer's terms](https://fluxer.com/terms) for that account.

Members of the server see this account as `notifier` with four digits, such as `notifier4821`. To choose
another name, set `account_name` before the first start.

> [!IMPORTANT]
> The notifier only reads messages. It never writes, reacts, or accepts the rules of a server. If a server
> hides its channels until you accept its rules or verify yourself, do that by hand with your own account,
> and let the notifier use that account.

<details>
<summary>Use your own Fluxer account</summary>

1. Open [fluxer.com](https://fluxer.com) in a private browser window and sign in. A second account, only for
   the notifier, is the safest choice.
2. Join the server and complete its steps until you can read the channels.
3. Press <kbd>F12</kbd>, open the **Network** tab, and click any channel in Fluxer.
4. Select a request to `/api/v1/`. Under **Request Headers**, copy the value of `Authorization`.
5. Set it as `FLUXER_TOKEN`, next to the email settings.
6. Close the window without signing out. Signing out makes the token invalid.

**Keep the token secret.** It gives full access to the account.

</details>

## Quick start

1. Download the file that ends in `docker-compose.yml` from the
   [latest release](https://github.com/NightMean/Fluxer-Message-Notifier/releases/latest)
   and save it as `docker-compose.yml`.
2. Open it and enter your email settings, your invites and [what to monitor](#monitors).
3. Start it in the same folder:

   ```bash
   docker compose up -d
   ```

An email tells you that the notifier is running. From then on, you get the new messages.

To update to the newest version, run `docker compose up -d --build`.

> [!NOTE]
> After you change the file, run `docker compose up -d --force-recreate`. Without `--force-recreate`, Docker
> ignores changed monitors.

<details>
<summary>Run without Docker</summary>

On Windows, also install `tzdata` for time zones.

```bash
git clone https://github.com/NightMean/Fluxer-Message-Notifier.git
cd Fluxer-Message-Notifier
cp .env.example .env                              # then enter the email settings
mkdir -p config
cp monitors.example.toml config/monitors.toml     # then describe what to monitor
python3 -m fluxer_notifier --env-file .env --loop
```

Leave out `--loop` to check once. Use `--dry-run out` instead to write the emails to the folder `out` and
send nothing.

</details>

<details>
<summary>All environment variables</summary>

| Variable | Default | Meaning |
| --- | --- | --- |
| `FLUXER_EMAIL_ADDRESS`, `FLUXER_EMAIL_PASSWORD` | required | The account that sends the emails. |
| `FLUXER_EMAIL_TO` | required | Who gets the emails. Separate several addresses with commas. |
| `FLUXER_SMTP_HOST`, `FLUXER_SMTP_PORT` | `smtp.gmail.com`, `587` | The mail server. Port 465 uses TLS from the start, any other port STARTTLS. |
| `FLUXER_TOKEN` | empty | Login of your own Fluxer account. Empty: the notifier creates an account. |
| `TZ` | `UTC` | Time zone of the times in emails. |

</details>

## Monitors

Each `[[monitor]]` is one search with its own emails. It needs a name and at least one filter.

### Monitor configuration

```toml
# Simple: every message from one person in one server
[[monitor]]
name = "New messages from Ada"
servers = ["9876543210987654321"]
users = ["1234567890123456789"]

# Advanced: pictures and videos about a release, from two channels
[[monitor]]
name = "Release news with pictures"
servers = ["9876543210987654321"]
channels = ["1111111111111111111", "2222222222222222222"]    # only in these two channels
contains = ["release", "new version"]                        # one of these words or phrases
has = ["image", "video"]                                     # and an image or a video
exclude_contains = ["rumor", "leak"]                         # but none of these words
exclude_users = ["3333333333333333333"]                      # not from this user
exclude_author_types = ["bot", "webhook"]                    # and not from bots
interval = "15 minutes"                                      # check more often than the others
email_to = ["me@example.com", "friend@example.com"]          # instead of FLUXER_EMAIL_TO
```

A message must match every filter. In a list, one matching value is enough.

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

| Setting | Default | Meaning |
| --- | --- | --- |
| `invites` | none | Invite codes of servers to join. |
| `account_name` | `notifier` and four digits | Name of the Fluxer account that the notifier creates, at most 32 characters. An account that exists already keeps its name. |
| `interval` | `"3 hours"` | Time between checks, from `"5 minutes"` to `"6 days"`. |
| `discord_name` | `"Fluxer Monitor"` | Sender of the Discord posts. |
| `start_messages` | `true` | Say by email and in Discord that a new or changed monitor is running. |
| `failure_emails` | `true` | Email `FLUXER_EMAIL_TO` when something fails. |
| `outage_email_after` | `"3 hours"` | How long an outage must last before it is emailed. |
| `failure_email_every` | `"1 day"` | How often the same failure is emailed again. |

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

### Find the IDs

1. In Fluxer, open **User settings**, then **Advanced**, and turn on **Developer mode**.
2. Right-click a user, a channel or a server and choose **Copy user ID**, **Copy channel ID** or
   **Copy community ID**. Fluxer calls a server a community.

### Change a monitor later

You can edit, add and remove monitors at any time. You do not get old messages again.

- **Add a monitor or a server:** you get the messages posted from then on.
- **Change the filters:** the new filters apply to messages posted since the last check.
- **Rename a monitor:** it continues where it was. Change its filters in a separate step, or it counts as a
  new monitor.

After you add something or change filters, the start message shows how many messages of the last 7 days
match. Use it to check your filters.

## Discord

A monitor can post its messages to Discord channels, in addition to emails or instead of them. You need the
**Manage Webhooks** permission in the Discord server.

1. In Discord, open the settings of the channel, then **Integrations** and **Webhooks**.
2. Click **New Webhook**, then **Copy Webhook URL**.
3. Add the URL to a monitor:

   ```toml
   [[monitor]]
   name = "Release news"
   contains = ["release"]
   discord_webhooks = ["https://discord.com/api/webhooks/123/abc"]
   discord_name = "Release news"    # optional: the sender's name
   email = false                    # optional: only Discord, no emails
   ```

4. Run `docker compose up -d --force-recreate`.

- **Several channels:** list several URLs. Several monitors can also share one.
- **Thread:** add `?thread_id=` and the thread's ID to the URL.
- **Icon:** change it in the webhook's settings in Discord.

> [!WARNING]
> Keep the webhook URL secret. Whoever has it can post in the channel.

## Troubleshooting

When something fails, you get an email that says what is affected and what to do. Set when and how often
above the first `[[monitor]]`:

```toml
failure_emails = true             # false: failures are only in the log
outage_email_after = "3 hours"    # shorter outages are only in the log
failure_email_every = "1 day"     # how often the same failure is emailed again
```

To read the log, run `docker compose logs --tail 100`.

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
