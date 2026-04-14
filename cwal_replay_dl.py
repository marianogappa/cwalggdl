#!/usr/bin/env python3
"""Download cwal.gg replays for a player URL with safe throttling."""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from pathlib import Path
from typing import Any
from urllib import error, parse, request


SUPABASE_BASE = "https://xmploueumzkrdvapbyfs.supabase.co/rest/v1"
# Public anon key used by cwal-related clients.
SUPABASE_ANON_KEY = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6InhtcGxvdWV1bXprcmR2YXBieWZzIiwicm9sZSI6ImFub24iLCJpYXQiOjE2NzI4ODY5MTQsImV4cCI6MTk4ODQ2MjkxNH0."
    "p8Jkm2fnFzzy7YYdCs0NVjBdqLmUzvBFJjdf3V0bHuo"
)
DEFAULT_HEADERS = {
    "apikey": SUPABASE_ANON_KEY,
    "Authorization": f"Bearer {SUPABASE_ANON_KEY}",
    "Accept": "application/json",
}


def parse_player_url(player_url: str) -> tuple[int, str]:
    match = re.search(r"/players/gateway/(\d+)/player/([^/?#]+)", player_url)
    if not match:
        raise ValueError(
            "Could not parse player URL. Expected format: "
            "https://cwal.gg/players/gateway/<gateway>/player/<alias>"
        )
    gateway = int(match.group(1))
    alias = parse.unquote(match.group(2))
    return gateway, alias


def build_url(path: str, params: dict[str, Any]) -> str:
    encoded = parse.urlencode(params, safe=".*,:()")
    return f"{SUPABASE_BASE}{path}?{encoded}"


def sleep_with_jitter(delay_ms: int) -> None:
    if delay_ms <= 0:
        return
    base = delay_ms / 1000.0
    jitter = base * 0.2
    time.sleep(max(0.0, base + random.uniform(-jitter, jitter)))


def request_json(
    url: str,
    timeout_sec: int,
    retries: int = 5,
    verbose: bool = False,
) -> Any:
    backoff = 1.0
    for attempt in range(1, retries + 1):
        req = request.Request(url, headers=DEFAULT_HEADERS)
        try:
            with request.urlopen(req, timeout=timeout_sec) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except error.HTTPError as exc:
            transient = exc.code == 429 or 500 <= exc.code < 600
            if not transient or attempt == retries:
                raise
            if verbose:
                print(
                    f"[warn] request failed with HTTP {exc.code}; retrying in {backoff:.1f}s",
                    file=sys.stderr,
                )
        except error.URLError:
            if attempt == retries:
                raise
            if verbose:
                print(
                    f"[warn] network error; retrying in {backoff:.1f}s",
                    file=sys.stderr,
                )
        time.sleep(backoff)
        backoff *= 2
    raise RuntimeError("unreachable")


def resolve_aurora_id(alias: str, gateway: int, timeout_sec: int, verbose: bool) -> int | None:
    profile_url = build_url(
        "/player_profile_view",
        {
            "select": "*",
            "alias": f"eq.{alias}",
            "gateway": f"eq.{gateway}",
        },
    )
    data = request_json(profile_url, timeout_sec=timeout_sec, verbose=verbose)
    if not isinstance(data, list) or not data:
        return None
    value = data[0].get("battlenet_account")
    if value is None:
        return None
    return int(value)


