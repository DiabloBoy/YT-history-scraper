#!/usr/bin/env python3
"""
YT-History Scraper
==================

Saves every video on your signed-in YouTube watch history page
(https://www.youtube.com/feed/history) with its title, link, channel and
thumbnail, grouped by the date headings YouTube shows ("Today", "Yesterday",
"Monday", "Dec 3", ...), turned into real calendar dates.

Output (in the folder given by --out, default "yt_history_output"):
  index.html     a thumbnail gallery you can scroll and search in your browser
  history.json   all videos, grouped by date
  history.csv    one row per video (date, heading, title, link, channel, thumbnail)
  thumbs/        local copies of the thumbnails (only with --download-thumbs)

Sign-in: by default the script reads your YouTube cookies straight from your
Firefox profile (no cookies.txt needed). You can also pass a cookies.txt file
exported with a browser extension using --cookies.

Only uses the Python standard library (Python 3.8+). No installs needed.

Usage examples (Windows, in Command Prompt or PowerShell):
  python yt_history_scraper.py
  python yt_history_scraper.py --max-pages 50 --download-thumbs
  python yt_history_scraper.py --cookies cookies.txt
  python yt_history_scraper.py --stop-before 2024-01-01
"""

import argparse
import configparser
import csv
import datetime as dt
import glob
import hashlib
import html
import http.cookiejar
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

APP_NAME = "YT-History Scraper"
ORIGIN = "https://www.youtube.com"
HISTORY_URL = ORIGIN + "/feed/history?hl=en&persist_hl=1"
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) "
              "Gecko/20100101 Firefox/133.0")

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun",
     "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
WEEKDAYS = {d: i for i, d in enumerate(
    ["monday", "tuesday", "wednesday", "thursday",
     "friday", "saturday", "sunday"])}


def log(msg):
    print(msg, flush=True)


# ---------------------------------------------------------------------------
# Cookies
# ---------------------------------------------------------------------------

def find_firefox_cookie_dbs():
    """Return cookies.sqlite paths for all Firefox profiles, best guess first."""
    roots = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        roots.append(os.path.join(appdata, "Mozilla", "Firefox"))
    home = os.path.expanduser("~")
    roots += [os.path.join(home, ".mozilla", "firefox"),
              os.path.join(home, "Library", "Application Support", "Firefox"),
              os.path.join(home, "snap", "firefox", "common", ".mozilla", "firefox")]

    found = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        # Prefer the profile marked as default in profiles.ini / installs.ini
        preferred = []
        for ini_name in ("installs.ini", "profiles.ini"):
            ini = os.path.join(root, ini_name)
            if not os.path.exists(ini):
                continue
            cp = configparser.ConfigParser()
            try:
                cp.read(ini, encoding="utf-8")
            except Exception:
                continue
            for sec in cp.sections():
                s = cp[sec]
                path = s.get("Default") if ini_name == "installs.ini" else None
                if ini_name == "profiles.ini" and s.get("Default") == "1":
                    path = s.get("Path")
                if path and len(path) > 1:
                    full = path if os.path.isabs(path) else os.path.join(root, path)
                    preferred.append(os.path.join(full, "cookies.sqlite"))
        others = glob.glob(os.path.join(root, "**", "cookies.sqlite"), recursive=True)
        # Among the rest, most recently used first
        others.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        for p in preferred + others:
            p = os.path.normpath(p)
            if os.path.exists(p) and p not in found:
                found.append(p)
    return found


def cookies_from_firefox_db(db_path):
    """Read youtube.com cookies from a Firefox cookies.sqlite (works while Firefox is open)."""
    tmpdir = tempfile.mkdtemp(prefix="ytcookies_")
    try:
        tmp_db = os.path.join(tmpdir, "cookies.sqlite")
        shutil.copy2(db_path, tmp_db)
        # Firefox keeps recent changes in a write-ahead log; copy it too.
        for suffix in ("-wal", "-shm"):
            if os.path.exists(db_path + suffix):
                shutil.copy2(db_path + suffix, tmp_db + suffix)
        con = sqlite3.connect(tmp_db)
        try:
            cols = [r[1] for r in con.execute("PRAGMA table_info(moz_cookies)")]
            has_oa = "originAttributes" in cols
            q = "SELECT host, name, value, path, expiry, isSecure"
            q += ", originAttributes" if has_oa else ", ''"
            q += " FROM moz_cookies WHERE host LIKE '%youtube.com'"
            rows = con.execute(q).fetchall()
        finally:
            con.close()
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    cookies = {}
    # Normal tabs (empty originAttributes) win over container tabs.
    for host, name, value, path, expiry, secure, oa in sorted(rows, key=lambda r: r[6] != ""):
        if name not in cookies:
            cookies[name] = value
    return cookies


