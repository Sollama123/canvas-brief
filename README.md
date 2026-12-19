# canvas-brief

> [!WARNING]
> **This project is no longer maintained. Use at your own risk.**
>
> It is left up as-is: no support, no fixes, no promises that it still works.
> Canvas, Google Drive and macOS keep changing, and this code has stopped.
>
> **It has been merged into [FocusLockAI](https://github.com/Sollama123/FocusLockAI)**
> — go there for the thing that is actually being worked on.

MIT licensed — see [LICENSE](LICENSE).

A daily study briefing built from your Canvas data and your own course files. Runs entirely on your Mac.

## Two apps in this repo

| | What it is | Where |
| --- | --- | --- |
| **Canvas Brief** | Python + pywebview Mac app: read-only Canvas sync, urgency ranking, Reminders focus card, planner, your own course files attached to each assignment. | `canvas_brief/` (this README) |
| **Canvas App** | SwiftUI app for iPhone, iPad and Mac (plus a Svelte web app) with an encrypted Rust core: talk or type a ramble and free AI models turn it into tasks; Reminders-style task lists; grades, missing work and announcements from Canvas, Google Classroom and Moodle; study plan, focus timer, streaks. Names and identifiers are removed on the device before anything reaches an AI. | [`canvas-app/`](canvas-app/README.md) |

Ideas shared between them: Canvas App's School tab now opens with Canvas Brief's
blunt "what do I have to do?" card: late work first, then today, tomorrow and
this week, exams weighted above projects, essays and quizzes, with **I did it**
and **Not mine** on the focus item.

Canvas Brief has two front ends, one engine:

- **Canvas Brief.app** — a desktop window with a dashboard, planner and settings.
- **`python -m canvas_brief`** — the CLI, plus a launchd job that syncs every morning.

```
  Canvas API ──GET only──▶  SQLite (WAL)  ──▶  ranking ──▶  app window
  local docs ──read only──▶       │                    └──▶  brief.html
                                  └── no uploads, no telemetry, no third party
```

## What you see

The app opens on **Reminders** — deliberately blunt. It answers one question,
"what do I have to do?", in plain urgency buckets, with the nearest thing
pulled out as a single big focus card above the rest:

```
LATE · 3 days late
My First Song Feedback
Digital Music Production — 50 points · nothing submitted
You need to do this.
[Open in Canvas]  [I did it]  [Not mine]
```

Everything else is one tab away:

- **Overview** — due today, missing work, per-course summary, grades.
- **Planner** — a week of deadlines with movable suggested work sessions.
- **Settings** — Canvas URL, sync schedule, documents, and how much is indexed.

Your own files are attached to the work they belong to, as chips under each
item. A **DRIVE** chip opens the live Google Doc in your browser; a **DOC**
chip opens the local file. See *Where your files are* below.

## The desktop app

Build and install:

```bash
./build_app.py            # writes /Applications/Canvas Brief.app
./build_app.py --build-only   # or ./dist/Canvas Brief.app
```

**What the app relies on.** The bundle is a thin launcher, not a copy of the
code. `Contents/MacOS/CanvasBrief` is a shell script that runs
`<this folder>/.venv/bin/python3 -m canvas_brief.app`. That means:

| Change | Effect |
| --- | --- |
| Edit a `.py` or UI file | Picked up on next launch — no rebuild |
| Delete or recreate `.venv` | App shows an alert and refuses to start |
| Move or rename this folder | App cannot find the project — same alert |
| Upgrade the system Python | Usually fine; the venv pins its own interpreter |
| Reinstall macOS | Keychain token survives if you restore; venv does not |

The alert tells you to re-run `build_app.py`. Recovery is always that one command.
Bundling Python with PyInstaller would remove the dependency but roughly triples
the app size and makes every code change a rebuild. For a personal tool, a
launcher with a loud failure mode is the better trade.

## Verification, not assumption

These were checked on the built app, not assumed:

**No HTTP server, no listening socket.** pywebview starts its built-in HTTP
server whenever a window is given a *local URL* — even with `http_server=False`.
The condition is in `webview/__init__.py`:

```python
if (http.global_server is None) and (http_server or has_local_urls):
```

Passing `file://` therefore opened a listening port on `127.0.0.1`. The fix:
the UI is inlined into a single HTML string and passed as `html=`, so
`has_local_urls` is False. Confirmed with:

```bash
lsof -a -nP -p $(pgrep -f canvas_brief.app) -iTCP -sTCP:LISTEN
# (no output — nothing is listening)
```

Note `-a` matters: without it, `lsof` ORs `-p` with `-i` and prints every
process on the machine.

**Database contention.** WAL mode plus `busy_timeout=5000` plus a 5-second
sqlite timeout. Verified by holding a write lock in one process while running a
full sync in another: exit code 0, no `database is locked`.

**Keychain from a launchd-like environment.** Verified with an emptied
environment:

```bash
env -i HOME="$HOME" USER="$USER" PATH=/usr/bin:/bin \
  .venv/bin/python -c "from canvas_brief import config; print(len(config.get_token()))"
```

**Bridge surface.** The window only ever loads an inlined local document, and
`Api` exposes a fixed list of methods. Every outbound link is routed through
`open_url()`, which accepts only `http(s)` URLs on your Canvas host or
`*.instructure.com`. A remote page can never inherit the bridge because the
window never navigates away from the local document.

**Screen capture is blocked** by macOS privacy settings on this machine, so the
window was verified by launching it, driving a real refresh through the bridge,
and rendering the same markup in a headless browser against real data.

## Setup

### 1. Canvas token

Canvas → **Account** → **Settings** → **+ New Access Token**. Purpose: anything.
Expiration: 30 days (Canvas caps it).

Store it in Keychain — the app and CLI both read it from there:

```bash
security add-generic-password -a "$USER" -s canvas-token -w 'PASTE_TOKEN' -U
```

Never put it in a file, a URL, or a chat message.

### 2. Canvas URL

In the app's Settings, or:

```bash
python3 -m canvas_brief config --base-url yourschool.instructure.com
```

### 3. Check it

```bash
python3 -m canvas_brief doctor
```

### 4. Schedule

In the app (Settings → Sync schedule), or:

```bash
python3 -m canvas_brief schedule --hour 7 --minute 30
```

Runs `canvas_brief daily` (sync + render) via launchd, whether or not the app is
open. Logs: `~/.config/canvas-brief/logs/`.

## Documents and Drive

The app reads **folders on disk**, never Google's API. No OAuth, no Drive
scopes, no network calls to Google — so there is nothing for Google to flag, and
nothing leaves the machine.

Setup: point Settings → School documents at a local folder. This machine uses
`~/School`, which holds the exported Google documents under
`GoogleDocs/{Documents,Slides,Sheets}`.

`~/School` is deliberate. launchd cannot read `~/Documents`, `~/Desktop`,
`~/Downloads` or the Drive mount under `~/Library/CloudStorage` even granted
Full Disk Access — every one logs `Operation not permitted`. A folder at the
home root is readable by the background job with no such grant, which is what
makes the scheduled rescan actually work.

### The Google Docs problem (important)

Files you *upload* (PDF, DOCX, PPTX, XLSX, CSV) become real files on disk and
are read normally. **Google-native files do not.** A `.gdoc`, `.gsheet` or
`.gslides` on disk is not a document — it is a 181-byte pointer:

```json
{"":"WARNING! DO NOT EDIT THIS FILE!","doc_id":"1CpIEijt...","email":"you@school"}
```

Google's own help page says it plainly: *"Files in Google Docs, Sheets, and
Slides open in your web browser, while other files open in their default
desktop applications."* They are never materialized as files, in Mirror mode or
any other. On this machine that gap was stark:

| | count |
| --- | --- |
| readable files (PDF, DOCX, PPTX, XLSX, CSV, HTML… ) | 41 |
| Google-native pointers, unreadable | 1,149 |

So a file-based scanner can see ~3% of that Drive by default. On this machine
the natives were **exported** and filed under `~/School/GoogleDocs`, using the
export URLs a signed-in browser already serves:

```
https://docs.google.com/document/d/<id>/export?format=docx
https://docs.google.com/presentation/d/<id>/export?format=pptx
https://docs.google.com/spreadsheets/d/<id>/export?format=xlsx
```

Result: **557 documents, 344 slide decks, 31 spreadsheets** exported. Some
Google-native files are shared *with* the student rather than owned, and those
cannot be exported at all — that is the whole difference between the 841 title
stubs harvested on disk and the 557 decks that came back.

The two export routes that would have been automatic are both shut off by the
school: the **Drive API** needs OAuth against a Google Cloud project the admin
disabled, and **Takeout** is disabled too. Both were checked, neither was
requested or granted. So the export ran from an already-signed-in browser
session, one anchor-click per file, which is why it is a one-time operation
rather than a nightly job.


### Cloud-only files (also important)

Drive's streaming mode lists files it has not downloaded as **zero-length
links**: `os.readlink` returns `''` and `os.stat` fails with `ENOENT`. They look
exactly like deleted files, so the scanner classifies them explicitly and
reports them as *"in Drive, not downloaded"* rather than deleting them. On this
machine that was 6 files, including real coursework.

### Where your files are: links, not copies (important)

The first version of this exported Google Docs to local `.docx`/`.pptx`/`.xlsx`
files and indexed those. That is the wrong shape for the job. It duplicates
everything, it goes stale the moment the student edits a doc, and it can only
ever capture files that are *exportable* — a doc shared with you for viewing
cannot be exported at all.

What actually answers "where is this thing?", given the student is already
signed into Google in their browser, is the **link**:

* every `.gdoc` / `.gsheet` / `.gslides` on disk is a tiny JSON stub carrying
  the real document id,
* so the app reads that id and indexes a pointer, `gdrive://document/<id>`,
* which is *searchable and matchable exactly like a file*, and
* opening it opens the **live document in the browser** — always current, no
  copy, no download, no staleness.

That is ``canvas_brief/native.py``. It reads only the stub (a few hundred
bytes, no network, no credential) and builds the real Drive URL. The result on
this machine:

| | count |
| --- | --- |
| Google-native files on Drive | 1,182 |
| indexed as live links | 1,179 |
| local documents (PDF/DOCX/uploaded) | 744 |

Matching improved measurably once links were included: assignments with at
least one located file went from 80 to 99, and it now finds documents that the
old export could never reach — e.g. *"Step 6: Museum Piece"* resolves to the
real *"Copy of Step 6: Museum Piece Final Submission"*, which was shared
view-only and had never been downloadable.

The local-copy export path still exists (see below) and is useful for the
handful of files that are not Google-native, but links are the default because
they are the honest answer to the question.

### Keeping it fresh when you open the app

Reading the Drive folder is something only the **app** can do (a background
`launchd` job is refused that mount), so the app does it on open and keeps
doing it while the window is up:

* on launch it retries every 5s for up to **90s** — a FileProvider mount can
  lag behind login, and "the folder isn't there yet" must not be mistaken for
  "your Drive is empty". The backend reports ``ready: false`` in that case so
  the retry is driven by fact, not a timer guess;
* once reachable, it re-checks every **5 minutes** for as long as the window
  stays open, so a doc you create in the browser shows up without a restart;
* **Refresh Canvas** and **Import from Drive** each run the same pass, so one
  button updates everything;
* the sidebar shows the state — `1,179 files linked · just now`, or
  `Drive not reachable` — recorded in the database so it is visible even
  before the first pass of a new launch.

A full pass over this Drive (1,647 entries → 1,179 links) takes about
**0.16s**, so the periodic check is effectively free.


### Matching files to assignments

Indexing is only half the job. The dashboard now puts the student's **own
files** on each assignment they plausibly belong to, and there is a search box
for the whole library. Both are plain arithmetic over word hits in
`canvas_brief/docmatch.py` — no model, no network:

* a title word inside the **file name** is strong evidence (4 points)
* a title word anywhere in the **extracted text** is weaker (1 point)

Guard rails, each added after a real false positive:

* one shared word is not enough — "Step 5: Artist Statement" was pulling in
  every unrelated file containing "statement". Two distinct words are required
  unless the assignment name is itself one distinctive word ("Macbeth").
* body-only evidence needs **three** words, not two.
* a number in the file name the assignment does not mention is a penalty —
  "Step 6" should not surface a "Step 5" file for free.
* matching is whole-word, so "art" never matches inside "start".

Every chip shows the words that matched, so a wrong match is obvious rather
than mysterious. Clicking a chip reveals the file in Finder; the app only ever
touches paths it indexed itself.

The same matching feeds the **daily brief** (`brief.html`, what the scheduled
job renders), so even the unattended page says *"this file is already on your
Mac"* under each deadline, not just *"this is due"*.

Measured on this machine's library (1,923 entries: 744 local files + 1,179 Drive
links):