def fetch_matches(
    alias: str,
    gateway: int,
    aurora_id: int | None,
    page_size: int,
    max_pages: int | None,
    max_replays: int,
    request_delay_ms: int,
    timeout_sec: int,
    verbose: bool,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    offset = 0
    pages_fetched = 0

    while len(out) < max_replays:
        if max_pages is not None and pages_fetched >= max_pages:
            break
        params: dict[str, Any] = {
            "select": "*",
            "order": "timestamp.desc",
            "offset": offset,
            "limit": page_size,
            "gateway": f"eq.{gateway}",
            "alias": f"eq.{alias}",
        }
        if aurora_id is not None:
            params["aurora_id"] = f"eq.{aurora_id}"

        url = build_url("/player_matches", params)
        rows = request_json(url, timeout_sec=timeout_sec, verbose=verbose)
        pages_fetched += 1
        if not isinstance(rows, list) or len(rows) == 0:
            break

        new_count = 0
        for row in rows:
            match_id = row.get("id")
            replay_url = row.get("replay_url")
            if not isinstance(match_id, str) or not isinstance(replay_url, str):
                continue
            if match_id in seen_ids:
                continue
            seen_ids.add(match_id)
            out.append(
                {
                    "id": match_id,
                    "replay_url": replay_url,
                    "timestamp": row.get("timestamp"),
                }
            )
            new_count += 1
            if len(out) >= max_replays:
                break

        if verbose:
            print(
                f"[info] page={pages_fetched} offset={offset} rows={len(rows)} new={new_count} total={len(out)}",
                file=sys.stderr,
            )
        offset += page_size
        sleep_with_jitter(request_delay_ms)

    return out


def load_state(state_file: Path) -> set[str]:
    if not state_file.exists():
        return set()
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            return set()
        return {x for x in data if isinstance(x, str)}
    except Exception:
        return set()


def save_state(state_file: Path, ids: set[str]) -> None:
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(
        json.dumps(sorted(ids), ensure_ascii=True, indent=2),
        encoding="utf-8",
    )


def replay_filename(match_id: str, replay_url: str) -> str:
    parsed = parse.urlparse(replay_url)
    name = Path(parsed.path).name
    if name and name.endswith(".rep"):
        return name
    return f"{match_id}.rep"


def download_file(
    url: str,
    dest: Path,
    timeout_sec: int,
    retries: int = 5,
    verbose: bool = False,
) -> None:
    backoff = 1.0
    for attempt in range(1, retries + 1):
        try:
            req = request.Request(url)
            with request.urlopen(req, timeout=timeout_sec) as resp:
                data = resp.read()
            tmp = dest.with_suffix(dest.suffix + ".part")
            tmp.write_bytes(data)
            tmp.replace(dest)
            return
        except Exception as exc:
            if attempt == retries:
                raise exc
            if verbose:
                print(
                    f"[warn] download failed ({attempt}/{retries}) for {url}; retrying in {backoff:.1f}s",
                    file=sys.stderr,
                )
            time.sleep(backoff)
            backoff *= 2


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Download cwal.gg replays for a player URL.",
    )
    parser.add_argument(
        "--player-url",
        required=True,
        help="cwal player URL (gateway + alias), e.g. https://cwal.gg/players/gateway/30/player/llIlIlIIIIIlII1",
    )
    parser.add_argument(
        "--out-dir",
        default="",
        help="Output directory. Default: ./replays/<gateway>-<alias>",
    )
    parser.add_argument(
        "--max-replays",
        type=int,
        default=100,
        help="Maximum number of replays to download for this URL (default: 100).",
    )
    parser.add_argument("--page-size", type=int, default=50, help="Pagination page size (default: 50).")
    parser.add_argument("--max-pages", type=int, default=None, help="Optional hard cap on pages fetched.")
    parser.add_argument(
        "--request-delay-ms",
        type=int,
        default=700,
        help="Delay between metadata page requests in ms (default: 700).",
    )
    parser.add_argument(
        "--download-delay-ms",
        type=int,
        default=300,
        help="Delay between replay downloads in ms (default: 300).",
    )
    parser.add_argument("--timeout-sec", type=int, default=30, help="HTTP timeout in seconds (default: 30).")
    parser.add_argument("--dry-run", action="store_true", help="Print discovered replays; do not download.")
    parser.add_argument("--verbose", action="store_true", help="Verbose logs to stderr.")

    args = parser.parse_args()
    if args.max_replays <= 0:
        print("--max-replays must be > 0", file=sys.stderr)
        return 2
    if args.page_size <= 0:
        print("--page-size must be > 0", file=sys.stderr)
        return 2

    try:
        gateway, alias = parse_player_url(args.player_url)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    output_dir = Path(args.out_dir) if args.out_dir else Path("replays") / f"{gateway}-{alias}"
    state_file = output_dir / ".downloaded_ids.json"

    try:
        aurora_id = resolve_aurora_id(alias, gateway, timeout_sec=args.timeout_sec, verbose=args.verbose)
    except Exception as exc:
        print(f"Failed to resolve player profile: {exc}", file=sys.stderr)
        return 1

    if args.verbose:
        print(f"[info] gateway={gateway} alias={alias} aurora_id={aurora_id}", file=sys.stderr)

    try:
        matches = fetch_matches(
            alias=alias,
            gateway=gateway,
            aurora_id=aurora_id,
            page_size=args.page_size,
            max_pages=args.max_pages,
            max_replays=args.max_replays,
            request_delay_ms=args.request_delay_ms,
            timeout_sec=args.timeout_sec,
            verbose=args.verbose,
        )
    except Exception as exc:
        print(f"Failed to fetch matches: {exc}", file=sys.stderr)
        return 1

    if not matches:
        print("No matches with replay URLs found.")
        return 0

    matches = matches[: args.max_replays]
    print(f"Discovered {len(matches)} replay(s) for {alias} on gateway {gateway}.")
    print(f"Max per URL: {args.max_replays}")

    if args.dry_run:
        for row in matches:
            print(f"{row['id']}\t{row['replay_url']}")
        return 0

    output_dir.mkdir(parents=True, exist_ok=True)
    completed_ids = load_state(state_file)
    downloaded = 0
    skipped = 0
    failed = 0

    for idx, row in enumerate(matches, start=1):
        match_id = row["id"]
        replay_url = row["replay_url"]
        filename = replay_filename(match_id, replay_url)
        dest = output_dir / filename

        if match_id in completed_ids or dest.exists():
            skipped += 1
            completed_ids.add(match_id)
            if args.verbose:
                print(f"[skip] {match_id}", file=sys.stderr)
            continue

        try:
            download_file(replay_url, dest, timeout_sec=args.timeout_sec, verbose=args.verbose)
            downloaded += 1
            completed_ids.add(match_id)
            save_state(state_file, completed_ids)
            print(f"[{idx}/{len(matches)}] downloaded {filename}")
        except Exception as exc:
            failed += 1
            print(f"[{idx}/{len(matches)}] failed {match_id}: {exc}", file=sys.stderr)

        sleep_with_jitter(args.download_delay_ms)

    print(
        f"Done. downloaded={downloaded} skipped={skipped} failed={failed} output_dir={output_dir}",
    )
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