def cookies_from_txt(path):
    jar = http.cookiejar.MozillaCookieJar()
    jar.load(path, ignore_discard=True, ignore_expires=True)
    cookies = {}
    for c in jar:
        if c.domain.endswith("youtube.com") and c.name not in cookies:
            cookies[c.name] = c.value
    if not cookies:
        # Some extensions write "#HttpOnly_" prefixed lines that the stdlib skips.
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if line.startswith("#HttpOnly_"):
                    line = line[len("#HttpOnly_"):]
                elif line.startswith("#") or not line:
                    continue
                parts = line.split("\t")
                if len(parts) >= 7 and parts[0].endswith("youtube.com"):
                    cookies.setdefault(parts[5], parts[6])
    return cookies


def load_cookies(args):
    if args.cookies:
        log(f"Reading cookies from {args.cookies}")
        cookies = cookies_from_txt(args.cookies)
    else:
        dbs = [args.firefox_cookie_db] if args.firefox_cookie_db else find_firefox_cookie_dbs()
        if not dbs:
            sys.exit("Could not find a Firefox profile. Use --cookies cookies.txt instead.")
        cookies = {}
        for db in dbs:
            try:
                c = cookies_from_firefox_db(db)
            except Exception as e:  # locked / unreadable profile
                log(f"  (skipping {db}: {e})")
                continue
            if "SAPISID" in c or "__Secure-3PAPISID" in c:
                log(f"Using Firefox cookies from {db}")
                cookies = c
                break
        if not cookies:
            sys.exit("Found Firefox, but no signed-in YouTube cookies.\n"
                     "Open youtube.com in Firefox, make sure you're signed in, then try again,\n"
                     "or export cookies.txt and use --cookies.")
    if not ("SAPISID" in cookies or "__Secure-3PAPISID" in cookies):
        sys.exit("The cookies don't look signed in to YouTube (no SAPISID cookie).")
    cookies.setdefault("PREF", "hl=en")
    if "hl=" not in cookies["PREF"]:
        cookies["PREF"] += "&hl=en"
    return cookies


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

