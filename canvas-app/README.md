# Canvas App

Talk or type, and get one merged, private to-do list next to your school work. One SwiftUI app for iPhone, iPad and Mac (26.0+), a web app, and a shared Rust core.

Part of [canvas-brief](../README.md), which is no longer maintained. Nothing here is deployed or in an app store.

- **Talk for as long as you like.** Speech is transcribed **on the iPhone** (Apple SpeechAnalyzer). Audio is never stored or uploaded.
- **One list, no duplicates.** An AI turns the ramble into operations (add, update, merge, complete, cancel). The Rust change engine applies them with fuzzy de-duplication, and every update can be undone.
- **Cross-referenced.** Spoken tasks link to real items in Canvas, Google Classroom, Moodle, Apple Reminders, Calendar (including Google Calendar and Notion Calendar accounts), Notion and Google Tasks, plus any remote MCP server.
- **School tab.** Opens first when a school is connected: what is late, due today and next. Grades, missing work, announcements and per-course scores. Works with Canvas, Classroom, Moodle, or none of them.
- **Study Plan.** Fits due work into free study hours around your calendar, earliest deadline first, flags what won't fit, and exports blocks to a "Study Plan" calendar. Runs locally in Rust.
- **Learned study-time estimates.** Log time with the timer (it keeps running in the tab bar) or by hand. When you finish a task, its logged time trains a small on-device model (a one-layer network on log-minutes over title words and course, starting from a rule-based guess). Similar assignments then get better estimates, and the Study Plan schedules what's left.
- **Repeating tasks.** Say "gym every weekday at 7" or pick Repeat (daily, weekdays, weekly, every 2 weeks, monthly). Finishing one schedules the next; undo takes both back.
- **Quick capture everywhere.** Siri, Shortcuts, Spotlight and the Action Button: "Talk to Canvas App", "Add a task in Canvas App", "What's due today in Canvas App". Typed tasks understand dates ("read ch. 5 tomorrow at 3pm").
- **Reminders that respect privacy.** Optional due reminders (30 min before, or 9 AM for date-only tasks), an 8 AM summary with counts only, and an app badge, all scheduled on the phone.
- **Fast list care.** Swipe right to snooze to tomorrow or next week; long-press a list chip to rename or merge lists.
- **Habits that stick.** Apple Fitness–style daily rings (tasks and focus minutes), a streak with earned freezes, 10 awards, a weekly strip, and a celebration when you close your rings. Everything is derived from real work, on the device.
- **Focus sessions.** Swipe right on a task (or Start Focus in its details) for a 15–90 minute countdown with a big ring. Minimize it and it keeps counting in the talk bar; when it's up you get a notification, and ending it logs the time to the task and today's focus ring. Overtime is logged only if you say so.
- **What you need on the final.** On any course with a grade, set your goal and how much the final counts for to see the score you need. Worked out on the device, never saved.
- **Ticks you can take back.** A ticked task stays on screen, struck through, for a moment before it leaves; tap again to undo.
- **Themes.** Nine accent colours plus Light, Dark or System.
- **Hub.** New tasks can be copied to Reminders, Google Tasks or Notion, and completing one here completes the copy.

## On the Mac

The same app, built for macOS 26 with the same Rust core (about 42–50 MB of memory in Activity Monitor, 10 MB on disk).

- **Menu bar:** today's rings and streak, a capture field, what's due today and overdue (click to complete), Listen, Settings, Quit. Shows only a lock while locked.
- **Quick Capture from anywhere:** ⌃⌥Space opens a floating field over any app. Return adds the task (dates like "Friday 5pm" are understood), ⌘Return sends it through the de-identified AI pipeline, Esc closes. The panel is built on demand and freed when closed.
- **Keyboard:** ⌘N new task, ⌘1–⌘4 sections, ⌘R listen, ⌥⌘Z undo the last AI update, ⇧⌘P progress, ⇧⌘E export Markdown, ⇧⌘L lock, ⌘, Settings.
- **Drag and drop:** drop text from any app onto Tasks to add one task per line (also on iPad).
- **Security:** App Sandbox and Hardened Runtime; locks when the Mac sleeps, the screen locks or you switch users; while locked the task views aren't rendered at all. Touch ID or your password to unlock.
- **Open at Login** in Settings › Mac.

## Privacy model