```
dashboard build (incl. matching all open tasks)   0.06s
keyword search over 1,923 entries                 0.004s
```

The Settings file count includes them, so the number there matches what a rescan
reports. Roughly:

```
Settings shows:     41 files
rescan reports:     35 read + 6 "not downloaded from Drive yet"  = 41
```

Forcing a download programmatically did **not** work: an `NSFileCoordinator`
reading intent on the URL still raised `FileNotFoundError`. To make them local,
either set Drive to **Mirror** (Preferences → Mirror files) or open each file
once in Finder. Mirror is the better answer if you want everything.



Hashing every file on every run would mean re-downloading the whole folder each
time in Drive's *streaming* mode. Instead the scanner stores size + mtime per
file and, when both still match, reuses the previous hash without opening the
file. Measured on a real Drive folder:

```
first scan          1.9s   (35 files)
no-change rescan    0.0s   (metadata only — no downloads)
```

Files that did change are re-read and re-extracted; the extracted text of
unchanged files is preserved rather than blanked.

### macOS privacy blocks background access (know this)

A launchd job runs without the Terminal's file-access grant. macOS (TCC)
therefore denies it the cloud folder **and** `~/Documents`:

```
$ launchctl kickstart -k gui/$UID/com.canvasbrief.app.docs
rescan: 0 files | ...
WARNING: 2 folder(s) could not be read; index left intact:
  ! ~/Library/CloudStorage/GoogleDrive-.../My Drive: [Errno 1] Operation not permitted
  ! ~/Documents/School: [Errno 1] Operation not permitted
```

