import Foundation
import LocalAuthentication
import Observation
import SwiftUI

@MainActor
@Observable
final class AppModel {
    /// One model for the UI and for Siri / Shortcuts intents.
    static let shared = AppModel()

    let settings = AppSettings()
    let transcriber = Transcriber()
    let speaker = Speaker()

    private(set) var store: Store?
    private(set) var tasks: [TaskItem] = []
    private(set) var messages: [Message] = []
    private(set) var changeSets: [String: ChangeSet] = [:]
    private(set) var references: [Reference] = []

    var isProcessing = false
    var status: String?
    var errorMessage: String?
    var isLocked: Bool
    var isSyncing = false
    var lastSync: Date? = UserDefaults.standard.object(forKey: "lastSync") as? Date {
        didSet { UserDefaults.standard.set(lastSync, forKey: "lastSync") }
    }
    /// Bumped on every applied change set, for haptics.
    var appliedCount = 0
    var tab: AppTab = .talk
    /// The list or smart list shown on Tasks; the Mac sidebar and the iPhone chips both set it.
    var taskScope: TaskFilter = .all
    /// Set by ⌘N; the Tasks tab opens its new-task sheet and clears it.
    var newTaskRequested = false
    /// The task open in the detail sheet. One sheet for the whole list instead of one per row keeps scrolling light.
    var editingTask: TaskItem?
    /// The typed-input sheet. Presented from the root: a sheet inside the tab bar accessory never appears.
    var showTyping = false
    /// Set by ⇧⌘P; the Tasks tab presents its Progress sheet.
    var showProgress = false
    /// Streak, daily rings and awards, recomputed from history on every reload.
    private(set) var progress: DailyProgress?
    private var progressGoals: Goals?
    /// A moment worth marking: shown once, then cleared by the overlay.
    var celebration: Celebration?

