#!/usr/bin/env python3
"""Fetch Bangumi homepage section JSON into bangumi/*.json static snapshots.

Lens reads these from raw.githubusercontent.com when api.bgm.tv /
workers.dev are unreachable on the user's network. Each file wraps the
API response: {"fetched_at": ISO8601 UTC, "source": description, "data": ...}.
A file is only overwritten when the fetch succeeds and validates
non-empty, so a transient API failure never replaces good data with an
empty shell.

Sections (2026-12-21, Bangumi 首页 V3 方案):
- calendar / rank / rank_p2 / rank_p3 / rank_cat: verbatim GET, unchanged.
- hot: POST /v0/search/subjects sort=heat (all-time), 60 items.
- daily/original/school/fantasy/yuri: search meta_tags=<题材> sort=rank,
  40 items each. meta_tags verified cleaner than user tag (tag 日常 top
  includes 猫和老鼠/银魂 etc.); 原创 likewise meta_tags.
- comedy （搞笑）: meta_tags has no 搞笑 (0 results); meta_tags=喜剧 is the
  official equivalent, 40 items.
- short （短篇）: Bangumi has no short-form platform value. Defined as
  meta_tags=短片 merged with tag=泡面番， deduped, rank-sorted, 40 items.
  (tag=短片 alone is polluted: 猫和老鼠 ranks #1.)
- movie / movie_p2: GET cat=3 sort=rank (was sort=date, which surfaced
  unreleased 2029 titles), filtered, split 20+20 for App compatibility.
- ova / ova_p2: GET cat=2 sort=rank merged with tag=OAD search, deduped,
  rank-sorted, filtered, split 20+20.

Search sort=rank puts rank=0 (unranked, low-vote) items first unless the
filter carries rank>=1, so every rank-sorted search sets that filter.
All curated sections additionally drop nsfw items, future-dated items
(date > today UTC; missing date is kept, e.g. 大闹天宫）, items without a
cover image, and items below a rating.total floor (100 general, 500 for
movie/ova 精选）.
"""
import gzip
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone

UA = "avbox-lens/1.8.33 (Android; https://bgm.tv)"
BASE = "https://api.bgm.tv"
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bangumi")
TODAY = datetime.now(timezone.utc).strftime("%Y-%m-%d")

# Verbatim GET targets. Keys mirror Lens HomePlatformBangumi cache keys.
GET_TARGETS = {
    "calendar": "/calendar",
    "rank": "/v0/subjects?type=2&sort=rank&limit=20&offset=0",
    "rank_p2": "/v0/subjects?type=2&sort=rank&limit=20&offset=20",
    "rank_p3": "/v0/subjects?type=2&sort=rank&limit=20&offset=40",
    "rank_cat": "/v0/subjects?type=2&cat=1&sort=rank&limit=20&offset=0",
}

RANK_FILTER = {"rank": [">=1", "<=20000"]}

# key -> (search body, wanted count, rating.total floor)
SEARCH_TARGETS = {
    "hot": ({"keyword": "", "sort": "heat",
             "filter": {"type": [2], "nsfw": False}}, 60, 100),
    "daily": ({"keyword": "", "sort": "rank",
               "filter": {"type": [2], "nsfw": False, "meta_tags": ["日常"], **RANK_FILTER}}, 40, 100),
    "original": ({"keyword": "", "sort": "rank",
                  "filter": {"type": [2], "nsfw": False, "meta_tags": ["原创"], **RANK_FILTER}}, 40, 100),
    "school": ({"keyword": "", "sort": "rank",
                "filter": {"type": [2], "nsfw": False, "meta_tags": ["校园"], **RANK_FILTER}}, 40, 100),
    "comedy": ({"keyword": "", "sort": "rank",
                "filter": {"type": [2], "nsfw": False, "meta_tags": ["喜剧"], **RANK_FILTER}}, 40, 100),
    "fantasy": ({"keyword": "", "sort": "rank",
                 "filter": {"type": [2], "nsfw": False, "meta_tags": ["奇幻"], **RANK_FILTER}}, 40, 100),
    "yuri": ({"keyword": "", "sort": "rank",
              "filter": {"type": [2], "nsfw": False, "meta_tags": ["百合"], **RANK_FILTER}}, 40, 100),
}