class YouTube:
    def __init__(self, cookies):
        self.cookies = cookies
        self.api_key = None
        self.context = None
        self.client_version = "2.20241201.00.00"

    def cookie_header(self):
        return "; ".join(f"{k}={v}" for k, v in self.cookies.items())

    def auth_header(self):
        ts = str(int(time.time()))
        parts = []
        for scheme, cname in (("SAPISIDHASH", "SAPISID"),
                              ("SAPISID1PHASH", "__Secure-1PAPISID"),
                              ("SAPISID3PHASH", "__Secure-3PAPISID")):
            val = self.cookies.get(cname) or (self.cookies.get("__Secure-3PAPISID")
                                              if cname == "SAPISID" else None)
            if val:
                h = hashlib.sha1(f"{ts} {val} {ORIGIN}".encode()).hexdigest()
                parts.append(f"{scheme} {ts}_{h}")
        return " ".join(parts)

    def _open(self, req, tries=3):
        for attempt in range(tries):
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    return r.read().decode("utf-8", errors="replace")
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503) and attempt < tries - 1:
                    time.sleep(5 * (attempt + 1))
                    continue
                raise
            except urllib.error.URLError:
                if attempt < tries - 1:
                    time.sleep(5)
                    continue
                raise

    def get_history_page(self):
        req = urllib.request.Request(HISTORY_URL, headers={
            "User-Agent": USER_AGENT,
            "Accept-Language": "en-US,en;q=0.9",
            "Cookie": self.cookie_header(),
        })
        page = self._open(req)
        m = re.search(r'"INNERTUBE_API_KEY"\s*:\s*"([^"]+)"', page)
        self.api_key = m.group(1) if m else None
        m = re.search(r'"INNERTUBE_CLIENT_VERSION"\s*:\s*"([^"]+)"', page)
        if m:
            self.client_version = m.group(1)
        m = re.search(r'"INNERTUBE_CONTEXT"\s*:\s*(\{.*?\})\s*,\s*"INNERTUBE_CONTEXT_CLIENT_NAME"', page, re.S)
        if m:
            try:
                self.context = json.loads(m.group(1))
            except ValueError:
                self.context = None
        if not self.context:
            self.context = {"client": {"clientName": "WEB",
                                       "clientVersion": self.client_version}}
        self.context.setdefault("client", {})
        self.context["client"]["hl"] = "en"
        data = extract_initial_data(page)
        if data is None:
            raise RuntimeError("Could not find ytInitialData in the history page. "
                               "YouTube may have changed the page, or you were sent to a sign-in/consent page.")
        return data, page

    def browse_continuation(self, token):
        url = ORIGIN + "/youtubei/v1/browse?prettyPrint=false"
        if self.api_key:
            url += "&key=" + urllib.parse.quote(self.api_key)
        body = json.dumps({"context": self.context, "continuation": token}).encode()
        req = urllib.request.Request(url, data=body, method="POST", headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Accept-Language": "en-US,en;q=0.9",
            "Cookie": self.cookie_header(),
            "Authorization": self.auth_header(),
            "Origin": ORIGIN,
            "X-Origin": ORIGIN,
            "X-Goog-AuthUser": "0",
            "X-Youtube-Client-Name": "1",
            "X-Youtube-Client-Version": self.client_version,
        })
        return json.loads(self._open(req))