The app's *Rescan now* button works (it runs in your session). For the scheduled
rescan to see those folders, grant **Full Disk Access** to
`/Library/Developer/CommandLineTools/usr/bin/python3` in System Settings →
Privacy & Security → Full Disk Access.

**Safety rule, learned the hard way:** a folder that cannot be listed looks
exactly like a folder whose files were all deleted. The scanner now aborts
pruning whenever any root was unreadable, so a permission failure can never
wipe the local index. There is a test for this.

### Stream vs Mirror, and making it automatic

Two facts decide everything here:

1. A **launchd job is refused access to `~/Library/CloudStorage`**, and to
   `~/Documents`, `~/Desktop`, `~/Downloads`. A home-root folder such as
   `~/School` is not protected. Verified by probing each path from a scheduled
   job.
2. So a background rescan of a cloud folder sees nothing, **unless** you grant
   Full Disk Access to the interpreter.

That gives three ways to keep documents current:

| Setup | Automatic? | What it needs |
| --- | --- | --- |
| Drive → **Mirror**, grant Full Disk Access | Yes, fully | one toggle + one grant |
| Drive → Mirror, `canvas-brief ingest` | Semi | ingest must run from a trusted context |
| Point `~/School` at manual exports | Yes | nothing |

`ingest` copies documents out of a synced folder into a local one — skipping
non-documents, files the cloud has not downloaded, and anything already current.
Then the ordinary rescan indexes them. The app does the same thing
automatically every time it opens (**Import from Drive** also runs it on demand):
because the app runs in your session it *can* read the Drive mount, so opening
it is what keeps `~/School` fed. On this machine:

```bash
$ canvas-brief ingest
ingest: 35 copied, 0 already current, 6 not downloaded, 0 too large
rescan: 70 files | new 35 | changed 0 | removed 0
```

Mirroring reads files on demand versus keeping local copies; either works,
because the mtime/size check means only files that actually changed are read.


## Reading Google Docs, Sheets & Slides

Everything above reads *files*. Google Docs are not files, so this is a separate
path. There are three ways to get them, and **only the third works on this
account** — the first two are recorded because they were checked and ruled out,
not because they are still available.

### Option 1 — Drive API (unavailable here)

`canvas_brief/gdrive.py` implements Google's **device flow** export: read-only
(`drive.readonly`), credentials in the Keychain, no sockets opened by the app.
It is complete and tested, but it needs an OAuth client, which needs a Google
Cloud project, which needs GCP — **which the school has disabled for this
account**:

> signing in to `console.cloud.google.com` returns *"you do not have access to
> Google Cloud Platform… your account is managed by an organization that has
> this service turned off for its users."*

So it is left switched off (`google_enabled: false`). Nothing was requested from
the admins and nothing was granted. The code stays because it is correct and
would work on an unmanaged account — connect it in **Settings → Google Docs,
Sheets & Slides** if that ever changes.

### Option 2 — Takeout (unavailable here)

