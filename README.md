<h1 align="center">Fluxer Message Notifier</h1>

<p align="center">Emails you when selected users post in a Fluxer community, in every channel the notifier's account can read.</p>

## What it does

Every three hours (configurable) the notifier searches the watched communities for messages by
the configured user IDs and sends one digest email per user and community:

- Messages are listed newest first with channel, time, author avatar and nickname, and a link
  that opens the message in Fluxer.
- Replies quote the full message they answer, and forwards show the forwarded text and files.
- Attached images are embedded in the email, so they stay visible. Large ones are resized to 1200
  pixels wide. Clicking an image opens the message.
- Other files, spoilers and explicit images are linked. Fluxer's file links expire after about
  24 hours; message links do not.
- Every message is emailed once, also when Fluxer's search index publishes it late.
- Large runs are split into numbered emails, small enough that Gmail does not cut them off.

When you add a user or community, messages from before that moment are not emailed. You get one
"Fluxer monitor active" email that lists what is now being watched.

## Run with Docker Compose

```bash
cp .env.example .env
# Edit .env: user IDs, a community invite and the mail settings.
docker compose up -d --build
docker compose logs --tail 100 fluxer-message-notifier
```

The container polls at startup and then at every interval. It becomes healthy after the first
successful poll, and unhealthy when no poll has succeeded for the interval plus one hour. A failed
poll is retried after 5 minutes, then at growing delays up to the interval.

For Portainer, deploy this repository as a Git-backed stack and enter the same variables as the
stack environment. Portainer shows those values to anyone who can view the stack configuration.

## Configuration

Settings are environment variables. The notifier validates them at startup and lists every problem.

| Variable | Default | Meaning |
| --- | --- | --- |
| `FLUXER_USER_IDS` | required | Users to watch: `ID` or `ID:Label`, comma separated, up to 100. |
| `FLUXER_GUILD_IDS` | empty | Communities to watch: `ID` or `ID:Label`, comma separated. |
| `FLUXER_INVITES` | empty | Invite codes of communities to join and watch, comma separated. |
| `FLUXER_TOKEN` | empty | Session token of an existing Fluxer account. See [Account](#account). |
| `FLUXER_EMAIL_ADDRESS` / `FLUXER_EMAIL_PASSWORD` | required | Sender account. For Gmail, use an App Password made for this notifier. |
| `FLUXER_EMAIL_TO` | required | Recipient, or several separated by commas. |
| `FLUXER_SMTP_HOST` / `FLUXER_SMTP_PORT` | `smtp.gmail.com` / `587` | SMTP server. Port 465 uses TLS from the start, any other port STARTTLS. |
| `POLL_INTERVAL_SECONDS` | `10800` | Seconds between polls. |
| `TZ` | `UTC` (Compose: `Europe/Bratislava`) | Time zone of the times in emails. |
| `FLUXER_STATE_FILE` | `data/state.json` (Compose: in the volume) | State file. |
| `FLUXER_DATA_VOLUME` | `fluxer-message-notifier-data` | Compose only: name of the state volume. |

Labels appear in the email subject: `Community label | New messages from User label (3)`. Without
a label, the subject uses the community name and username.

With neither `FLUXER_GUILD_IDS` nor `FLUXER_INVITES`, the notifier watches every community its
account has joined.

To get an ID, turn on developer mode in Fluxer and copy it from the user's or community's context
menu. A community ID is also the first number in a message link:
`https://fluxer.com/channels/<community>/<channel>/<message>`.

## Account

The notifier reads messages through a normal Fluxer account:

- With `FLUXER_TOKEN`, it uses that account and never creates one.
- Without it, the first poll registers an instant account, solves Fluxer's ALTCHA proof of work
  and stores the session token in the state file.

Some communities hide channels until an account has a confirmed email or passes their own
verification. Do that once for the notifier's account; it only sees what the account can read.
Channel threads are not searched.

## Run without Docker

Requires Python 3.11 or newer and no packages. On Windows, also install `tzdata` for time zones.

```bash
python3 -m fluxer_notifier --env-file .env            # poll once
python3 -m fluxer_notifier --env-file .env --loop     # poll repeatedly
python3 -m fluxer_notifier --env-file .env --dry-run out
```

`--dry-run` writes the emails it would send to `out/` as `.eml` files. It sends nothing and leaves
the state unchanged, so you can check a new configuration.

## State

The state file holds the session token, the watched user and community pairs, and the IDs of
emailed messages. Keep it private and persistent: without it, the notifier registers a new account
and starts over. State written by the earlier single-user version is converted when it is loaded.

## Troubleshooting

| Symptom | Meaning |
| --- | --- |
| `no new messages` in the log | Normal. |
| `INDEXING` in the log | Fluxer is rebuilding its search index. A retry catches up. |
| `cannot read state file` in the log or email | The state file is damaged. Restore it, or delete it to start over with a new account. |
| "Fluxer monitor lost access to community" email | The account left the community or can no longer see it. Check its membership and verification. |
| "Fluxer monitor auth failure" email | Fluxer rejected the session token and the notifier has no other account. |
| "Fluxer monitor uses a new account" email | The stored token was rejected and a new account was registered. Verify it in each community, or set `FLUXER_TOKEN`. |

The same kind of failure is emailed at most once per 24 hours. Network errors, Fluxer server errors
and index rebuilds are emailed only when they last longer than 3 hours.

## Development

```bash
python3 -m unittest
```

Default avatars and the emoji map in `fluxer_notifier/assets/` come from the Fluxer project
(AGPL-3.0-or-later).