def extract_initial_data(page):
    for marker in ("var ytInitialData = ", "window[\"ytInitialData\"] = ", "ytInitialData = "):
        i = page.find(marker)
        if i == -1:
            continue
        start = page.find("{", i)
        try:
            obj, _ = json.JSONDecoder().raw_decode(page[start:])
            return obj
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def text_of(node):
    """Get display text from YouTube's many text formats."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, dict):
        if "simpleText" in node:
            return node["simpleText"]
        if "runs" in node:
            return "".join(r.get("text", "") for r in node["runs"])
        if "content" in node and isinstance(node["content"], str):
            return node["content"]
        if "text" in node:
            return text_of(node["text"])
    return ""


def walk(node):
    """Yield every dict inside a JSON tree."""
    stack = [node]
    while stack:
        n = stack.pop()
        if isinstance(n, dict):
            yield n
            stack.extend(reversed(list(n.values())))
        elif isinstance(n, list):
            stack.extend(reversed(n))


def thumb_url(video_id):
    return f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"


def parse_video(key, r):
    """Turn one renderer dict into a video record, or None."""
    vid = title = channel = length = None
    is_short = False
    if key in ("videoRenderer", "compactVideoRenderer", "gridVideoRenderer"):
        vid = r.get("videoId")
        title = text_of(r.get("title"))
        channel = text_of(r.get("ownerText") or r.get("shortBylineText") or r.get("longBylineText"))
        length = text_of(r.get("lengthText"))
    elif key == "reelItemRenderer":
        vid = r.get("videoId")
        title = text_of(r.get("headline"))
        is_short = True
    elif key == "shortsLockupViewModel":
        for d in walk(r.get("onTap", {})):
            if "reelWatchEndpoint" in d:
                vid = d["reelWatchEndpoint"].get("videoId")
                break
        if not vid:
            eid = r.get("entityId", "")
            vid = eid.replace("shorts-shelf-item-", "") or None
        title = text_of(r.get("overlayMetadata", {}).get("primaryText"))
        is_short = True
    elif key == "lockupViewModel":
        if r.get("contentType") not in (None, "LOCKUP_CONTENT_TYPE_VIDEO"):
            return None
        vid = r.get("contentId")
        meta = r.get("metadata", {}).get("lockupMetadataViewModel", {})
        title = text_of(meta.get("title"))
        rows = meta.get("metadata", {}).get("contentMetadataViewModel", {}).get("metadataRows", [])
        if rows:
            parts = rows[0].get("metadataParts", [])
            if parts:
                channel = text_of(parts[0].get("text"))
        for d in walk(r.get("contentImage", {})):
            if "thumbnailBadgeViewModel" in d:
                length = d["thumbnailBadgeViewModel"].get("text")
                break
    else:
        return None
    if not vid or not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
        return None
    link = (f"https://www.youtube.com/shorts/{vid}" if is_short
            else f"https://www.youtube.com/watch?v={vid}")
    return {
        "video_id": vid,
        "title": title or "",
        "channel": channel or "",
        "length": length or "",
        "is_short": is_short,
        "link": link,
        "thumbnail": thumb_url(vid),
    }


VIDEO_KEYS = ("videoRenderer", "compactVideoRenderer", "gridVideoRenderer",
              "reelItemRenderer", "shortsLockupViewModel", "lockupViewModel")


def section_heading(section):
    header = section.get("header") or {}
    for d in walk(header):
        for k in ("title", "text"):
            if k in d:
                t = text_of(d[k]).strip()
                if t:
                    return t
    return None


def parse_items(items, state):
    """Parse a list of history items. Returns next continuation token or None.

    state: {"current_heading": str, "sections": [ {heading, videos} ], "seen": set}
    """
    token = None
    for item in items:
        if "continuationItemRenderer" in item:
            for d in walk(item["continuationItemRenderer"]):
                if "continuationCommand" in d:
                    token = d["continuationCommand"].get("token")
                    break
            continue
        sec = item.get("itemSectionRenderer")
        if sec is None:
            # A bare video item; treat as part of the current section.
            sec = {"contents": [item]}
        heading = section_heading(sec)
        if heading:
            state["current_heading"] = heading
        heading = state["current_heading"] or "Unknown date"
        if not state["sections"] or state["sections"][-1]["heading"] != heading:
            state["sections"].append({"heading": heading, "videos": []})
        bucket = state["sections"][-1]
        for d in walk(sec.get("contents", [])):
            for key in VIDEO_KEYS:
                if key in d:
                    v = parse_video(key, d[key])
                    if v and (heading, v["video_id"]) not in state["seen"]:
                        state["seen"].add((heading, v["video_id"]))
                        bucket["videos"].append(v)
    return token


def find_history_items(data):
    """Find the list of sections on the first page."""
    for d in walk(data):
        if "sectionListRenderer" in d:
            return d["sectionListRenderer"].get("contents", [])
    return []


def find_continuation_items(resp):
    items = []
    for key in ("onResponseReceivedActions", "onResponseReceivedEndpoints",
                "onResponseReceivedCommands"):
        for action in resp.get(key, []) or []:
            for v in action.values():
                if isinstance(v, dict) and "continuationItems" in v:
                    items.extend(v["continuationItems"])
    return items


# ---------------------------------------------------------------------------
# Date headings -> real dates
# ---------------------------------------------------------------------------

def heading_to_date(heading, today, prev_date=None):
    """Convert 'Today', 'Yesterday', 'Monday', 'Dec 3', '3 Dec 2024', etc. to a date.

    prev_date (the date of the heading above this one) is used to work out the
    year when YouTube leaves it out: history runs newest to oldest, so each
    date must be on or before the previous one.
    """
    h = heading.strip().lower().replace(",", " ")
    h = re.sub(r"\s+", " ", h)
    if h == "today":
        return today
    if h == "yesterday":
        return today - dt.timedelta(days=1)
    words = h.split()
    if len(words) == 1 and words[0] in WEEKDAYS:
        # Most recent past occurrence (2-7 days ago, since Today/Yesterday are separate)
        diff = (today.weekday() - WEEKDAYS[words[0]]) % 7
        if diff < 2:
            diff += 7
        return today - dt.timedelta(days=diff)
    # Drop a leading weekday ("Monday Dec 3")
    if words and words[0] in WEEKDAYS:
        words = words[1:]
    month = day = year = None
    for w in words:
        if w[:3] in MONTHS and month is None:
            month = MONTHS[w[:3]]
        elif w.isdigit() and len(w) == 4:
            year = int(w)
        elif w.isdigit() and day is None:
            day = int(w)
    if not (month and day):
        return None
    if year is None:
        limit = prev_date or today
        year = limit.year
        try:
            cand = dt.date(year, month, day)
        except ValueError:
            return None
        if cand > limit:
            year -= 1
    try:
        return dt.date(year, month, day)
    except ValueError:
        return None


def assign_dates(sections, today):
    prev = None
    for s in sections:
        d = heading_to_date(s["heading"], today, prev)
        s["date"] = d.isoformat() if d else None
        if d:
            prev = d


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------

def download_thumbs(sections, out_dir):
    tdir = os.path.join(out_dir, "thumbs")
    os.makedirs(tdir, exist_ok=True)
    vids = {v["video_id"] for s in sections for v in s["videos"]}
    done = 0
    for vid in sorted(vids):
        path = os.path.join(tdir, vid + ".jpg")
        if not os.path.exists(path):
            try:
                req = urllib.request.Request(thumb_url(vid), headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=20) as r, open(path, "wb") as f:
                    f.write(r.read())
            except Exception:
                continue
        done += 1
        if done % 200 == 0:
            log(f"  thumbnails: {done}/{len(vids)}")
    for s in sections:
        for v in s["videos"]:
            p = os.path.join(tdir, v["video_id"] + ".jpg")
            if os.path.exists(p):
                v["local_thumbnail"] = "thumbs/" + v["video_id"] + ".jpg"


def merge_sections(sections):
    """Join sections that ended up with the same date (e.g. split across pages)."""
    merged = []
    for s in sections:
        key = s.get("date") or s["heading"]
        if merged and (merged[-1].get("date") or merged[-1]["heading"]) == key:
            merged[-1]["videos"].extend(s["videos"])
        else:
            merged.append({"date": s.get("date"), "heading": s["heading"], "videos": list(s["videos"])})
    return merged


def write_json(sections, path, meta):
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"app": APP_NAME, **meta, "days": sections}, f, ensure_ascii=False, indent=2)


def write_csv(sections, path):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["date", "heading", "position", "title", "channel", "length",
                    "is_short", "link", "thumbnail", "video_id"])
        for s in sections:
            for i, v in enumerate(s["videos"], 1):
                w.writerow([s.get("date") or "", s["heading"], i, v["title"], v["channel"],
                            v["length"], "yes" if v["is_short"] else "", v["link"],
                            v["thumbnail"], v["video_id"]])


HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>YT-History Scraper</title>
<style>
:root { color-scheme: light dark; --bg:#f6f6f4; --fg:#1d1d1f; --muted:#6b6b70; --card:#fff; --line:#e3e3e0; --accent:#c4302b; }
@media (prefers-color-scheme: dark) { :root { --bg:#141416; --fg:#ececee; --muted:#9a9aa2; --card:#1f1f23; --line:#2e2e33; } }
* { box-sizing:border-box; }
body { margin:0; font:14px/1.4 system-ui, -apple-system, "Segoe UI", sans-serif; background:var(--bg); color:var(--fg); }
header { position:sticky; top:0; z-index:5; background:var(--bg); border-bottom:1px solid var(--line); padding:10px 16px; display:flex; gap:12px; align-items:center; flex-wrap:wrap; }
header h1 { font-size:16px; margin:0 8px 0 0; }
header input, header select { font:inherit; padding:6px 10px; border:1px solid var(--line); border-radius:8px; background:var(--card); color:var(--fg); }
header input[type=search] { width:280px; }
header label { color:var(--muted); display:flex; gap:6px; align-items:center; }
#count { color:var(--muted); margin-left:auto; }
main { padding:8px 16px 40px; }
section h2 { font-size:15px; margin:22px 0 10px; padding-bottom:6px; border-bottom:1px solid var(--line); }
section h2 small { color:var(--muted); font-weight:normal; margin-left:8px; }
.grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(var(--w,220px), 1fr)); gap:12px; }
.card { background:var(--card); border:1px solid var(--line); border-radius:10px; overflow:hidden; text-decoration:none; color:inherit; display:flex; flex-direction:column; }
.card:hover { outline:2px solid var(--accent); }
.thumb { position:relative; aspect-ratio:16/9; background:#000; overflow:hidden; }
.thumb img { width:100%; height:100%; object-fit:cover; display:block; }
.len { position:absolute; right:6px; bottom:6px; background:rgba(0,0,0,.8); color:#fff; font-size:11px; padding:1px 5px; border-radius:4px; }
.meta { padding:8px 10px 10px; }
.title { font-weight:600; display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; }
.chan { color:var(--muted); font-size:12px; margin-top:3px; }
.hidden { display:none !important; }
</style></head>
<body>
<header>
  <h1>YT-History Scraper</h1>
  <input type="search" id="q" placeholder="Filter by title or channel">
  <label>Jump to <select id="jump"></select></label>
  <label>Size <input type="range" id="size" min="140" max="420" value="220"></label>
  <label><input type="checkbox" id="shorts" checked> Shorts</label>
  <span id="count"></span>
</header>
<main id="main"></main>
<script>
const DATA = __DATA__;
const main = document.getElementById('main'), jump = document.getElementById('jump');
const esc = s => String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function label(d) {
  if (!d.date) return esc(d.heading);
  const dt = new Date(d.date + 'T00:00:00');
  return dt.toLocaleDateString(undefined, {weekday:'long', year:'numeric', month:'long', day:'numeric'})
    + (d.heading && !/^\\d|^[A-Z][a-z]{2} \\d/.test(d.heading) ? ' <small>(' + esc(d.heading) + ')</small>' : '');
}
let html = '';
DATA.days.forEach((d, i) => {
  jump.insertAdjacentHTML('beforeend', `<option value="d${i}">${esc(d.date || d.heading)} (${d.videos.length})</option>`);
  html += `<section id="d${i}"><h2>${label(d)}<small>${d.videos.length} videos</small></h2><div class="grid">`;
  d.videos.forEach(v => {
    const src = v.local_thumbnail || v.thumbnail;
    html += `<a class="card${v.is_short ? ' short' : ''}" href="${esc(v.link)}" target="_blank" rel="noopener"
      data-s="${esc((v.title + ' ' + v.channel).toLowerCase())}">
      <div class="thumb"><img loading="lazy" src="${esc(src)}" alt="">${v.length ? `<span class="len">${esc(v.length)}</span>` : ''}</div>
      <div class="meta"><div class="title">${esc(v.title || v.video_id)}</div><div class="chan">${esc(v.channel)}</div></div></a>`;
  });
  html += '</div></section>';
});
main.innerHTML = html;
function filter() {
  const q = document.getElementById('q').value.trim().toLowerCase();
  const showShorts = document.getElementById('shorts').checked;
  let n = 0;
  document.querySelectorAll('section').forEach(sec => {
    let any = false;
    sec.querySelectorAll('.card').forEach(c => {
      const ok = (!q || c.dataset.s.includes(q)) && (showShorts || !c.classList.contains('short'));
      c.classList.toggle('hidden', !ok); if (ok) { any = true; n++; }
    });
    sec.classList.toggle('hidden', !any);
  });
  document.getElementById('count').textContent = n + ' videos';
}
document.getElementById('q').addEventListener('input', filter);
document.getElementById('shorts').addEventListener('change', filter);
document.getElementById('size').addEventListener('input', e => document.body.style.setProperty('--w', e.target.value + 'px'));
jump.addEventListener('change', e => document.getElementById(e.target.value).scrollIntoView());
filter();
</script>
</body></html>
"""