SHORT_BODIES = [
    {"keyword": "", "sort": "rank",
     "filter": {"type": [2], "nsfw": False, "meta_tags": ["短片"], **RANK_FILTER}},
    {"keyword": "", "sort": "rank",
     "filter": {"type": [2], "nsfw": False, "tag": ["泡面番"], **RANK_FILTER}},
]
OAD_BODY = {"keyword": "", "sort": "rank",
            "filter": {"type": [2], "nsfw": False, "tag": ["OAD"], **RANK_FILTER}}


_URLLIB_BROKEN = False


def fetch_json(url, body=None):
    """GET (body=None) or POST JSON. urllib first, curl fallback.

    Some egress proxies truncate chunked responses to urllib
    (IncompleteRead); curl handles them, and both exist on GitHub
    runners, so the fallback keeps generation working in either place.
    """
    global _URLLIB_BROKEN
    last_err = None
    for attempt in range(0 if _URLLIB_BROKEN else 3):
        try:
            data = json.dumps(body).encode("utf-8") if body is not None else None
            headers = {"User-Agent": UA, "Accept": "application/json",
                       "Accept-Encoding": "gzip"}
            if data is not None:
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(url, data=data, headers=headers)
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
            return json.loads(raw.decode("utf-8"))
        except Exception as e:  # noqa: BLE001 - retried / curl fallback below
            last_err = e
            time.sleep(1 + attempt)
    if shutil.which("curl"):
        cmd = ["curl", "-fsS", "--max-time", "30", "-H", f"User-Agent: {UA}",
               "-H", "Accept: application/json"]
        if body is not None:
            cmd += ["-H", "Content-Type: application/json",
                    "-d", json.dumps(body, ensure_ascii=False)]
        cmd.append(url)
        out = subprocess.run(cmd, capture_output=True, timeout=60)
        if out.returncode == 0:
            _URLLIB_BROKEN = True  # skip doomed urllib retries from now on
            return json.loads(out.stdout.decode("utf-8"))
        raise RuntimeError(f"urllib: {last_err}; curl: {out.stderr.decode()[:200]}")
    raise last_err


def keep(item, min_total):
    if item.get("nsfw"):
        return False
    date = item.get("date")
    if date and date > TODAY:
        return False
    if ((item.get("rating") or {}).get("total") or 0) < min_total:
        return False
    images = item.get("images") or {}
    if not (images.get("small") or images.get("common") or item.get("image")):
        return False
    return True


def collect_search(body, want, min_total):
    """Paginate search (server caps limit at 20) until `want` kept items."""
    items, seen, offset, total = [], set(), 0, None
    while len(items) < want and offset < 400:
        page = fetch_json(f"{BASE}/v0/search/subjects?limit=20&offset={offset}", body)
        total = page.get("total", total)
        batch = page.get("data") or []
        if not batch:
            break
        for item in batch:
            if item.get("id") not in seen and keep(item, min_total):
                seen.add(item.get("id"))
                items.append(item)
        offset += 20
        time.sleep(0.3)
    return items[:want], total


def collect_subjects(cat, want, min_total):
    items, seen, offset, total = [], set(), 0, None
    while len(items) < want and offset < 400:
        page = fetch_json(
            f"{BASE}/v0/subjects?type=2&cat={cat}&sort=rank&limit=50&offset={offset}")
        total = page.get("total", total)
        batch = page.get("data") or []
        if not batch:
            break
        for item in batch:
            if item.get("id") not in seen and keep(item, min_total):
                seen.add(item.get("id"))
                items.append(item)
        offset += 50
        time.sleep(0.3)
    return items[:want], total


def by_rank(items):
    return sorted(items, key=lambda x: (x.get("rating") or {}).get("rank") or 10 ** 9)


