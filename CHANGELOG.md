# Changelog

## 1.0.0b1 (pre-release, 2026-12-22)

### Canvas Brief (Mac app and command line)

New
- The app opens on **Today**: one suggestion for what to do next, with the reason,
  then late work, today, tomorrow and the next seven days.
- One search field for work and files, a week view, and grades per course.
- Undo for *I did it* and for removing something.
- A first-run form that checks the address and token before saving them.
- Light and dark mode, keyboard use throughout, and windows down to 640 pixels wide.

Fixed
- A sync that is cut off, throttled or refused no longer drops work. Every page is
  read, requests wait when Canvas asks for it, and a course that fails keeps its old
  data and is named.
- A rejected token is told apart from a page you may not see, and the daily job says so.
- Late, missing, excused, graded and handed-back work follow what Canvas reports.
- Due dates are right across time zones and daylight saving changes.
- A locked database is no longer mistaken for a damaged one. A damaged database or
  settings file is set aside, not overwritten.
- The token is passed to the Keychain without appearing in the process list.
- Suggested work time no longer puts five blocks on one day.
- The app starts when its folder name contains quotes or other special characters.

Changed
- Existing data is read and upgraded in place. Items you ticked off stay ticked off.
- Syncing reads up to four courses at once.

Removed
- The Google sign-in. It asked for a permission that Google does not offer to this
  kind of sign-in, so it could not work. Google Docs in a Drive folder are still found.
- `--selftest` and `bin/daily`. Use `python3 -m canvas_brief daily`.

### Canvas App (web)

New
- Import a Canvas calendar feed (`.ics`). Importing a newer file updates changed dates
  without duplicates. Finished and deleted work stays that way.
- Today also shows tomorrow and the next seven days, and is the first screen on phones.
- Save and restore a backup. Undo after deleting. Browser Back works.

Fixed
- Lag when switching views and changing tasks in long lists.
- A failed save is reported. It used to be silent.
- Two tabs opened at the same time could end up with different keys.
- Exported calendar files escape semicolons.
- Text contrast in light and dark mode.

### Canvas App (iPhone, iPad and Mac)

Fixed
- "You're clear right now" could appear when Canvas had not answered. The app now says
  what it could not check and keeps the last data on screen.
- Canvas lists were cut off after ten pages. Throttling is now waited out.
- The token is only sent to your school's server, and only over HTTPS.
- A failed sync no longer counts as done for 30 minutes.
- Graded paper work and excused work count as done.

Changed
- Opens on School when a school is connected.
- A repeating task that was missed for a while comes back once, for today or later.

Removed
- The server, wire format, database setup and Slack manifest. They were unfinished:
  every sync address answered "not implemented", no app used them, and they were
  never deployed. The plan is still in `canvas-app/docs/ROADMAP.md`.