def write_html(sections, path, meta):
    payload = json.dumps({**meta, "days": sections}, ensure_ascii=False)
    payload = payload.replace("</", "<\\/")  # keep titles from closing the script tag
    with open(path, "w", encoding="utf-8") as f:
        f.write(HTML_TEMPLATE.replace("__DATA__", payload))


def write_outputs(sections, out_dir, args, meta, final=True):
    if final and args.download_thumbs:
        log("Downloading thumbnails...")
        download_thumbs(sections, out_dir)
    meta["total_videos"] = sum(len(s["videos"]) for s in sections)
    write_json(sections, os.path.join(out_dir, "history.json"), meta)
    write_csv(sections, os.path.join(out_dir, "history.csv"))
    write_html(sections, os.path.join(out_dir, "index.html"), meta)


def save_all(state, out_dir, today, args, final):
    sections = [dict(s) for s in state["sections"] if s["videos"]]
    assign_dates(sections, today)
    sections = merge_sections(sections)
    meta = {"scraped_at": dt.datetime.now().isoformat(timespec="seconds"),
            "complete": final and state.get("reached_end", False)}
    write_outputs(sections, out_dir, args, meta, final)
    return sections, meta


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=APP_NAME + ": save your YouTube watch history with thumbnails.")
    ap.add_argument("--cookies", help="cookies.txt file (Netscape format). If left out, cookies are read from Firefox.")
    ap.add_argument("--firefox-cookie-db", help="Path to a specific Firefox cookies.sqlite (optional).")
    ap.add_argument("--out", default="yt_history_output", help="Output folder (default: yt_history_output)")
    ap.add_argument("--max-pages", type=int, default=0, help="Stop after this many pages (0 = no limit). Each page is ~20-100 videos.")
    ap.add_argument("--stop-before", help="Stop once the history reaches dates older than this (YYYY-MM-DD).")
    ap.add_argument("--delay", type=float, default=1.0, help="Seconds to wait between pages (default 1).")
    ap.add_argument("--download-thumbs", action="store_true", help="Also save thumbnails into the output folder for offline browsing.")
    ap.add_argument("--debug", action="store_true", help="Save raw YouTube responses to the output folder for troubleshooting.")
    args = ap.parse_args()

    out_dir = os.path.abspath(args.out)
    os.makedirs(out_dir, exist_ok=True)

    stop_before = dt.date.fromisoformat(args.stop_before) if args.stop_before else None
    today = dt.date.today()

    cookies = load_cookies(args)
    yt = YouTube(cookies)

    log("Opening your watch history...")
    data, page = yt.get_history_page()
    if args.debug:
        with open(os.path.join(out_dir, "debug_page0.json"), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)

    state = {"current_heading": None, "sections": [], "seen": set(), "reached_end": False}
    token = parse_items(find_history_items(data), state)
    count = sum(len(s["videos"]) for s in state["sections"])
    if count == 0:
        hint = os.path.join(out_dir, "debug_page0.json")
        with open(hint, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        sys.exit("Signed in, but found no videos on the first page.\n"
                 "Either you're not signed in (cookies expired: open youtube.com in Firefox and try again),\n"
                 f"history is paused/empty, or YouTube changed the page layout. Raw data saved to {hint}")
    log(f"Page 1: {count} videos so far ({state['sections'][0]['heading']} ...)")

    pages = 1
    try:
        while token:
            if args.max_pages and pages >= args.max_pages:
                log(f"Stopped at --max-pages {args.max_pages}.")
                break
            if stop_before:
                tmp = [dict(s) for s in state["sections"]]
                assign_dates(tmp, today)
                last = next((s["date"] for s in reversed(tmp) if s["date"]), None)
                if last and dt.date.fromisoformat(last) < stop_before:
                    log(f"Reached {last}, older than --stop-before {args.stop_before}.")
                    break
            time.sleep(args.delay)
            resp = yt.browse_continuation(token)
            pages += 1
            if args.debug:
                with open(os.path.join(out_dir, f"debug_page{pages - 1}.json"), "w", encoding="utf-8") as f:
                    json.dump(resp, f, ensure_ascii=False, indent=1)
            token = parse_items(find_continuation_items(resp), state)
            count = sum(len(s["videos"]) for s in state["sections"])
            log(f"Page {pages}: {count} videos so far (now at '{state['current_heading']}')")
            if pages % 10 == 0:
                save_all(state, out_dir, today, args, final=False)  # progress save
        else:
            state["reached_end"] = True
            log("Reached the end of your history.")
    except KeyboardInterrupt:
        log("\nStopped by you (Ctrl+C). Saving what was collected so far...")
    except urllib.error.HTTPError as e:
        log(f"\nYouTube returned an error ({e.code}). Saving what was collected so far...")

    sections, meta = save_all(state, out_dir, today, args, final=True)
    log(f"\nSaved {meta['total_videos']} videos across {len(sections)} days to {out_dir}")
    log("Open index.html in that folder to browse the thumbnails.")


if __name__ == "__main__":
    main()