    init() {
        isLocked = settings.lockEnabled
        if !settings.schoolSources.isEmpty { tab = .school } // open on what is due
        #if DEBUG
        if ProcessInfo.processInfo.arguments.contains("-demo") { isLocked = false } // screenshot runs only
        QuickAdd.selfCheck()
        assert(abs(GradeMath.needed(current: 80, goal: 90, finalWeight: 0.2) - 130) < 0.001)
        assert(abs(GradeMath.needed(current: 91.4, goal: 90, finalWeight: 0.25) - 85.8) < 0.001)
        assert(FocusView.clock(1500) == "25:00" && FocusView.clock(3725) == "1:02:05")
        // Speech with no punctuation still splits into on-device-sized pieces, losing no words.
        let ramble = String(repeating: "buy milk and eggs ", count: 80)
        let pieces = Brain.chunks(ramble, limit: 500)
        assert(pieces.count > 2 && pieces.allSatisfy { $0.count <= 500 } && pieces.joined().split(separator: " ") == ramble.split(separator: " "))
        assert(HTTP.nextLink(#"<https://x/api?page=2>; rel="next", <https://x/api?page=9>; rel="last""#)?.absoluteString == "https://x/api?page=2")
        assert(HTTP.nextLink(#"<https://x/api?page=9>; rel="last""#) == nil)
        #endif
        open()
    }

    // MARK: Store

    private static func vaultDirectory() throws -> URL {
        try FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true)
            .appending(path: "Vault", directoryHint: .isDirectory)
    }

    private func open() {
        #if DEBUG && os(macOS)
        // Window snapshot runs: a throwaway demo vault, never the real one or its Keychain key.
        if Snapshot.isRunning {
            isLocked = false
            let path = Snapshot.directory.appending(path: "store.cva")
            try? FileManager.default.removeItem(at: path) // last run's file was sealed with another key
            store = try? Store.open(path: path.path, key: generateKey())
            if let store { DemoData.load(into: store) }
            reload()
            return
        }
        #endif
        do {
            var dir = try Self.vaultDirectory()
            // Files created inside inherit "complete" protection: unreadable while the phone is locked.
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true, attributes: [.protectionKey: FileProtectionType.complete])
            var values = URLResourceValues()
            values.isExcludedFromBackup = true // the key never leaves this device, so a backup copy is useless
            try? dir.setResourceValues(values)
            let path = dir.appending(path: "store.cva")
            let key = try Keychain.vaultKey(in: dir)
            var notice: String?
            do {
                store = try Store.open(path: path.path, key: key)
            } catch CoreError.Crypto {
                // Sealed with a key this Mac no longer has (earlier builds lost it), so it can never open
                // with this one. Keep it aside, untouched, and start a fresh vault so the app works again.
                let aside = dir.appending(path: "store.unreadable-\(Int(Date.now.timeIntervalSince1970)).cva")
                try FileManager.default.moveItem(at: path, to: aside)
                store = try Store.open(path: path.path, key: key)
                notice = "Your earlier tasks couldn't be opened: an earlier version of the app lost their encryption key. They're kept, still encrypted, as \(aside.lastPathComponent), and everything works again from here."
            }
            if let notice { _ = try? store?.addMessage(role: .system, text: notice, sentPayload: nil, model: nil, changeSetId: nil) }
            if ProcessInfo.processInfo.arguments.contains("-demo"), store?.tasks().isEmpty == true { DemoData.load(into: store!) }
            reload()
        } catch {
            // A Keychain problem is temporary; erasing would throw away data that is fine.
            let advice = (error as NSError).domain == "Keychain" ? "" : " You can start over with Settings › Erase All Data."
            errorMessage = "Couldn't open your encrypted data: \(error.localizedDescription)\(advice)"
        }
    }

    func reload() {
        guard let store else { return }
        // Only the recent thread is held in memory; older history stays encrypted on disk.
        tasks = store.tasks()
        messages = store.recentMessages(limit: 150)
        changeSets = Dictionary(store.recentChangeSets(limit: 150).map { ($0.id, $0) }, uniquingKeysWith: { $1 })
        references = store.references()
        if timerTaskID != nil, timerTask == nil { stopTimer(logging: 0) } // its task was deleted; 0 skips logStudy, which would reload again
        updateProgress()
        scheduleNotifications()
    }

    func refreshProgress() {
        updateProgress(celebrate: false)
        scheduleNotifications()
    }

    private func updateProgress(celebrate: Bool = true) {
        guard let store else { return }
        let goals = settings.goals
        let next = store.progress(now: Int64(Date.now.timeIntervalSince1970), timeZone: DeviceProgressTimeZone(zone: .current),
                                  goalTasks: UInt32(max(1, goals.tasks)), goalMinutes: UInt32(max(0, goals.minutes)))
        // Celebrate only what the user just did: not the first load, and not a goal they just lowered.
        if celebrate, let old = progress, progressGoals == goals {
            let had = Set(old.awards.filter { $0.earnedDay != nil }.map(\.id))
            let sameDay = old.week.last?.day == next.week.last?.day
            if let award = next.awards.first(where: { $0.earnedDay != nil && !had.contains($0.id) }) {
                celebration = .award(award)
            } else if next.goalMetToday && !(sameDay && old.goalMetToday) {
                celebration = .goal(next)
            } else if next.activeToday && !(sameDay && old.activeToday) {
                celebration = .streak(Int(next.streak))
            }
        }
        progress = next
        progressGoals = goals
    }

    private var notifyTask: Task<Void, Never>?

    /// Re-plan reminders a moment after the list settles (many reloads come in bursts).
    func scheduleNotifications() {
        notifyTask?.cancel()
        let tasks = tasks, due = settings.dueReminders, summary = settings.morningSummary
        let streak = settings.goals.streakReminder ? progress : nil
        notifyTask = Task {
            try? await Task.sleep(for: .seconds(1))
            guard !Task.isCancelled else { return }
            await Notifier.reschedule(tasks: tasks, dueReminders: due, morningSummary: summary, streak: streak)
        }
    }

    var lists: [String] {
        // A list stays after its last task is ticked off; only cancelled tasks don't keep it.
        Array(Set(tasks.filter { $0.status != .cancelled }.map(\.list))).sorted()
    }

    func reference(_ id: String?) -> Reference? {
        guard let id else { return nil }
        return references.first { $0.id == id }
    }

    // MARK: Voice

    /// True while a reply is read aloud, so the composer can offer Stop.
    private(set) var isSpeaking = false
    /// True while the mic reopened on its own to hear the answer to a question.
    private(set) var listeningForAnswer = false
    private var replyInterrupted = false

    func toggleRecording() async {
        switch transcriber.phase {
        case .listening:
            await finishRecording()
        case .idle:
            stopSpeaking() // tapping the mic while it talks interrupts it
            await transcriber.start(vocabulary: vocabulary)
            if let error = transcriber.errorMessage { errorMessage = error }
        default:
            break
        }
    }

    /// Throws away what was heard so far.
    func cancelRecording() async {
        await transcriber.cancel()
    }

    #if DEBUG
    func debugSpeaking(_ on: Bool) { isSpeaking = on }
    #endif

    func stopSpeaking() {
        replyInterrupted = true
        speaker.stop()
    }

    private func finishRecording() async {
        let text = await transcriber.stop().trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return noteSilence() }
        if settings.processOnStop { await converse(text) } else { pendingTranscript = text }
    }

    /// A recording that came back empty used to do nothing at all; say why it happened.
    private func noteSilence() {
        let hint: String
        if transcriber.peak > Transcriber.voiceLevel {
            hint = "I heard sound but couldn't make out any words. Try again closer to the mic, or type it below."
        } else {
            #if os(macOS)
            hint = "Your Mac's microphone only sent silence, so there was nothing to transcribe. Check System Settings › Privacy & Security › Microphone (Canvas App switched on) and Sound › Input (the right mic picked), then try again."
            #else
            hint = "The microphone only sent silence. Check Settings › Privacy & Security › Microphone, and that no other app is using it, then try again."
            #endif
        }
        _ = try? store?.addMessage(role: .system, text: hint, sentPayload: nil, model: nil, changeSetId: nil)
        reload()
    }

    /// Transcript waiting for review when "Process when I stop" is off.
    var pendingTranscript: String?

    /// A spoken turn: update the list, say the reply aloud, and listen for the answer when it asked something.
    private func converse(_ text: String) async {
        needsAnswer = false
        guard let reply = await submit(text), settings.talkBack, !isLocked else { return }
        replyInterrupted = false
        isSpeaking = true
        await speaker.say(reply)
        isSpeaking = false
        // Stopping the voice also means "not now" to the follow-up question.
        // Only a reply that saved nothing (or skipped items) is waiting for an answer; a confirmation is not.
        if reply.hasSuffix("?"), needsAnswer, !replyInterrupted, transcriber.phase == .idle { await listenForAnswer() }
    }

    /// Hands-free follow-up: the answer ends after a short pause, and the mic closes if nothing is said.
    private func listenForAnswer() async {
        listeningForAnswer = true
        defer { listeningForAnswer = false }
        await transcriber.start(vocabulary: vocabulary)
        if let error = transcriber.errorMessage { errorMessage = error; return }
        let opened = Date.now
        // Goes by the mic level, not the words: they show up after a lag, and waiting on them
        // used to cut people off mid-sentence or throw the answer away.
        while transcriber.phase == .listening {
            try? await Task.sleep(for: .milliseconds(250))
            if let voice = transcriber.lastVoiceAt {
                if Date.now.timeIntervalSince(voice) > 2 { break }
            } else if Date.now.timeIntervalSince(opened) > 8 { break }
        }
        guard transcriber.phase == .listening else { return } // stopped by hand: toggleRecording took the turn
        // Only a mic that never heard a voice closes without a word; anything said gets used.
        if transcriber.lastVoiceAt == nil, transcriber.text.isEmpty { await transcriber.cancel() } else { await finishRecording() }
    }

    /// Course codes, lists and open task titles, so the recognizer spells them the way the list does.
    var vocabulary: [String] {
        let open = tasks.filter { $0.status == .open }.sorted { $0.updatedAt > $1.updatedAt }
        let words = lists + references.map(\.course) + open.prefix(80).map(\.title)
        return Array(Set(words.filter { !$0.isEmpty && $0 != "Inbox" })).sorted()
    }

    /// Whether the last reply left something unsaved, so a trailing question deserves an answer.
    private var needsAnswer = false
    /// Words that failed to process; Retry sends them again without storing a second copy.
    private(set) var lastFailedText: String?

    func retryLast() async {
        guard let text = lastFailedText else { return }
        lastFailedText = nil
        errorMessage = nil
        await submit(text, retrying: true)
    }

    /// The update running now; the next one waits for it instead of being dropped.
    private var queue: Task<String?, Never>?

    /// Runs one update and returns the reply, or nil if nothing ran. Updates sent while
    /// another runs (typing ahead, a second recording, Siri) wait their turn.
    @discardableResult
    func submit(_ raw: String, retrying: Bool = false) async -> String? {
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return nil }
        guard let store else {
            // Used to return silently, which looked like the AI ignoring you.
            errorMessage = errorMessage ?? "Your data isn't open, so nothing can be saved. Quit and reopen Canvas App."
            return nil
        }
        pendingTranscript = nil
        do {
            // Shown right away, so nothing said looks lost while it waits.
            if !retrying { _ = try store.addMessage(role: .user, text: text, sentPayload: nil, model: nil, changeSetId: nil) }
            reload()
        } catch {
            errorMessage = error.localizedDescription
            return nil
        }
        let previous = queue
        let job = Task { _ = await previous?.value; return await process(text, store: store) }
        queue = job
        return await job.value
    }