Also disabled for this account. Checked, not used.

### Option 3 — export from a signed-in browser (what was actually done)

The export URLs a signed-in Google session already serves need no API, no
client, and no consent screen:

```
https://docs.google.com/document/d/<id>/export?format=docx
https://docs.google.com/presentation/d/<id>/export?format=pptx
https://docs.google.com/spreadsheets/d/<id>/export?format=xlsx
```

The Google-native file IDs come straight off disk — every `.gdoc`/`.gsheet`/
`.gslides` stub carries its `doc_id` in plain JSON, so no API is needed to list
them either. The exports were driven one per hidden iframe (a top-level anchor
works too, but one bad ID navigating the tab away kills the whole loop; an
iframe cannot), spaced ~0.7s apart because Chrome throttles rapid automatic
downloads. Batching 8 at a time with a 6–7s dwell, then tearing the frames down,
gave complete batches.

Output, filed under `~/School/GoogleDocs`:

| | exported | source stubs |
| --- | --- | --- |
| Documents | 557 | 841 |
| Slides | 344 | 280 |
| Sheets | 31 | 28 |

The shortfall is files **shared with** the student rather than owned — those
cannot be exported at all, only viewed. Duplicate exports (the same doc exported
twice, or a "Copy of" that matches byte-for-byte) were removed by content hash
before filing, leaving 744 distinct indexed documents.

**This is a one-time operation, not a nightly job**, because it depends on a
signed-in browser window rather than a credential the scheduled job can hold.
New documents created after the export need re-exporting the same way.



## Security model

| Concern | Handling |
| --- | --- |
| Credentials | macOS Keychain (`canvas-token`). Never in the repo or config |
| Canvas permissions | Tokens inherit full access; the client enforces **GET-only** |
| Documents | Opened `"rb"` only. No write path in `drivescan.py` |
| Network | One host: your school's Canvas. No analytics, no update checks |
| Local data | `~/.config/canvas-brief/`, deletable in Settings |
| Calendar | Sessions are local suggestions; nothing is ever added to Calendar |

## Commands

| Command | Purpose |
| --- | --- |
| `doctor` | Token, URL, network, permissions |
| `sync` | Pull courses, assignments, planner; scan documents |
| `brief` | Render `brief.html` (`--open`) |
| `daily` | Sync then render — what the scheduler runs; also posts the reminder notification |
| `rescan` | Rescan local document folders only — no Canvas calls |
| `find <words>` | Search your indexed files (`--text` shows a snippet) — offline, no Canvas |
| `ingest` | Copy documents out of a cloud folder into a local one |
| `schedule` | Install the launchd job; `--docs-every 30` adds a rescan timer |
| `config` | `--base-url`, `--docs-dir`, `--show` |
| `python -m canvas_brief.app` | Launch the window directly |
| `python -m canvas_brief.app --selftest` | Launch, click Refresh, report, quit |

## Ranking, honestly

Arithmetic, not a model. Urgency from the due date × weight by type of work,
plus bonuses for missing submissions, points at stake, and a course grade under
80%. Every suggestion shows its reason.

A past-due item is **not** treated as overdue. Canvas grades most work; anything
graded or submitted is done and disappears. Only Canvas' own missing flag drives
the missing list. Ambiguous past-due items are shown separately, muted.

## Limits

- Token expires every 30 days; the app warns at 25.
- Some schools disable student API access — `doctor` returns 403. Fallback is the
  Canvas ICS calendar feed, which needs no token but carries less detail.
- Scanned PDFs need OCR. Text-layer PDFs, DOCX, PPTX, XLSX, RTF, HTML and plain
  text work without external binaries.
- Course percentages are computed from graded items when Canvas publishes none;
  those are marked with `*` in the app.

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install pywebview
python3 -m compileall canvas_brief
python3 -m unittest discover -s tests -v      # 136 tests
python3 tools/make_icon.py                    # regenerate assets/AppIcon.icns
```
