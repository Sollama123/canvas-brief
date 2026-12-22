# Canvas Brief

> [!WARNING]
> **This project is no longer maintained. Use at your own risk.**
>
> It is left up as-is: no support, no fixes, no promises that it still works.
> Canvas, Google Drive and macOS keep changing.
>
> **It has been merged into [FocusLockAI](https://github.com/Sollama123/FocusLockAI)**.
> Go there for the thing that is actually being worked on.

Open it and see what is late, what is due today and what to do next, from your
Canvas courses. Everything stays on your Mac. MIT licensed, see [LICENSE](LICENSE).

![The Today view with sample data: a "Do next" panel with an essay due today, then late work and today's work.](assets/today.png)

## What is in this repository

| | What it is | Where |
| --- | --- | --- |
| **Canvas Brief** | A Mac app and command line tool in Python. Reads Canvas, ranks what is due and shows your own files next to the work they belong to. | [`canvas_brief/`](canvas_brief) (this page) |
| **Canvas App** | An app for iPhone, iPad and Mac (SwiftUI) and a web app (Svelte) on a shared Rust core. Spoken or typed tasks, a study plan and a focus timer. | [`canvas-app/`](canvas-app/README.md) |

The two share ideas but no code or data.

**How this relates to FocusLockAI.** FocusLockAI is a separate Mac study app with
its own, smaller Canvas screen: grades, missing work and deadlines, loaded when
you press Sync. "Merged" means the idea moved there. The code here was not copied,
and FocusLockAI does not read the data this app stores. The changes in
[CHANGELOG.md](CHANGELOG.md) were made here after that notice was written.

## What you see

- **Today** starts with one suggestion, *Do next*, and the reason for it. Below it:
  late work, today, tomorrow and the next seven days. Later work, work without a
  date and past-due items worth checking are folded away.
- **Week** shows the week as seven columns. *Plan work time* suggests 45-minute
  blocks after school, at most two a day. You can move or remove them, or save them
  as an `.ics` file for your calendar.
- **Courses** lists your grades and what is open in each course.
- **Search** (Cmd+F) looks through your work and your files.

*I did it* and the cross only change this app, never Canvas, and both have Undo.

If a sync fails, the last data stays on screen with a message that says what could
not be read. One course that does not answer does not stop the others.

## Set up

You need macOS 11 or later and Python 3.9 or later.

```bash
python3 -m venv .venv && .venv/bin/pip install pywebview
./build_app.py                # installs "Canvas Brief.app"; --build-only writes to ./dist
```

Open the app and enter two things:

1. Your school's Canvas address, for example `school.instructure.com`.
2. An access token. In Canvas: **Account > Settings > New Access Token**. If you
   pick an expiry date there, enter it here too and the app reminds you in time.
   Canvas limits how long student tokens last, and some schools do not allow them
   at all. If the button is missing, ask your school's IT team.

The app is a small launcher for the code in this folder. If you move the folder or
delete `.venv`, it tells you to run `build_app.py` again.

### Every morning

**Settings > Every morning** syncs in the background at a time you choose and can
send a notification with what to do next. It uses launchd, so the Mac has to be
awake.

### Your own files

Add a folder in **Settings > Your files** and matching files appear next to each
assignment. PDF, Word, PowerPoint, Excel, RTF, HTML and plain text are searched by
content. Google Docs in a Google Drive folder are found by name and open in your
browser. Files are only read, and nothing is uploaded.

macOS does not let a background job read Documents, Desktop, Downloads or Google
Drive. Files in those folders are looked up while the app is open.
`canvas-brief ingest` can copy documents from a synced folder to a folder like
`~/School` that the background job can read.

## Command line

Run `python3 -m canvas_brief <command>`. No packages are needed for these.

| Command | What it does |
| --- | --- |
| `doctor` | Check the address, token and folders |
| `sync` | Read Canvas and look for new files |
| `brief` | Write today's page as HTML (`--open` shows it) |
| `daily` | `sync`, then `brief`, then the notification. The scheduler runs this |
| `schedule` | Turn the daily sync on or off |
| `find <words>` | Search your files |
| `rescan` | Look for new files only |
| `ingest` | Copy documents from a synced folder to a local one |
| `export-ics` | Save the suggested work time for a calendar |
| `config` | `--base-url`, `--token` (asks for it), `--docs-dir`, `--show` |

## How it decides what comes first

Plain arithmetic in [`priority.py`](canvas_brief/priority.py), no AI. The nearest
deadline counts most. Exams, projects and essays count more than homework, and so do
many points or a course grade below 80%. Work that is a few days late ranks below
what you can still hand in on time. The reason is always shown.

Canvas decides what is missing. If something is past due and Canvas shows nothing
handed in but does not call it missing, it is listed under *Past due, worth
checking* and not as late.

## Privacy and safety

| | |
| --- | --- |
| Token | In the macOS Keychain (`canvas-token`). Not in a file, a log or a command line |
| Canvas | Read only: the client can only send GET requests, only to your school's address, only over HTTPS |
| Your files | Opened for reading only |
| Network | Your school's Canvas and nothing else. No analytics, no update check |
| Stored data | `~/.config/canvas-brief/`. **Settings > Your data** deletes it |

## Limits

- Scanned PDFs have no text to search.
- When Canvas hides a course total, the app adds up your graded work and marks it
  *estimate*. It does not know weighted groups or dropped scores.
- Files are matched by the words in their name and text, so a match can be wrong.

## Development

```bash
python3 -m unittest discover -s tests -t .
python3 tools/make_icon.py        # draws assets/AppIcon.icns again
```

The tests use a fake Canvas on this machine. They need no token, no network and no
packages. The version is in `canvas_brief/__init__.py`.