    private func process(_ text: String, store: Store) async -> String? {
        isProcessing = true
        defer { isProcessing = false; status = nil }
        do {
            status = settings.privacyMode == .onDevice ? "Thinking on this \(Device.name)…" : "Hiding names, then asking \(shortModel)…"
            let out = try await Brain.run(transcript: text, store: store, settings: settings)
            status = "Updating your list…"
            let result = try store.applyOps(opsJson: out.opsJSON)
            var reply = result.reply.isEmpty ? Self.summary(result.changeSet) : result.reply
            needsAnswer = result.changeSet.changes.isEmpty || result.skipped > 0
            lastFailedText = nil
            let counts = reply.contains(where: \.isNumber) ? "" : Self.counts(result.changeSet)
            if result.skipped > 0 {
                let n = Int(result.skipped)
                reply += " I couldn't make sense of \(n == 1 ? "one item" : "\(n) items"). Could you say \(n == 1 ? "it" : "them") again?"
            }
            let shown = counts.isEmpty ? reply : reply + "\n" + counts
            _ = try store.addMessage(role: .assistant, text: shown, sentPayload: out.sentPayload, model: out.modelLabel, changeSetId: result.changeSet.id)
            reload()
            appliedCount += 1
            await pushToApps(result.changeSet)
            return reply
        } catch {
            // CoreError prints as a Swift enum dump; never show that.
            let message = error is CoreError ? "Something went wrong saving that. Your words are kept above, try again." : error.localizedDescription
            errorMessage = message
            lastFailedText = text
            _ = try? store.addMessage(role: .system, text: message, sentPayload: nil, model: nil, changeSetId: nil)
            reload()
            return nil
        }
    }

