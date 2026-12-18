#!/usr/bin/env python3
"""
YT-History Search
=================

Search the files made by yt_history_scraper.py (history.json) from a simple
text menu: by keyword, channel, tag or date, see your most-watched channels,
open results in YouTube, and export results to an HTML gallery or CSV.

It can also look up the tags of a single video from its link. Tags you look
up are saved in video_tags.json in the same folder, so they can be searched
later (menu options 1, 4 and 7).

Only uses the Python standard library (Python 3.8+).

Usage:
  python yt_history_search.py                       (asks for the folder)
  python yt_history_search.py yt_history_output     (folder given up front)
"""

import collections
import csv
import datetime as dt
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.request
import webbrowser

APP_NAME = "YT-History Search"
DEFAULT_FOLDER = "yt_history_output"
TAGS_FILE = "video_tags.json"
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) "
              "Gecko/20100101 Firefox/133.0")
PAGE_SIZE = 20


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

def ask(prompt, default=None):
    suffix = f" [{default}]" if default else ""
    try:
        ans = input(f"{prompt}{suffix}: ").strip()
    except EOFError:
        ans = ""
    return ans or (default or "")


def load_folder(folder):
    folder = os.path.abspath(os.path.expanduser(folder.strip('"').strip("'")))
    path = os.path.join(folder, "history.json")
    if not os.path.exists(path):
        return None, f"No history.json found in {folder}"
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    tags = load_tags(folder)
    videos = []
    for day in data.get("days", []):
        for pos, v in enumerate(day.get("videos", []), 1):
            v = dict(v)
            v["date"] = day.get("date") or ""
            v["heading"] = day.get("heading", "")
            v["position"] = pos
            info = tags.get(v.get("video_id"))
            if info:
                for k in ("tags", "category", "published", "description"):
                    if info.get(k):
                        v[k] = info[k]
            v.setdefault("tags", [])
            v["_blob"] = " ".join([v.get("title", ""), v.get("channel", ""),
                                   " ".join(v.get("tags") or []),
                                   v.get("description", "")]).lower()
            videos.append(v)
    return {"folder": folder, "videos": videos, "meta": data, "tags": tags}, None


def choose_folder(initial=None):
    while True:
        folder = initial or ask("Folder with the scraper's output", DEFAULT_FOLDER)
        initial = None
        db, err = load_folder(folder)
        if db:
            has_tags = sum(1 for v in db["videos"] if v.get("tags"))
            print(f"\nLoaded {len(db['videos'])} videos from {db['folder']}"
                  f" ({has_tags} with tags).")
            dates = [v["date"] for v in db["videos"] if v["date"]]
            if dates:
                print(f"Dates: {min(dates)} to {max(dates)}")
            return db
        print(err)
        if ask("Try another folder? (y/n)", "y").lower() != "y":
            sys.exit(0)


# ---------------------------------------------------------------------------
# Looking up tags for one video
# ---------------------------------------------------------------------------

def load_tags(folder):
    path = os.path.join(folder, TAGS_FILE)
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except ValueError:
            print(f"Warning: {path} is damaged; ignoring it.")
    return {}


def save_tags(folder, tags):
    path = os.path.join(folder, TAGS_FILE)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(tags, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def video_id_from(text):
    """Get the 11-character video ID from a link (watch, youtu.be, shorts, embed, live) or a bare ID."""
    text = text.strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", text):
        return text
    m = re.search(r"(?:[?&]v=|youtu\.be/|/shorts/|/embed/|/live/|/v/)([A-Za-z0-9_-]{11})", text)
    return m.group(1) if m else None


def fetch_video_details(video_id):
    """Read title, channel, tags, category, publish date and description from the video's page."""
    url = f"https://www.youtube.com/watch?v={video_id}&hl=en"
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept-Language": "en-US,en;q=0.9",
        "Cookie": "PREF=hl=en; CONSENT=YES+",
    })
    with urllib.request.urlopen(req, timeout=30) as r:
        page = r.read().decode("utf-8", errors="replace")
    i = page.find("ytInitialPlayerResponse = ")
    if i == -1:
        raise RuntimeError("couldn't find the video data on the page (YouTube may have changed it)")
    obj, _ = json.JSONDecoder().raw_decode(page[page.find("{", i):])
    vd = obj.get("videoDetails") or {}
    mf = (obj.get("microformat") or {}).get("playerMicroformatRenderer") or {}
    if not vd:
        reason = (obj.get("playabilityStatus") or {}).get("reason") or "video unavailable"
        raise RuntimeError(reason)
    return {
        "title": vd.get("title", ""),
        "channel": vd.get("author", ""),
        "tags": vd.get("keywords") or [],
        "category": mf.get("category", ""),
        "published": (mf.get("publishDate") or "")[:10],
        "description": vd.get("shortDescription", "") or "",
        "looked_up": dt.date.today().isoformat(),
    }


