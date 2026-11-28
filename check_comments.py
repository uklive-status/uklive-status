#!/usr/bin/env python3
"""Write comments.json for the newest shows in live.json.

A separate script from check_live.py, so a failure here cannot change
live.json. Never prints the key, never logs request URLs (they would
include the key). For each video, commentsDisabled or any error becomes
an empty list.

Usage:
  python check_comments.py --live live.json --out comments.json [--old old_comments.json]
  python check_comments.py --live live.json --out comments.json --force
"""
import datetime as dt, json, os, re, sys
import requests

KEY = os.environ.get("YOUTUBE_API_KEY", "").strip()
YT = "https://www.googleapis.com/youtube/v3/commentThreads"
VIDEO_CAP = 25
COMMENTS_PER_VIDEO = 20
# Reuse a previous comments.json newer than this, so comments are not
# fetched on every live.json run.
DEFAULT_MAX_AGE = dt.timedelta(hours=1)


def scrub(s):
    s = str(s)
    if KEY:
        s = s.replace(KEY, "***")
    return re.sub(r"AIza[0-9A-Za-z_-]{20,}", "***", s)


def parse_iso(s):
    try:
        return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except Exception:
        return None


def load_json(path):
    try:
        with open(path) as f:
            j = json.load(f)
        return j if isinstance(j, dict) else {}
    except Exception:
        return {}


def video_ids_from_live(live):
    shows = live.get("shows") if isinstance(live.get("shows"), list) else []
    ids = []
    for it in shows:
        if not isinstance(it, dict):
            continue
        vid = str(it.get("videoId") or "").strip()
        if vid and vid not in ids:
            ids.append(vid)
        if len(ids) >= VIDEO_CAP:
            break
    return ids


def comment_item(sn):
    """Map a top-level comment snippet to the public comments.json shape."""
    text = str(sn.get("textDisplay") or sn.get("textOriginal") or "").strip()
    if not text:
        return None
    likes = sn.get("likeCount") or 0
    try:
        likes = int(likes)
    except Exception:
        likes = 0
    return {
        "author": str(sn.get("authorDisplayName") or "").strip(),
        "avatar": str(sn.get("authorProfileImageUrl") or "").strip(),
        "text": text,
        "likes": likes,
        "publishedAt": str(sn.get("publishedAt") or ""),
    }


def parse_threads(body):
    if not isinstance(body, dict) or not isinstance(body.get("items"), list):
        return []
    out = []
    for it in body["items"]:
        try:
            if not isinstance(it, dict):
                continue
            tl = (it.get("snippet") or {}).get("topLevelComment") or {}
            sn = tl.get("snippet") if isinstance(tl, dict) else None
            if not isinstance(sn, dict):
                continue
            item = comment_item(sn)
            if item:
                out.append(item)
        except Exception:
            continue
    return out


def is_fresh(old, now, max_age):
    if not isinstance(old, dict) or not isinstance(old.get("videos"), dict):
        return False
    updated = parse_iso(old.get("updatedAt") or "")
    if updated is None:
        return False
    now_dt = parse_iso(now) or dt.datetime.now(dt.timezone.utc)
    if updated.tzinfo is None:
        updated = updated.replace(tzinfo=dt.timezone.utc)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=dt.timezone.utc)
    return abs(now_dt - updated) <= max_age


def fetch_one(video_id, session):
    """Return comments for one video. Empty list on any failure (including
    comments disabled). Never raises a message that could contain the key."""
    if not KEY:
        return []
    try:
        r = session.get(
            YT,
            params={
                "part": "snippet",
                "videoId": video_id,
                "order": "relevance",
                "maxResults": COMMENTS_PER_VIDEO,
                "textFormat": "plainText",
                "key": KEY,
            },
            timeout=15,
        )
    except Exception:
        return []
    if r.status_code != 200:
        return []
    try:
        return parse_threads(r.json())
    except Exception:
        return []


def build(live, now, session):
    videos = {}
    for vid in video_ids_from_live(live):
        videos[vid] = fetch_one(vid, session)
    return {"updatedAt": now, "videos": videos}


def write_out(path, doc):
    text = scrub(json.dumps(doc, ensure_ascii=False, indent=1))
    # Refuse to write if a key pattern survived.
    if re.search(r"AIza[0-9A-Za-z_-]{20,}", text) or (KEY and KEY in text):
        raise SystemExit("key pattern found, not writing comments.json")
    with open(path, "w") as f:
        f.write(text + "\n")


def arg(name, default=None):
    if name in sys.argv:
        i = sys.argv.index(name)
        if i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return default


def main():
    live_path = arg("--live")
    out_path = arg("--out")
    old_path = arg("--old")
    force = "--force" in sys.argv
    if not live_path or not out_path:
        sys.exit("usage: check_comments.py --live live.json --out comments.json [--old old_comments.json] [--force]")
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    live = load_json(live_path)
    if not live:
        print("no live.json, comments.json not written")
        return
    old = load_json(old_path) if old_path else {}
    max_age_s = arg("--max-age-seconds")
    max_age = dt.timedelta(seconds=int(max_age_s)) if max_age_s else DEFAULT_MAX_AGE
    if not force and is_fresh(old, now, max_age):
        write_out(out_path, old)
        n = sum(len(v) for v in (old.get("videos") or {}).values() if isinstance(v, list))
        print(f"comments.json reused: videos={len(old.get('videos') or {})} comments={n}")
        return
    session = requests.Session()
    doc = build(live, now, session)
    write_out(out_path, doc)
    n = sum(len(v) for v in doc["videos"].values())
    print(f"comments.json written: videos={len(doc['videos'])} comments={n}")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:
        # Never include a raw exception (it may contain a request URL).
        sys.exit(scrub(f"comments step failed: {type(e).__name__}"))
