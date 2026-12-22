# Canvas App Roadmap: iPad, Mac, web, Slack, accounts, sharing, end-to-end encrypted sync

> **Status: a plan, not a description.** The server, wire format and Slack parts were only scaffolding and have been removed from the repository. The web app and the iPad and Mac apps exist and work without an account. Nothing is deployed, and the project is no longer maintained.

## Context

Canvas App today is an iPhone-only, local-only app (SwiftUI + Rust privacy core, private repo `OLLAMA123/canvas-app`). All data lives in one encrypted file (`store.cva`) on one phone. The goal is to put the product on iPad, Mac, the web and Slack, with secure login, a database, and sharing with other people, without giving up the privacy promise. That promise is that no student data reaches an AI or the server in readable form.

Decisions made by the user (binding):
- **Accounts and sharing.** Study groups and shared lists, each person with their own login.
- **End-to-end encryption (E2EE).** The server stores ciphertext, public keys and minimal account metadata; it can never read tasks. Slack is limited accordingly.
- **Our own Rust server.** Axum + Postgres.
- **Website = landing page + full web app.**
- **Everything lives in the GitHub repo; nothing is deployed yet.**
  - Forbidden: hosting accounts, DNS, App Store/TestFlight uploads, publishing the Slack app, and production databases.
  - Server and web run only locally (`docker compose`, `cargo run`, `npm run dev`) and in CI. Deployment files may be committed but stay unused until the user says go.

Two things to say plainly up front:
1. **Scope.** This is seven new surfaces for a one-person project. Every phase below ships on its own. If time runs short, cut Slack first and web AI second. If web and Slack were dropped entirely, Apple's CloudKit (encrypted fields plus CKShare) would give E2EE sync and sharing across Apple devices with no server; that's the fallback.
2. **The web caveat.** Whoever serves the website's code could, in principle, read a web user's data. The plan narrows this (static hosting separate from the API, reproducible builds, published hashes), but it can't be eliminated. It must be disclosed, not hidden.

## Architecture

```
canvas-app/
  core/        Rust: domain, merge, envelope encryption, redaction, planner (UniFFI for Apple)
  core-wasm/   thin wasm-bindgen wrapper of core for the web app
  proto/       Rust: wire types shared by clients and server (no crypto logic)
  server/      Rust: Axum + Postgres (sqlx), webauthn-rs, Slack intake; never links core
  ios/         one multiplatform SwiftUI target: iPhone + iPad + Mac
  web/         landing page (static) + app (Svelte 5 + Vite SPA, no SSR)
  docs/        ROADMAP.md (this plan), threat-model.md, adr/
  docker-compose.yml   local Postgres + server for development only
```

- **Clients own all logic.** Swift and JS only handle the hardware key (Secure Enclave, WebCrypto) and the UI.
- **The server is an encrypted relay:**
  - auth (passkeys; Sign in with Apple and Google for identity only)
  - wrapped keys
  - encrypted records with compare-and-swap writes
  - invites
  - a sealed inbox for Slack
  - a live update stream (SSE)
- **Local storage stays as today:** one sealed `store.cva` with a device-only Keychain key. It moves behind a storage trait so the web can supply its own.

