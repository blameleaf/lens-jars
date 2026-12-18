#!/usr/bin/env python3
"""Fetch Bangumi homepage section JSON into bangumi/*.json static snapshots.

Lens reads these from raw.githubusercontent.com when api.bgm.tv /
workers.dev are unreachable on the user's network. Each file wraps the
verbatim API response: {"fetched_at": ISO8601 UTC, "source": url, "data": ...}.
A file is only overwritten when the fetch succeeds and validates non-empty,
so a transient API failure never replaces good data with an empty shell.
"""
import json
import os
import sys
import urllib.request
from datetime import datetime, timezone

UA = "avbox-lens/1.8.33 (Android; https://bgm.tv)"
BASE = "https://api.bgm.tv"
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bangumi")

# cacheKey -> API path. Keys mirror Lens HomePlatformBangumi cache keys.
TARGETS = {
    "calendar": "/calendar",
    "rank": "/v0/subjects?type=2&sort=rank&limit=20&offset=0",
    "rank_p2": "/v0/subjects?type=2&sort=rank&limit=20&offset=20",
    "rank_p3": "/v0/subjects?type=2&sort=rank&limit=20&offset=40",
    "rank_cat": "/v0/subjects?type=2&cat=1&sort=rank&limit=20&offset=0",
    "movie": "/v0/subjects?type=2&cat=3&sort=date&limit=20&offset=0",
    "movie_p2": "/v0/subjects?type=2&cat=3&sort=date&limit=20&offset=20",
    "ova": "/v0/subjects?type=2&cat=2&sort=date&limit=20&offset=0",
    "ova_p2": "/v0/subjects?type=2&cat=2&sort=date&limit=20&offset=20",
}


def valid(key, data):
    if key == "calendar":
        return isinstance(data, list) and any(
            isinstance(d, dict) and d.get("items") for d in data
        )
    return isinstance(data, dict) and bool(data.get("data"))


def main():
    os.makedirs(OUT, exist_ok=True)
    fetched_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    ok, failed = [], []
    for key, path in TARGETS.items():
        url = BASE + path
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": UA, "Accept": "application/json"}
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if not valid(key, data):
                raise ValueError("empty or unexpected payload")
            payload = {"fetched_at": fetched_at, "source": url, "data": data}
            tmp = os.path.join(OUT, key + ".json.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp, os.path.join(OUT, key + ".json"))
            ok.append(key)
        except Exception as e:  # keep previous snapshot for this key
            failed.append(f"{key}: {e}")
    meta = {"fetched_at": fetched_at, "ok": ok, "failed": failed}
    with open(os.path.join(OUT, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    print("ok:", ",".join(ok))
    if failed:
        print("failed:", "; ".join(failed), file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
