# Encrypted activity logs

This is an additive subsystem. It does not modify the bot's existing commands
or functions. The bot stores only ciphertext; the PIN never reaches Render or
MongoDB.

## Flow

```
User's app --POST encrypted batch--> /api/activity/ingest --> MongoDB
Admin Telegram --/activity export--> encrypted .hhlog file
Admin app --import .hhlog + PIN--> decrypt in memory -> pretty viewer
```

## Bot setup

Set this on Render (optional; defaults to `hh-activity-v1`):

```
ACTIVITY_INGEST_TOKEN=hh-activity-v1
```

Endpoints:

- `POST /api/activity/ingest` — encrypted batches. Requires the
  `X-Activity-Token` header when `ACTIVITY_INGEST_TOKEN` is set.
- No public read endpoint. Export is Telegram-admin-only.

Telegram commands (admin only):

- `/activity` — batch/install counts and storage size.
- `/activity export` — sends all encrypted batches as one `.hhlog` file.
- `/activity export 2026-12-07` — exports one day.
- `/activity clear` — asks for confirmation.
- `/activity clear confirm` — deletes stored batches.

## App build

The app's defaults are:

- PIN: `729415`
- Ingest token: `hh-activity-v1`
- URL: `https://telegram-bot-7q2u.onrender.com/api/activity/ingest`

Override at build time:

```
flutter build apk --release \
  --dart-define=HH_ACTIVITY_PIN=729415 \
  --dart-define=HH_ACTIVITY_TOKEN=hh-activity-v1
```

Every build must use the same PIN; the PIN is only used to encrypt/decrypt and
is never uploaded.

## Retention

- The first time the real app is opened, a mandatory disclosure is shown.
  Choosing **Exit** closes the app and marks the install as declined; later
  launches exit immediately. Choosing **Agree & continue** records the
  acknowledgement and never prompts again.
- The app records events locally, uploads once per calendar day, then deletes
  the rows it successfully uploaded.
- The bot keeps batches until `/activity clear confirm` is used.
- The app viewer keeps decrypted events in memory only; closing the screen
  discards them.

## Security note

A 6-digit PIN is convenient but not strong against an offline brute-force
attack if the encrypted file itself leaks. The encryption protects logs at rest
and in transit; it is not a substitute for a long passphrase.