def write_snapshot(key, fetched_at, source, data):
    payload = {"fetched_at": fetched_at, "source": source, "data": data}
    tmp = os.path.join(OUT, key + ".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, os.path.join(OUT, key + ".json"))


def section_data(items, total):
    return {"total": total, "limit": len(items), "offset": 0, "data": items}


def main():
    os.makedirs(OUT, exist_ok=True)
    fetched_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    ok, failed, counts = [], [], {}

    def record(key, source, data, count):
        if count < 10:
            raise ValueError(f"only {count} items, keeping previous snapshot")
        write_snapshot(key, fetched_at, source, data)
        ok.append(key)
        counts[key] = count

    for key, path in GET_TARGETS.items():
        try:
            data = fetch_json(BASE + path)
            if key == "calendar":
                count = sum(len(d.get("items") or []) for d in data
                            if isinstance(d, dict))
                valid = isinstance(data, list) and count > 0
            else:
                count = len(data.get("data") or []) if isinstance(data, dict) else 0
                valid = count > 0
            if not valid:
                raise ValueError("empty or unexpected payload")
            record(key, BASE + path, data, count)
        except Exception as e:  # noqa: BLE001 - keep previous snapshot
            failed.append(f"{key}: {e}")

    for key, (body, want, min_total) in SEARCH_TARGETS.items():
        try:
            items, total = collect_search(body, want, min_total)
            source = (f"POST {BASE}/v0/search/subjects "
                      f"{json.dumps(body, ensure_ascii=False)} "
                      f"filtered nsfw/future/total>={min_total}")
            record(key, source, section_data(items, total), len(items))
        except Exception as e:  # noqa: BLE001
            failed.append(f"{key}: {e}")

    try:  # short: meta 短片 + tag 泡面番 merged, deduped, rank-sorted
        merged, seen = [], set()
        for body in SHORT_BODIES:
            items, _ = collect_search(body, 60, 100)
            for item in items:
                if item.get("id") not in seen:
                    seen.add(item.get("id"))
                    merged.append(item)
        items = by_rank(merged)[:40]
        source = ("POST /v0/search/subjects meta_tags=短片 + tag=泡面番 merged "
                  "dedup rank-sort filtered nsfw/future/total>=100")
        record("short", source, section_data(items, len(merged)), len(items))
    except Exception as e:  # noqa: BLE001
        failed.append(f"short: {e}")

    try:  # movie: cat=3 rank-sorted, total>=500, split 20+20
        items, total = collect_subjects(cat=3, want=40, min_total=500)
        source = (f"GET {BASE}/v0/subjects?type=2&cat=3&sort=rank "
                  "filtered nsfw/future/total>=500")
        record("movie", source, section_data(items[:20], total), len(items[:20]))
        record("movie_p2", source, section_data(items[20:40], total), len(items[20:40]))
    except Exception as e:  # noqa: BLE001
        failed.append(f"movie: {e}")

    try:  # ova: cat=2 rank-sorted + tag=OAD merged, total>=500, split 20+20
        base_items, total = collect_subjects(cat=2, want=60, min_total=500)
        oad_items, _ = collect_search(OAD_BODY, 40, 500)
        merged, seen = [], set()
        for item in base_items + oad_items:
            if item.get("id") not in seen:
                seen.add(item.get("id"))
                merged.append(item)
        items = by_rank(merged)[:40]
        source = (f"GET {BASE}/v0/subjects?type=2&cat=2&sort=rank + "
                  "POST search tag=OAD merged dedup rank-sort "
                  "filtered nsfw/future/total>=500")
        record("ova", source, section_data(items[:20], total), len(items[:20]))
        record("ova_p2", source, section_data(items[20:40], total), len(items[20:40]))
    except Exception as e:  # noqa: BLE001
        failed.append(f"ova: {e}")

    meta = {"fetched_at": fetched_at, "ok": ok, "failed": failed, "counts": counts}
    with open(os.path.join(OUT, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    print("ok:", ",".join(ok))
    print("counts:", json.dumps(counts, ensure_ascii=False))
    if failed:
        print("failed:", "; ".join(failed), file=sys.stderr)
    return 0 if ok and not failed else (0 if ok else 1)


if __name__ == "__main__":
    sys.exit(main())