    var shortModel: String {
        settings.activeModel.split(separator: "/").last.map(String.init) ?? settings.activeModel
    }

    static func summary(_ set: ChangeSet) -> String {
        set.changes.isEmpty ? "Nothing new to add." : "\(set.changes.count) change\(set.changes.count == 1 ? "" : "s") to your list."
    }

    /// "Added 2 · Done 1: Go to dentist, Email Sam": what actually changed, whatever the model said.
    static func counts(_ set: ChangeSet) -> String {
        let labels: [(ChangeKind, String)] = [(.added, "Added"), (.completed, "Done"), (.updated, "Updated"), (.reopened, "Reopened"), (.cancelled, "Removed")]
        let parts = labels.compactMap { kind, label in
            let n = set.changes.filter { $0.kind == kind }.count
            return n == 0 ? nil : "\(label) \(n)"
        }
        guard !parts.isEmpty else { return "" }
        let names = set.changes.count <= 3 ? ": " + set.changes.prefix(2).map(\.title).joined(separator: ", ") : ""
        return parts.joined(separator: " · ") + names
    }

    // MARK: Tasks

    /// The newest AI update that can still be undone (⌥⌘Z).
    var lastUndoable: ChangeSet? {
        changeSets.values.filter { !$0.undone }.max { $0.createdAt < $1.createdAt }
    }

