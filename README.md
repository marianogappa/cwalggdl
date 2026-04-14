# cwalggdl

Small CLI to download replay files from a cwal.gg player page.

## What it does

- Accepts a player URL like `https://cwal.gg/players/gateway/30/player/llIlIlIIIIIlII1`
- Fetches replay links via cwal's backing API (no browser automation)
- Downloads replays with retry and light throttling
- Defaults to at most **100** replays per URL

## Requirements

- Python 3.9+

## Usage

Dry run:

```bash
python3 cwal_replay_dl.py \
  --player-url "https://cwal.gg/players/gateway/30/player/llIlIlIIIIIlII1" \
  --dry-run
```

Download (default max 100):

```bash
python3 cwal_replay_dl.py \
  --player-url "https://cwal.gg/players/gateway/30/player/llIlIlIIIIIlII1"
```

Custom max and output directory:

```bash
python3 cwal_replay_dl.py \
  --player-url "https://cwal.gg/players/gateway/30/player/llIlIlIIIIIlII1" \
  --max-replays 250 \
  --out-dir "./my-replays"
```

## Notes

- Replays are stored under `replays/<gateway>-<alias>` by default.
- Resume state is stored in `.downloaded_ids.json` in the output directory.

## Flags

- `--player-url` (required): cwal player URL.
- `--out-dir`: output directory (default: `replays/<gateway>-<alias>`).
- `--max-replays`: max replays per URL (default: `100`).
- `--page-size`: metadata page size (default: `50`).
- `--max-pages`: optional safety cap on fetched pages.
- `--request-delay-ms`: delay between metadata requests (default: `700`).
- `--download-delay-ms`: delay between replay downloads (default: `300`).
- `--timeout-sec`: HTTP timeout in seconds (default: `30`).
- `--dry-run`: list discovered replay URLs without downloading.
- `--verbose`: print progress and retry logs.
