# YT-History Scraper

Save your YouTube watch history (youtube.com/feed/history) to your own computer: the **title, link, channel, length and thumbnail** of every video, grouped by **the real date you watched it**. Browse it as a local thumbnail gallery, or search it from a simple text menu.

Handy when you remember a video by its thumbnail but not its title.

**Works on Windows 11** with Firefox and Python 3.8 or newer.

- **No cookies.txt needed** when you use Firefox: the scraper reads your YouTube sign-in from your Firefox profile.
- **Real dates:** headings such as "Today", "Yesterday", "Monday" and "Dec 3" become calendar dates.
- **Tag lookup:** paste any video link into the search menu to see its tags, category, publish date and description.
- **No extra packages:** it only uses Python's standard library (see `requirements.txt`).

## What's included

| File | What it does |
|---|---|
| `yt_history_scraper.py` | Downloads your history and writes the gallery, JSON and CSV. |
| `yt_history_search.py` | Menu-driven search over the scraper's output, plus tag lookup for a video link. |
| `requirements.txt` | Lists dependencies. There are none beyond Python itself. |

## Quick start

1. Install [Python](https://www.python.org/downloads/). On Windows 11, tick **"Add python.exe to PATH"** on the installer's first screen.
   `pip install -r requirements.txt` is safe to run but installs nothing, because no extra packages are needed.
2. Sign in to YouTube in Firefox and make sure watch history is turned on.
3. Open a terminal in this folder and run:

   ```
   python yt_history_scraper.py --max-pages 20
   ```

   (On Windows 11 you can open the folder in File Explorer, type `cmd` in the address bar and press Enter.)
4. Open `yt_history_output/index.html` in your browser.

When that works, run it again without `--max-pages` to get your whole history. Press **Ctrl+C** at any time and it saves what it has collected so far.

## Output

Everything goes into `yt_history_output/`, or the folder you pass with `--out`:

| File | Contents |
|---|---|
| `index.html` | Thumbnail gallery with one section per day. It has a filter box (title, channel, tags), a jump-to-date menu, a thumbnail size slider and a Shorts on/off switch. Click a thumbnail to open the video. |
| `history.json` | All videos grouped by day: `{"days": [{"date", "heading", "videos": [...]}]}` |
| `history.csv` | One row per video. Opens in Excel or Google Sheets. |
| `thumbs/` | Local thumbnail copies (with `--download-thumbs`). |
| `video_tags.json` | Tags you looked up in the search menu (option 9). |

Thumbnails come from `https://i.ytimg.com/vi/<VIDEO_ID>/hqdefault.jpg`.

## Scraper options

| Option | What it does |
|---|---|
| `--max-pages N` | Stop after N pages (each page holds roughly 20 to 100 videos). |
| `--stop-before YYYY-MM-DD` | Stop once the history reaches dates older than this. |
| `--download-thumbs` | Save every thumbnail locally, so the gallery works offline and still shows deleted videos. |
| `--out FOLDER` | Output folder (default `yt_history_output`). |
| `--delay SECONDS` | Pause between pages (default 1). Raise it if YouTube starts refusing requests. |
| `--cookies FILE` | Use a cookies.txt file instead of reading Firefox. |
| `--firefox-cookie-db FILE` | Use a specific Firefox `cookies.sqlite` file, for when you have several profiles. |
| `--debug` | Save YouTube's raw responses, for troubleshooting. |

## Searching

```
python yt_history_search.py
```

It asks for the output folder (press Enter for `yt_history_output`), then shows a menu:

```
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
```

- Separate words with spaces to require all of them (`weather houston`). Use `"quotes"` for an exact phrase and `-word` to exclude a word.
- Dates can be a day (`2025-03-14`), a month (`2025-03`) or a year (`2025`).
- **Tag lookup (option 9):** paste a video link (`youtube.com/watch?v=...`, `youtu.be/...` or `/shorts/...`) to see its title, channel, tags, category, publish date and description. It also tells you whether and when the video appears in your history. Results are saved to `video_tags.json`, so looked-up videos can be found with tag searches (options 1, 4 and 7). Tags aren't scraped for your whole history, because that would take one request per video.
- In the results list, type a number to open that video, `i` plus a number (for example `i3`) for its details, and `e` to export the results as a thumbnail gallery or CSV.

## Sign-in and privacy

By default the scraper copies Firefox's `cookies.sqlite` to a temporary file, so it works while Firefox is open. It reads only the `youtube.com` cookies and sends them only to youtube.com. Nothing is uploaded anywhere else.

If you use another browser, or reading Firefox fails, export a cookies.txt file instead:

1. Install a cookies.txt export extension (for example "cookies.txt" for Firefox).
2. Go to youtube.com, export the cookies for the current site, and save the file.
3. Run `python yt_history_scraper.py --cookies path/to/cookies.txt`

Your cookies are your YouTube login. Never commit or share cookies.txt. The included `.gitignore` keeps cookie files and scraper output out of git.

## Troubleshooting

| Problem | Fix |
|---|---|
| "no signed-in YouTube cookies" | Open youtube.com in Firefox and sign in, then run again. If you have several Firefox profiles, use `--firefox-cookie-db` or `--cookies`. |
| "found no videos on the first page" | History may be paused, or YouTube changed its page layout. Run with `--debug` and look at `debug_page0.json`. |
| HTTP 429 errors | YouTube is rate-limiting you. Wait, then use a larger `--delay`. |
| Wrong year on old dates | Headings without a year get their year from the headings above them, so a partial run that starts mid-history can be off. A full run from the top avoids this. |

## How it works

1. It loads `youtube.com/feed/history` (forced to English, so the date headings can be parsed) and reads the page's embedded `ytInitialData`.
2. It follows the page's "load more" continuation tokens through YouTube's internal `youtubei/v1/browse` endpoint, signed with the usual `SAPISIDHASH` header, just like the website does while you scroll.
3. It reads each date section and the videos inside it. It understands both the older `videoRenderer` and the newer `lockupViewModel` and Shorts layouts.
4. It converts the headings to dates and writes the output files.

YouTube changes its internal page format from time to time, so the parser may need updating. Pull requests are welcome.

## Disclaimer

This is an unofficial tool for downloading **your own** watch history for personal use. It is not affiliated with YouTube or Google. Use it at your own risk and respect YouTube's Terms of Service. Google Takeout is the official way to export your history, but its watch history export can be missing video links.