### Sync model: field-level last-writer-wins records, no operation log
- **Record format.** Each record is `{kind, value, clocks: {field: HLC}, deleted?: HLC}`. The HLC (hybrid logical clock) is (wall_ms, counter, device_id). Merge is one generic function: the higher clock wins per field. Unknown fields are preserved so older app builds can't erase newer ones.
- **Writes** carry `base_seq`. If the server has a newer version it returns 409; the client pulls, merges and retries. A per-vault sequence number drives `GET /records?since=`.
- **Record ids** are `HMAC(K_id, local_id)`: identical on every device, meaningless to the server.
- **Why records and not ops:** `apply_ops` isn't replayable. It uses random ids, `now()` and fuzzy dedupe against local state.
- **Required core changes (`core/src/store.rs`, `core/src/model.rs`):**
  - **128-bit ids.** `new_id` gives about 31 bits today, so cross-device collisions are likely. Prompts get short per-request aliases (#1, #2…) that `apply_ops` maps back.
  - **Tombstones** instead of hard deletes (`delete_task`), and diff-then-tombstone in `replace_references`.
  - **A `series` field on repeating tasks.** The next occurrence's id is `H(series ‖ due)`, so two devices completing the same repeat converge on one record.
  - **Per-field undo** (`{rid, field, before, after}`, applied only where the field still equals `after`). This replaces whole-task snapshots and fixes the existing undo shortcut.
  - **Append-only merge (union)** for messages, study sessions and change sets.
  - **The estimator is not synced.** It's rebuilt after each pull by replaying completed tasks with logged time.
  - **Injected clock and randomness, plus the storage trait.** These are needed for WASM: `SystemTime::now()` panics on wasm32, and `getrandom` needs the `js` feature.
- **What stays on one device:** settings, secrets, the timer, EventKit references (their ids differ per device), and LMS tokens (never synced). LMS references (assignments) do sync to your own vault so the web and Mac can see them.
- **Behavior changes once there's more than one device:**
  - "Erase" splits into *Erase this device* and *Delete everywhere*.
  - Due reminders become a per-device setting (default on for iPhone only).
  - Copies pushed to Reminders/Notion/Google Tasks are owned by the device that created them.
- **Migration from v1 to v2:**
  - Back up to `store.v1.bak.cva`.
  - Give every field the clock (updated_at, this device).
  - Mark old change sets as not undoable.
  - On first sync the vaults merge as a union; a one-time "possible duplicates" review follows.

### Keys, login and recovery
- **One crypto suite: HPKE (RFC 9180)** with P-256, HKDF-SHA256 and AES-256-GCM. Only CryptoKit, WebCrypto and RustCrypto/`hpke` are used, checked against the RFC test vectors.
- **Account Key (AK, 256-bit, versioned).** All personal records are encrypted under keys derived from it. AK is wrapped (encrypted) separately to:
  - each device's Secure Enclave key (P-256; a software key on devices without one)
  - the passkey's PRF output, so signing in on a new device also unlocks the data
  - a **mandatory recovery code**, shown at sync setup and confirmed by retyping one group
- **Account identity:**
  - IK, a signing key; its fingerprint is the user's "safety code".
  - EK, an encryption key signed by IK. Shared-list keys and Slack inbox items are encrypted to EK.
- **New device:** sign in with the passkey. If PRF works, the data unlocks immediately. Otherwise approve from an existing device by comparing a 6-digit code, which stops the server from slipping in its own device key.
- **Lost or stolen device:** revoke it, rotate AK to a new version, and require a new recovery code. Records are re-encrypted only when they're next written.
- **Lost every device:** the passkey (synced via iCloud or Google Password Manager) or the recovery code restores everything. With neither, the data is unrecoverable by design. Signing in with Apple/Google still works but starts an empty vault; state this clearly in the onboarding copy.
- **Sessions:** opaque tokens stored hashed. Access tokens last 1 hour; refresh tokens last 30 days and rotate. Reusing an old refresh token revokes the whole token family. A Devices screen lists and revokes sessions. The web uses HttpOnly SameSite=Strict cookies plus a required custom header.
- **No passwords and no email column.** Email is only used transiently by Sign in with Apple/Google.

### Sharing (study groups / shared lists)
- **Keys and roster:** each shared list has its own key, versioned on every membership change. Each version encrypts the previous key, so members can read history. The member list ("roster") is itself an encrypted record, so the server can't add anyone.
- **Invites:** `https://app.<domain>/join/<id>#<secret>`. The part after `#` never reaches the server. Invites are single-use, expire after 7 days, and the owner is notified of every join.
- **Removing someone** rotates the key to the remaining members, using public keys from the encrypted roster only. No bulk re-encryption; the removed person keeps only what they had already downloaded.
- **Roles:** owner and member. "Completed by Alice" is unsigned (members trust each other); this is documented.
- **FERPA:** a task's link to an LMS assignment (`ref_id`) is removed when it moves into a shared list, and grades never sync anywhere.
- **Metadata the server can still see:** who is in which list with whom. This goes in the threat model, with minimal retention.

### Web app
- **Origins:**
  - `<domain>`: static landing page and privacy policy, no analytics; also serves the file that links the domain to the iOS app (AASA)
  - `app.<domain>`: static SPA, hosted separately from the API
  - `api.<domain>`
- **XSS (a script injected into the page) means key theft, so:**
  - Strict CSP: `script-src 'self' 'wasm-unsafe-eval'`, `connect-src` only the API and OpenRouter, Trusted Types, `frame-ancestors 'none'`, COOP/COEP, HSTS.
  - Never render HTML or Markdown (lint-ban `{@html}`).
  - Treat shared-list text from other members as untrusted.
- **The Account Key lives only in WASM memory.** It's wiped after 15 idle minutes or when the tab closes. No offline cache in v1.
- **Web v1 scope:** tasks, lists, shared lists, typed quick-add, Slack inbox import, account and devices.
- **Cloud AI on the web only after redaction parity.** Apple's NLTagger isn't available in the browser, so:
  - add a first-name gazetteer and known synced entities to the Rust redactor (this helps iOS too)
  - gate on a labeled test corpus where web recall is at least iOS recall
- **Voice on the web is deferred.** Chrome's Web Speech sends audio to Google, and a local Whisper model is about 75 MB or more.

### Slack (capture only, because of E2EE)
- **Commands:** `/canvas add …`, a "Save to Canvas App" message shortcut, and `/canvas link`. Linking returns a one-time code to enter in the signed-in app.
- **Server handling:**
  1. Verify Slack's signature (timestamps within 5 minutes).
  2. Seal the text to the user's EK immediately and store it in `inbox`.
  3. Reply "Saved, encrypted."
- **Plaintext exists only in request memory.** Prove it with a canary test across the database dump and all logs.
- **On devices:** claim the item (so two devices don't both import it), decrypt it, then run it through the normal pipeline (quick-add or redacted AI).
- **No digests or task lists in Slack.** Workspace admins can read DMs, and that would put student data in a school's Slack. The marketing copy calls this "encrypted on arrival".

### Server API and database (sketch)
- **Endpoints:** `/v1/auth/{passkey,apple,google,recovery,refresh,logout}`, `/v1/devices`, `/v1/account` (DELETE for in-app deletion, GET export), `/v1/keys/*`, `/v1/enrollments/*`, `/v1/vaults/{id}/records` (GET since, POST `records:batch` with `base_seq`), `/v1/stream` (SSE), `/v1/lists/*`, `/v1/invites/*`, `/v1/inbox/*`, `/slack/{oauth,commands,interactivity}`.
- **Tables:**
  - accounts, passkeys, oidc_identities, devices, sessions
  - key wraps: key_wraps (personal), vault_key_wraps (shared lists)
  - vaults, vault_members, records (+ record_history: last 5 versions, 30 days)
  - invites, inbox (30-day TTL)
  - slack_installs (bot token encrypted with a server key), slack_links
  - audit_events (no content, no raw IPs)
- **Limits and hardening:** rate limiting (`tower_governor`), request bodies never logged, 64 KB per record, a storage quota per account, ciphertext padded to 256-byte buckets.

## Roadmap

Everything lands in GitHub via PRs. Nothing is deployed.

Status (2026-12-04): **P0** workspace and CI done (spikes for HPKE and passkey PRF still open). **P1** done in code (iPad simulator verified; Mac builds, real hardware pending). **P2** partly: core builds for wasm32 with an in-memory store; the v2 sync model is not started. **P3** scaffold only (routes answer 501, schema drafted). **P4** local-mode web app and landing page done; accounts, PRF unlock and the XSS/ZAP gates not started. **P5** not started. **P6** Slack signing + manifest only. **P7** not started. Nothing is deployed.

| Phase | Work | Done when |
|---|---|---|
| **P0 Foundations** | Cargo workspace (`core`, `core-wasm`, `proto`, `server`); GitHub Actions CI (cargo test/clippy/`cargo-deny`, xcodebuild iOS + macOS, web build); `docs/threat-model.md`, ADRs; spikes: core → wasm32, HPKE interop Rust ↔ CryptoKit ↔ WebCrypto, passkey PRF on iOS/macOS/Safari/Chrome | All spikes pass or have a written fallback |
| **P1 iPad + Mac** (no server) | `TARGETED_DEVICE_FAMILY = "1,2"`, macOS destination (`MACOSX_DEPLOYMENT_TARGET 26.0`, sandbox entitlements: network, mic, calendars); macOS slices in `scripts/build-core.sh`; `#if os(iOS)` around `AVAudioSession` (Transcriber.swift) and the record bar (`tabViewBottomAccessory` is unavailable on macOS, confirmed in the SDK), Mac toolbar record button + ⌘N/⌘F/⌘R commands; `TabView` `.sidebarAdaptable`; Keychain `kSecUseDataProtectionKeychain` on macOS | Builds and runs on iPad simulator + Mac locally; checked on real hardware by the user |
| **P2 Sync-ready core** (offline) | v2 model (128-bit ids, field clocks, tombstones, series ids, per-field undo, derived estimator), envelope encryption, v1 → v2 migration, storage trait, injected clock | Convergence fuzz tests green; v1 fixture migrates losslessly; core builds for wasm32 |
| **P3 Server + personal sync** (local only) | Axum + Postgres in `docker compose`; passkeys + PRF, device enrollment, recovery code, AK rotation, records API, SSE; Devices screen, in-app account deletion | Two simulators converge, including offline edits; plaintext canary absent from `pg_dump` and logs; recovery works with PRF and with the recovery code |
| **P4 Web app** (localhost) | Svelte SPA + landing page; PRF unlock; CSP; tasks + typed capture; shared code via `core-wasm` | No CSP violations; XSS corpus test green; OWASP ZAP baseline clean against localhost |
| **P5 Sharing** | Lists, invites, roster, key rotation, membership UI | Removed member can't decrypt the new epoch; a server-injected key is rejected |
| **P6 Slack capture** | Slack routes + inbox; Slack app manifest committed, not published | Signature/replay/double-claim tests pass; canary absent from logs |
| **P7 Launch readiness** (still not deployed) | Sign in with Apple + Google (identity only); web AI if the redaction gate passes; privacy policy; App Store privacy labels; deploy configs (Fly.io, static host) committed but unused; external pentest and crypto review scheduled | Checklist complete; user decides when to deploy |

## Risks

| Risk | Mitigation |
|---|---|
| Too much for one developer | Phases ship independently; cut Slack, then web AI; CloudKit fallback |
| Users lose keys | Mandatory recovery code, synced passkeys, plaintext export |
| Sync bug corrupts data | Convergence fuzzing, compare-and-swap writes, server record history, migration backup |
| Server serves malicious web code | Separate static host, reproducible builds + published hashes, honest disclosure |
| Weaker web redaction breaks the FERPA promise | No cloud AI on web until it matches iOS on a test corpus |
| Server swaps keys | Encrypted roster, invite secret in the URL fragment, enrollment code comparison |
| Crypto mistakes | Standard libraries only, RFC test vectors, external review |

## Verification

- **P1:** XCUITest smoke test (add, complete, undo, repeat) on iPhone, iPad and Mac destinations; `cargo test`.
- **P2:** `proptest` convergence simulation with N devices, random partitions and random ops. Every device ends identical, a repeating series never has duplicate open occurrences, and undo is idempotent. Plus the v1 migration fixture test.
- **P3:**
  - HPKE vectors in Rust, Swift and JS.
  - Envelopes sealed on one platform and opened on another.
  - `sqlx::test` server tests: conflicts, sequence ordering, access control, refresh-token reuse, rate limits.
  - End-to-end canary scan of the database and logs.
- **P4:** Playwright XSS corpus delivered through a second account's shared list; assert no script runs and no requests go to unlisted origins; PRF output never appears in a request.
- **P5:** Removal, stale epoch, forged roster and swapped public key are all rejected.
- **P6:** Bad signature, stale timestamp, replay and double claim are rejected.
- **CI on every PR:** all of the above that can run headless, plus `cargo-deny`, `osv-scanner`, and `npm audit`.

## Out of scope for now

Deployment of any kind, text CRDTs, a viewer role, Slack digests, push-notification sync, an offline web cache, voice on the web, syncing LMS tokens or other secrets.