    func undoLast() {
        if let last = lastUndoable { undo(last.id) }
    }

    func undo(_ changeSetID: String) {
        do { try store?.undo(changeSetId: changeSetID) } catch { errorMessage = error.localizedDescription }
        reload()
    }

    func toggleDone(_ task: TaskItem) {
        var t = task
        t.status = t.status == .done ? .open : .done
        save(t)
    }

    func save(_ task: TaskItem) {
        guard let store else { return }
        do { try store.updateTask(task: task) } catch { errorMessage = error.localizedDescription }
        reload()
        if let saved = tasks.first(where: { $0.id == task.id }) { Task { await updateInApps(saved) } }
    }

    @discardableResult
    func addTask(title: String, list: String = "Inbox", due: String? = nil, ref: String? = nil) -> TaskItem? {
        guard let store, !title.trimmingCharacters(in: .whitespaces).isEmpty else { return nil }
        do {
            var task = try store.createTask(title: title, list: list)
            if due != nil || ref != nil {
                task.due = due
                task.refId = ref
                try store.updateTask(task: task)
            }
            reload()
            let created = tasks.first { $0.id == task.id } ?? task
            Task { await pushNew(created) }
            return created
        } catch {
            errorMessage = error.localizedDescription
            return nil
        }
    }

    func renameList(_ from: String, to: String) {
        do { _ = try store?.renameList(from: from, to: to) } catch { errorMessage = error.localizedDescription }
        reload()
    }

    /// Push a task to tomorrow or a week from today, keeping its time of day.
    func snooze(_ task: TaskItem, days: Int) {
        var t = task
        let cal = Calendar.current
        var next = cal.date(byAdding: .day, value: days, to: cal.startOfDay(for: .now))!
        let timed = Due.hasTime(task.due)
        if timed, let old = Due.date(task.due) {
            let hm = cal.dateComponents([.hour, .minute], from: old)
            next = cal.date(bySettingHour: hm.hour ?? 9, minute: hm.minute ?? 0, second: 0, of: next) ?? next
        }
        t.due = Due.string(next, hasTime: timed)
        save(t)
    }

    /// Bring a deleted task back with its old fields and externalIds. Skips pushNew so apps get no duplicate;
    /// the id is new (the core has no insert), so logged study time stays with the old id.
    func restore(_ old: TaskItem) {
        guard let store else { return }
        var created: String?
        do {
            var restored = old
            created = try store.createTask(title: old.title, list: old.list).id
            restored.id = created!
            // Re-finishing a repeating task would spawn its next copy a second time; that copy already exists.
            if restored.status != .open { restored.recurrence = nil }
            try store.updateTask(task: restored)
        } catch {
            if let created { try? store.deleteTask(id: created) } // no half-restored blank task
            errorMessage = error.localizedDescription
        }
        reload()
    }

    func delete(_ task: TaskItem) {
        do { try store?.deleteTask(id: task.id) } catch { errorMessage = error.localizedDescription }
        reload()
    }

    func exportMarkdown() -> String { store?.exportMarkdown() ?? "" }

    func clearConversation() {
        do { try store?.clearConversation() } catch { errorMessage = error.localizedDescription }
        reload()
    }