def lookup_tags(db):
    link = ask("Paste a YouTube video link (or press Enter to go back)")
    if not link:
        return
    vid = video_id_from(link)
    if not vid:
        print("That doesn't look like a YouTube video link.")
        return
    print("Looking it up...")
    try:
        info = fetch_video_details(vid)
    except urllib.error.HTTPError as e:
        print(f"YouTube returned an error ({e.code}). Try again in a minute.")
        return
    except Exception as e:
        print(f"Couldn't get the tags: {e}")
        return
    print("\n" + "-" * 70)
    print(f"Title:     {info['title']}")
    print(f"Channel:   {info['channel']}")
    if info["published"]:
        print(f"Published: {info['published']}")
    if info["category"]:
        print(f"Category:  {info['category']}")
    print(f"Link:      https://www.youtube.com/watch?v={vid}")
    print(f"Tags:      {', '.join(info['tags']) if info['tags'] else '(this video has no tags)'}")
    if info["description"]:
        print("Description:")
        print("  " + short(info["description"], 600).replace("\n", "\n  "))
    print("-" * 70)
    watched = [v for v in db["videos"] if v.get("video_id") == vid]
    if watched:
        print(f"In your history: watched on {', '.join(sorted({v['date'] for v in watched if v['date']}))}")
    else:
        print("This video isn't in this history folder.")
    db["tags"][vid] = info
    save_tags(db["folder"], db["tags"])
    for v in watched:
        for k in ("tags", "category", "published", "description"):
            if info.get(k):
                v[k] = info[k]
        v["_blob"] = " ".join([v.get("title", ""), v.get("channel", ""),
                               " ".join(v.get("tags") or []), v.get("description", "")]).lower()
    print(f"Saved to {TAGS_FILE}, so it shows up in tag searches.")


# ---------------------------------------------------------------------------
# Searching
# ---------------------------------------------------------------------------

def parse_query(q):
    """Split a query into words and "quoted phrases"; words starting with - are excluded."""
    parts = re.findall(r'-?"[^"]+"|\S+', q.lower())
    include, exclude = [], []
    for p in parts:
        neg = p.startswith("-") and len(p) > 1
        p = p.lstrip("-").strip('"')
        if p:
            (exclude if neg else include).append(p)
    return include, exclude


def keyword_search(videos, q, field="_blob"):
    include, exclude = parse_query(q)
    out = []
    for v in videos:
        text = v["_blob"] if field == "_blob" else (v.get(field) or "").lower()
        if all(w in text for w in include) and not any(w in text for w in exclude):
            out.append(v)
    return out


def tag_search(videos, q):
    q = q.lower().strip()
    return [v for v in videos if any(q in t.lower() for t in v.get("tags") or [])]


def parse_date(s):
    s = s.strip()
    for fmt in ("%Y-%m-%d", "%Y-%m", "%Y"):
        try:
            d = dt.datetime.strptime(s, fmt).date()
            return d, fmt
        except ValueError:
            pass
    return None, None


def date_range(videos, start, end):
    return [v for v in videos if v["date"] and start <= v["date"] <= end]