| Layer | What happens |
|---|---|
| Speech | On-device SpeechAnalyzer. Nothing leaves the phone. |
| Storage | Everything is sealed with AES-256-GCM in Rust. The key lives in the Keychain (this device only, unlocked only), files use Data Protection *Complete* and are excluded from backup. Face ID / passcode lock. |
| Before any AI call | Student data is concealed on the phone: course names and codes → `[COURSE_1]`, grades and scores → `[GRADE_1]`, student/account IDs → `[ID_1]`, people (you, classmates, instructors) → `[PERSON_1]`, plus schools, places, emails, phones, addresses, birth dates, card numbers, URLs and IPs (Rust detectors plus Apple NLTagger and NSDataDetector). The same value always gets the same token, so cross-referencing still works. Tokens are restored on the phone. |
| LMS data from MCP | Canvas MCP tool results are scrubbed **field by field** before the model sees them (identity fields pseudonymised, `sis_user_id`/avatars/bios dropped, grades and course fields tokenised, free text scrubbed), building on [vishalsachdev/canvas-mcp](https://github.com/vishalsachdev/canvas-mcp)'s FERPA-conscious anonymization model (MIT). Turn on that server's own `ENABLE_DATA_ANONYMIZATION=true` as well for defence in depth. |
| Grades | Shown on the phone only, held in memory, never stored on disk, never sent to an AI. |
| AI | **On-device only**: Apple Foundation Models, nothing sent. **Private cloud**: OpenRouter restricted to zero-data-retention endpoints with `data_collection: deny`, or **your own server** (see below). |
| Audit | Settings › What Was Sent shows every outbound payload exactly as it left the phone. |

**Student privacy (FERPA):** no education record (grades, scores, course enrollment, student IDs, school or classmate/instructor names) is disclosed to an AI provider; only concealed placeholders leave the phone, and Settings › What Was Sent proves it request by request. Nothing is sold, used for ads or used for training. FERPA governs schools rather than apps a student chooses, so this is a design commitment, not a certification.

## Free AI with no key (Kilo)

Out of the box, Private cloud uses **Kilo (free)**: Kilo Gateway's free models, called straight from the app with no account, key or cost. Reasoning is turned off, so a long list comes back in about 5 seconds instead of 40 to 110. It's the same source [free-model-provider](https://github.com/OLLAMA123/free-model-provider) uses, without needing that server running. Names and identifiers are still removed on the device first, but free providers may keep what they receive, and MCP tools are off for this provider. Pick another free model in Settings › AI › Model.

When a model is rate-limited, missing, down or too slow (60 s), the app moves on: `nvidia/nemotron-3.5-super-vl:free`, then `baidu/ernie-5.5-flash-preview:free`, then `nvidia/nemotron-3.5-lightning:free`, then up to four other models Kilo lists as free right now. A model that fails sits out for its `Retry-After` time (2 minutes by default) so the next request skips it. If every cloud model is busy and Apple Intelligence is on, the on-device model lists the items instead, so nothing you said is lost.

For nothing to leave the device at all, choose **On-device only**: Apple's on-device model (Apple Intelligence on iPhone 15 Pro and later and Apple silicon Macs) does the work locally. It reads a long ramble in short stretches so no item is skipped, and only adds tasks: completing or cancelling by voice needs a cloud model, since the small model invents those.

Speech recognition makes mistakes, so the models are told to read for meaning: sound-alike words are matched against your courses and tasks ("buy oh two oh one" becomes BIO 201), self-corrections win ("Tuesday, no wait, Wednesday"), "scratch that" drops the last item, and a garbled word still becomes a task plus a short question. The recognizer is also given your course codes and task titles so it spells them right in the first place. Anything the app can't use is reported ("I couldn't make sense of one item") instead of silently dropped.

**Talking back.** Voice is always transcribed on the device. With Speak replies on (Settings › AI), replies to spoken updates are read aloud with an on-device voice, and when a reply asks you something ("Which class is the exam for?") the app listens for your answer and ends your turn after a short pause. Typed updates stay silent. For a more natural voice, download an Enhanced or Premium voice in System Settings › Accessibility › Spoken Content.

### Your own model server (free-model-provider)

Settings › AI › Provider › **Your server** works with [free-model-provider](https://github.com/OLLAMA123/free-model-provider) (Kilo Gateway and OpenCode free models) or any OpenAI-compatible server, such as Ollama or LM Studio. Default address `http://127.0.0.1:8787/v1`, which works from the Mac app and the iOS Simulator on the same Mac. A physical iPhone needs the gateway to listen on your LAN. Identifiers are still removed on the device, and MCP tools are off for this provider.

## Build

Requirements: Xcode 26, Rust (rustup), Node 24. Nothing here deploys anything.

```bash
./scripts/build-core.sh        # Rust core for iOS, iOS Simulator and macOS + Swift bindings
open ios/CanvasApp.xcodeproj   # set your Team, run on iPhone, iPad or My Mac
cargo test --workspace --exclude canvas_core_wasm
./scripts/canvas-test.sh      # the Canvas client against a stubbed network
./scripts/voice-test.sh       # spoken audio through the real Transcriber: Done keeps every word
```

Signed builds (your Team, even a free personal team) keep the vault key in the Keychain. An unsigned (ad-hoc) Mac build can't use that Keychain, so it keeps the key in the app's own sandbox container (`vault.key`, readable only by you, kept from other apps by macOS). A vault that can't be decrypted is moved aside as `store.unreadable-….cva`, never deleted.

Simulator screenshots with synthetic sample data: launch with the `-demo` argument (Debug builds only; it also skips the lock).

### Web app (local only)

```bash
cargo install wasm-bindgen-cli --version 0.2.130 && rustup target add wasm32-unknown-unknown
./scripts/build-web-core.sh    # Rust core -> WebAssembly (web/src/core, gitignored)
cd web && npm install && npm run dev    # landing page at /, app at /app/ (add ?demo on first run for sample data)
```

**Canvas on the web:** a browser may not call the Canvas API directly, so the web app imports Canvas's calendar feed. In Canvas: Calendar > Calendar Feed, download the `.ics` file, then pick it under Today or Settings. The file is read in the browser. It has no grades and does not say what was handed in.

Tasks, lists, smart lists, search, details, repeat, snooze, study time, the study plan and progress all run on the same Rust core as the Apple apps. Open Progress for daily goal rings, your streak, streak freezes, weekly history and awards. Goals and progress stay in this browser. The database is sealed with AES-256-GCM in IndexedDB under a non-extractable WebCrypto key. A browser can still clear its storage, so Settings has a backup you can save and restore. No AI and no voice on the web: a browser can't conceal student data as reliably as the Apple apps (no NLTagger), so nothing is sent anywhere. The production build adds a strict Content-Security-Policy meta tag; a host must also send `frame-ancestors 'none'`, HSTS and `Cross-Origin-Opener-Policy` as headers. Build with `SITE_URL=https://example.org npm run build` to add the canonical address, link preview image and sitemap for that host.

## Connecting things (all optional)

| Source | How |
|---|---|
| Canvas | Account › Settings › New Access Token; paste with your school's Canvas address. |
| Google Classroom + Google Tasks | Create an iOS OAuth client in Google Cloud (bundle id `app.canvas.CanvasApp`), enable the Tasks and Classroom APIs, paste the client id, Sign in with Google. |
| Moodle | Profile › Preferences › Security keys › "Moodle mobile web service" key. |
| Reminders / Calendar | Toggle in Sources. On-device EventKit. |
| Notion | Internal integration secret + database link (share the database with the integration). |
| MCP | Any Streamable-HTTP MCP server, e.g. [boyuchengz/canvas-mcp](https://github.com/boyuchengz/canvas-mcp) or [vishalsachdev/canvas-mcp](https://github.com/vishalsachdev/canvas-mcp) in HTTP mode. Only read-only tools (`get_`, `list_`, `search_`…) are offered to the model. |

## Layout

```
core/                 Rust crate canvas_core (UniFFI for Swift; feature "ffi")
  src/vault.rs        AES-256-GCM sealing
  src/redact.rs       de-identification / re-identification
  src/store.rs        encrypted task store, change engine, undo
  src/plan.rs         study planner
  src/estimate.rs     study-time estimator that learns from logged time
core-wasm/            wasm-bindgen wrapper of core for the web app
ios/CanvasApp/        SwiftUI app for iPhone, iPad and Mac
  AI/                 OpenRouter / own server, Apple on-device model, prompts, pipeline (Brain)
  Integrations/       Canvas, Classroom, Moodle, EventKit, Notion, Google, MCP
  Privacy/            on-device speech, entity detection
  Views/              Talk, Tasks, School, Study Plan, Sources, Settings
web/                  landing page (index.html) and web app (app/, Svelte 5 + Vite)
scripts/              build-core.sh, build-web-core.sh, canvas-test.sh, voice-test.sh
```

## Performance notes

- Canvas list endpoints follow `Link` pagination to the end or report an error, and wait when Canvas throttles.
- School platforms load in parallel, each platform's courses, missing work and announcements in parallel, and results are reused for 5 minutes when switching tabs.
- Google Classroom assignments are cached for 2 minutes (courses, missing work and cross-referencing share one fetch); Notion database schemas for 10 minutes; connected MCP servers for 5 minutes; Google access tokens until shortly before they expire.
- The Rust core is built with `opt-level = 3` and LTO; the UI keeps only the newest 150 messages in memory.

## Roadmap

See [docs/ROADMAP.md](docs/ROADMAP.md): the original plan for accounts, sharing and end-to-end encrypted sync. None of that is built.

## Status

- **iPhone:** built and run in the iOS 26.5 simulator with sample data.
- **iPad:** built and run in the iPad Pro 11-inch simulator (sidebar-adaptable tabs, record bar).
- **Mac:** builds for macOS 26 (universal Rust core, menu commands ⌘N and ⌘R, floating record bar). Not yet launched with a signed build.
- **Web:** built and run locally with the production CSP (add, complete, details, study plan, phone layout, data survives reload).

**Not yet verified on real hardware:** microphone and on-device transcription, Apple Intelligence mode, Face ID, EventKit writes, Google OAuth, and live Canvas, Classroom and Moodle accounts.