    /// Crypto-shred: delete the vault file and its key, then start a fresh,
    /// empty vault with a new key.
    func eraseEverything() {
        do { try store?.wipe() } catch { errorMessage = error.localizedDescription; return }
        store = nil
        Keychain.wipeAll()
        Google.disconnect()
        if let dir = try? Self.vaultDirectory() { try? FileManager.default.removeItem(at: dir) }
        if let id = Bundle.main.bundleIdentifier { UserDefaults.standard.removePersistentDomain(forName: id) }
        settings.reset()
        timerTaskID = nil
        timerStart = nil
        timerGoal = nil
        showFocus = false
        tasks = []
        messages = []
        changeSets = [:]
        references = []
        open()
    }

    // MARK: Study time

    private(set) var timerTaskID: String? = UserDefaults.standard.string(forKey: "timer.task")
    private(set) var timerStart: Date? = UserDefaults.standard.object(forKey: "timer.start") as? Date

    /// Planned length of the running focus session in minutes; nil for an open-ended timer.
    private(set) var timerGoal: Int? = UserDefaults.standard.integer(forKey: "timer.goal").nonZero
    /// The full-screen Focus view, shown over every tab while a session runs.
    var showFocus = false
    /// The length picked last time, offered first next time.
    var lastFocusLength: Int { UserDefaults.standard.integer(forKey: "focus.length").nonZero ?? 25 }

    var timerTask: TaskItem? { tasks.first { $0.id == timerTaskID } }

    func startTimer(_ task: TaskItem) {
        if timerTaskID != nil { stopTimer() }
        timerTaskID = task.id
        timerStart = .now
        UserDefaults.standard.set(task.id, forKey: "timer.task")
        UserDefaults.standard.set(Date.now, forKey: "timer.start")
    }

    /// A timer with a planned length, a notification when it's up, and the Focus view on screen.
    func startFocus(_ task: TaskItem, minutes: Int?) {
        startTimer(task)
        timerGoal = minutes
        UserDefaults.standard.set(minutes ?? 0, forKey: "timer.goal")
        if let minutes {
            UserDefaults.standard.set(minutes, forKey: "focus.length")
            Notifier.focusEnds(at: .now.addingTimeInterval(TimeInterval(minutes * 60)), minutes: minutes)
        }
        showFocus = true
    }

    /// Stops the running timer and logs the elapsed minutes, or `minutes` when given.
    func stopTimer(logging minutes: Int? = nil) {
        if let id = timerTaskID, let start = timerStart {
            let logged = minutes ?? Int((Date.now.timeIntervalSince(start) / 60).rounded())
            if logged >= 1 { logStudy(id, minutes: logged) }
        }
        timerTaskID = nil
        timerStart = nil
        timerGoal = nil
        showFocus = false
        Notifier.cancelFocus()
        for key in ["timer.task", "timer.start", "timer.goal"] { UserDefaults.standard.removeObject(forKey: key) }
    }

    func logStudy(_ taskID: String, minutes: Int) {
        guard let store, minutes > 0 else { return }
        do { _ = try store.logStudy(taskId: taskID, minutes: UInt32(minutes)) } catch { errorMessage = error.localizedDescription }
        reload()
    }

    /// Learned estimate (total, logged, remaining) for a task.
    func estimate(_ task: TaskItem) -> Estimate? { store?.estimate(taskId: task.id) }

    var studiedThisWeek: Int {
        let start = Calendar.current.dateInterval(of: .weekOfYear, for: .now)?.start ?? .now
        return Int(store?.studyMinutesSince(since: Int64(start.timeIntervalSince1970)) ?? 0)
    }

    // MARK: Lock

    func lockIfNeeded() {
        if settings.lockEnabled { isLocked = true; speaker.stop() }
    }