def ask_dates():
    print("Enter a date (2025-03-14), a month (2025-03) or a year (2025).")
    print("For a range, give a start and an end.")
    s = ask("From")
    d, fmt = parse_date(s)
    if not d:
        print("Couldn't read that date.")
        return None
    if fmt == "%Y-%m-%d":
        start, end_default = d.isoformat(), d.isoformat()
    elif fmt == "%Y-%m":
        start = d.isoformat()
        nxt = (d.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        end_default = (nxt - dt.timedelta(days=1)).isoformat()
    else:
        start, end_default = d.isoformat(), f"{d.year}-12-31"
    e = ask("To", end_default)
    ed, efmt = parse_date(e)
    if not ed:
        print("Couldn't read that date.")
        return None
    if efmt == "%Y-%m":
        nxt = (ed.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        ed = nxt - dt.timedelta(days=1)
    elif efmt == "%Y":
        ed = ed.replace(month=12, day=31)
    return start, ed.isoformat()


# ---------------------------------------------------------------------------
# Showing results
# ---------------------------------------------------------------------------

def short(s, n):
    s = s or ""
    return s if len(s) <= n else s[: n - 1] + "…"


def show_results(results, title, db):
    if not results:
        print("\nNo videos found.")
        return
    db["last"] = (title, results)
    print(f"\n{len(results)} videos for {title}")
    start = 0
    while True:
        page = results[start:start + PAGE_SIZE]
        for i, v in enumerate(page, start + 1):
            flag = " [Short]" if v.get("is_short") else ""
            print(f"{i:>5}. {v['date'] or '?':<10}  {short(v.get('title'), 70)}{flag}")
            print(f"       {short(v.get('channel'), 40):<40}  {v['link']}")
        shown = start + len(page)
        print(f"\nShowing {start + 1}-{shown} of {len(results)}.")
        print("Enter = next page, b = back, a number = open that video, "
              "i + number = details, e = export, q = back to menu")
        cmd = ask(">").lower()
        if cmd in ("", "n"):
            if shown >= len(results):
                print("That's the end of the results.")
            else:
                start += PAGE_SIZE
        elif cmd == "b":
            start = max(0, start - PAGE_SIZE)
        elif cmd == "q":
            return
        elif cmd == "e":
            export_menu(db)
        elif cmd.startswith("i") and cmd[1:].strip().isdigit():
            n = int(cmd[1:].strip())
            if 1 <= n <= len(results):
                show_details(results[n - 1])
        elif cmd.isdigit():
            n = int(cmd)
            if 1 <= n <= len(results):
                webbrowser.open(results[n - 1]["link"])
                print(f"Opened: {results[n - 1].get('title')}")


def show_details(v):
    print("\n" + "-" * 70)
    print(f"Title:     {v.get('title')}")
    print(f"Channel:   {v.get('channel')}")
    print(f"Watched:   {v.get('date')} ({v.get('heading')})")
    if v.get("published"):
        print(f"Published: {v['published']}")
    if v.get("length"):
        print(f"Length:    {v['length']}")
    if v.get("category"):
        print(f"Category:  {v['category']}")
    print(f"Link:      {v.get('link')}")
    print(f"Thumbnail: {v.get('thumbnail')}")
    if v.get("tags"):
        print(f"Tags:      {', '.join(v['tags'])}")
    if v.get("description"):
        print("Description:")
        print("  " + short(v["description"], 600).replace("\n", "\n  "))
    print("-" * 70)


def top_channels(db):
    counts = collections.Counter(v.get("channel") or "(unknown)" for v in db["videos"])
    n = ask("How many to show", "30")
    n = int(n) if n.isdigit() else 30
    print(f"\nMost-watched channels ({len(counts)} channels in total):")
    for i, (ch, c) in enumerate(counts.most_common(n), 1):
        print(f"{i:>4}. {c:>6}  {ch}")
    pick = ask("\nType a number to list that channel's videos, or Enter to go back")
    if pick.isdigit() and 1 <= int(pick) <= n:
        ch = counts.most_common(n)[int(pick) - 1][0]
        show_results([v for v in db["videos"] if (v.get("channel") or "(unknown)") == ch],
                     f"channel '{ch}'", db)


def top_tags(db):
    counts = collections.Counter(t.lower() for v in db["videos"] for t in v.get("tags") or [])
    if not counts:
        print("\nNo tags yet. Use 'Look up tags for a video link' in the menu to add some.")
        return
    print("\nMost common tags:")
    for i, (t, c) in enumerate(counts.most_common(40), 1):
        print(f"{i:>4}. {c:>6}  {t}")


def stats(db):
    vids = db["videos"]
    per_year = collections.Counter(v["date"][:4] for v in vids if v["date"])
    print(f"\nVideos: {len(vids)}   Shorts: {sum(1 for v in vids if v.get('is_short'))}"
          f"   Unique videos: {len({v['video_id'] for v in vids})}")
    print(f"Days with history: {len({v['date'] for v in vids if v['date']})}")
    for y in sorted(per_year):
        print(f"  {y}: {per_year[y]}")


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

def safe_name(s):
    return re.sub(r"[^A-Za-z0-9_-]+", "_", s).strip("_")[:50] or "results"


def export_menu(db):
    if not db.get("last"):
        print("\nSearch for something first, then export the results.")
        return
    title, results = db["last"]
    print(f"\nExport {len(results)} results for {title}:")
    print("  1. HTML thumbnail gallery (opens in your browser)")
    print("  2. CSV (opens in Excel)")
    c = ask("Choose", "1")
    base = os.path.join(db["folder"], "search_" + safe_name(title))
    if c == "2":
        path = base + ".csv"
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["date", "title", "channel", "length", "link", "thumbnail", "tags"])
            for v in results:
                w.writerow([v["date"], v.get("title"), v.get("channel"), v.get("length"),
                            v["link"], v["thumbnail"], " | ".join(v.get("tags") or [])])
        print(f"Saved {path}")
    else:
        path = base + ".html"
        write_gallery(results, title, path)
        print(f"Saved {path}")
        webbrowser.open(pathlib.Path(path).resolve().as_uri())


def write_gallery(results, title, path):
    import html as h
    folder = os.path.dirname(path)
    cards = []
    last_date = None
    for v in results:
        if v["date"] != last_date:
            if last_date is not None:
                cards.append("</div>")
            cards.append(f"<h2>{h.escape(v['date'] or 'Unknown date')}</h2><div class=grid>")
            last_date = v["date"]
        src = v.get("local_thumbnail")
        src = src if src and os.path.exists(os.path.join(folder, src)) else v["thumbnail"]
        tip = ("Tags: " + ", ".join(v["tags"])) if v.get("tags") else ""
        cards.append(
            f'<a class=card href="{h.escape(v["link"])}" target=_blank rel=noopener title="{h.escape(tip)}">'
            f'<img loading=lazy src="{h.escape(src)}" alt="">'
            f'<div class=t>{h.escape(v.get("title") or v["video_id"])}</div>'
            f'<div class=c>{h.escape(v.get("channel") or "")}</div></a>')
    if results:
        cards.append("</div>")
    page = f"""<!DOCTYPE html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width, initial-scale=1">
<title>{h.escape(APP_NAME)}: {h.escape(title)}</title>
<style>
:root{{color-scheme:light dark}}
body{{font:14px/1.4 system-ui,"Segoe UI",sans-serif;margin:16px;background:Canvas;color:CanvasText}}
h1{{font-size:18px}} h2{{font-size:15px;border-bottom:1px solid #8884;padding-bottom:4px;margin-top:24px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:12px}}
.card{{text-decoration:none;color:inherit;border:1px solid #8884;border-radius:10px;overflow:hidden}}
.card:hover{{outline:2px solid #c4302b}}
.card img{{width:100%;aspect-ratio:16/9;object-fit:cover;display:block;background:#000}}
.t{{font-weight:600;padding:6px 8px 0}} .c{{opacity:.7;font-size:12px;padding:2px 8px 8px}}
</style></head><body>
<h1>{h.escape(title)} ({len(results)} videos)</h1>
{''.join(cards)}
</body></html>"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)


# ---------------------------------------------------------------------------
# Menu
# ---------------------------------------------------------------------------

MENU = """
==================== {app} ====================
 1. Search everything (title, channel, tags, description)
 2. Search titles only
 3. Search by channel
 4. Search by tag (videos you've looked up with option 9)
 5. Videos watched on a date or between dates
 6. Most-watched channels
 7. Most common tags
 8. Stats
 9. Look up tags for a video link
10. Export the last results (HTML gallery or CSV)
11. Open the full gallery (index.html)
12. Change folder
 0. Quit
Tip: use "quotes" for exact phrases and -word to exclude a word.
"""


def main():
    print(f"{APP_NAME}: search your saved YouTube history.")
    db = choose_folder(sys.argv[1] if len(sys.argv) > 1 else None)
    while True:
        print(MENU.format(app=APP_NAME))
        c = ask("Choose an option")
        if c == "1":
            q = ask("Search for")
            if q:
                show_results(keyword_search(db["videos"], q), f"'{q}'", db)
        elif c == "2":
            q = ask("Title contains")
            if q:
                show_results(keyword_search(db["videos"], q, "title"), f"title '{q}'", db)
        elif c == "3":
            q = ask("Channel name contains")
            if q:
                show_results(keyword_search(db["videos"], q, "channel"), f"channel '{q}'", db)
        elif c == "4":
            if not any(v.get("tags") for v in db["videos"]):
                print("\nNo tags yet. Use option 9 to look up a video's tags first.")
                continue
            q = ask("Tag contains")
            if q:
                show_results(tag_search(db["videos"], q), f"tag '{q}'", db)
        elif c == "5":
            r = ask_dates()
            if r:
                show_results(date_range(db["videos"], *r), f"{r[0]} to {r[1]}", db)
        elif c == "6":
            top_channels(db)
        elif c == "7":
            top_tags(db)
        elif c == "8":
            stats(db)
        elif c == "9":
            lookup_tags(db)
        elif c == "10":
            export_menu(db)
        elif c == "11":
            webbrowser.open(pathlib.Path(db["folder"], "index.html").resolve().as_uri())
        elif c == "12":
            db = choose_folder()
        elif c in ("0", "q", "quit", "exit"):
            break
        else:
            print("Please type one of the numbers above.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nBye.")