    func unlock() async {
        let context = LAContext()
        var error: NSError?
        guard context.canEvaluatePolicy(.deviceOwnerAuthentication, error: &error) else {
            isLocked = false // no passcode set on this device: nothing to check against
            return
        }
        isLocked = !((try? await context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: "Unlock your tasks")) ?? false)
    }

    // MARK: Hub

    /// Sync on open and when the app becomes active, if school sources are connected and the last sync is stale.
    func syncIfStale() async {
        guard !isLocked, store != nil, settings.canvas != nil || settings.classroom != nil || settings.moodle != nil,
              Date.now.timeIntervalSince(lastSync ?? .distantPast) > 30 * 60 else { return }
        // Nobody asked for this one, so being offline is not worth an alert. School shows what it could not load.
        await syncSources(quiet: true)
    }

    func syncSources(quiet: Bool = false) async {
        guard let store, !isSyncing else { return }
        isSyncing = true
        defer { isSyncing = false }
        var problems: [String] = []

        func replace(_ source: String, _ fetch: () async throws -> [Reference]) async {
            do { try store.replaceReferences(source: source, refs: try await fetch()) } catch { problems.append("\(source.capitalized): \(error.localizedDescription)") }
        }

        if let canvas = settings.canvas { await replace("canvas") { try await canvas.references() } }
        if let classroom = settings.classroom { await replace("classroom") { try await classroom.references() } }
        else { try? store.replaceReferences(source: "classroom", refs: []) }
        if let moodle = settings.moodle { await replace("moodle") { try await moodle.references() } }
        if settings.useReminders { await replace("reminders") { await EventKitBridge.shared.openReminders() } }
        if settings.useCalendar { await replace("calendar") { EventKitBridge.shared.upcomingEvents() } }
        if let notion = settings.notion { await replace("notion") { try await notion.openItems() } }
        if Google.isConnected, let google = settings.google { await replace("google tasks") { try await google.openTasks() } }

        // A failed sync is not a sync: the next time the app opens it tries again.
        if problems.isEmpty { lastSync = .now }
        reload()
        if !problems.isEmpty, !quiet { errorMessage = problems.joined(separator: "\n") }
    }

    private func pushToApps(_ set: ChangeSet) async {
        for change in set.changes {
            guard let task = tasks.first(where: { $0.id == change.taskId }) else { continue }
            if change.kind == .added { await pushNew(task) } else { await updateInApps(task) }
        }
    }

    private func pushNew(_ task: TaskItem) async {
        guard !settings.pushTargets.isEmpty, task.externalIds.isEmpty else { return }
        var ids: [String] = []
        for target in PushTarget.allCases where settings.pushTargets.contains(target) {
            do {
                switch target {
                case .reminders: if EventKitBridge.shared.remindersAuthorized { ids.append(try EventKitBridge.shared.push(task)) }
                case .googleTasks: if Google.isConnected, let g = settings.google { ids.append(try await g.push(task)) }
                case .notion: if let n = settings.notion { ids.append(try await n.push(task)) }
                }
            } catch {
                errorMessage = "\(target.title): \(error.localizedDescription)"
            }
        }
        if !ids.isEmpty {
            try? store?.setExternalIds(taskId: task.id, ids: ids)
            reload()
        }
    }

    private func updateInApps(_ task: TaskItem) async {
        for id in task.externalIds {
            do {
                if id.hasPrefix("reminders:") { try EventKitBridge.shared.update(id, from: task) }
                else if id.hasPrefix("gtasks:"), let g = settings.google { try await g.update(id, from: task) }
                else if id.hasPrefix("notion:"), let n = settings.notion { try await n.update(id, from: task) }
            } catch {
                errorMessage = error.localizedDescription
            }
        }
    }
}

enum Celebration: Equatable {
    /// The first task or study session of the day kept the streak going.
    case streak(Int)
    /// Both daily rings closed.
    case goal(DailyProgress)
    case award(Award)

    var isFullScreen: Bool {
        if case .streak = self { false } else { true }
    }
}

private final class DeviceProgressTimeZone: ProgressTimeZone {
    let zone: TimeZone

    init(zone: TimeZone) { self.zone = zone }

    func offsetSeconds(timestamp: Int64) -> Int32 {
        Int32(zone.secondsFromGMT(for: Date(timeIntervalSince1970: TimeInterval(timestamp))))
    }
}

extension Int {
    /// UserDefaults returns 0 for a missing number.
    var nonZero: Int? { self == 0 ? nil : self }
}
