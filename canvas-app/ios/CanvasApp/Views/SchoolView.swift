import SwiftUI

/// Grades, missing work and announcements from every connected platform
/// (Canvas, Google Classroom, Moodle), fetched live and kept in memory only.
/// None of it is stored on disk or sent to an AI.
@MainActor
@Observable
final class SchoolData {
    var courses: [SchoolCourse] = []
    var missing: [SchoolAssignment] = []
    var announcements: [SchoolAnnouncement] = []
    var loading = false
    var problems: [String] = []
    var loadedAt: Date?
    /// Which accounts the data came from; a different set means it must be refetched.
    var loadedKey = ""

    func load(_ sources: [any SchoolSource]) async {
        guard !loading else { return }
        loading = true
        defer { loading = false }
        // All platforms at once, and each platform's missing work and announcements at once.
        let results = await withTaskGroup(of: SchoolLoad.self) { group in
            for source in sources { group.addTask { await SchoolLoad(source) } }
            return await group.reduce(into: []) { $0.append($1) }
        }
        // A part that failed keeps what was on screen: old data with a warning beats an empty "all clear".
        courses = SchoolLoad.merge(results, \.courses, old: courses) { $0.id }.sorted { $0.code < $1.code }
        missing = SchoolLoad.merge(results, \.missing, old: missing) { $0.id }
            .sorted { (Due.date($0.due) ?? .distantPast) < (Due.date($1.due) ?? .distantPast) }
        announcements = SchoolLoad.merge(results, \.news, old: announcements) { $0.id }
            .sorted { ($0.posted ?? .distantPast) > ($1.posted ?? .distantPast) }
        let problems = results.flatMap(\.problems)
        self.problems = problems
        loadedAt = .now
    }

    /// Another account: nothing from the last one may stay.
    func clear() {
        (courses, missing, announcements, problems, loadedAt) = ([], [], [], [], nil)
    }

    func course(_ id: String) -> SchoolCourse? { courses.first { $0.id == id } }

    #if DEBUG
    /// Synthetic data for screenshot runs (`-demo`) only.
    func loadDemo() {
        courses = [
            .init(id: "canvas:1", source: "canvas", name: "Cell Biology", code: "BIO 201", score: 91.4, grade: "A-"),
            .init(id: "canvas:2", source: "canvas", name: "Programming Abstractions", code: "CS 161", score: 87.2, grade: "B+"),
            .init(id: "classroom:3", source: "classroom", name: "Principles of Economics", code: "ECON 102", score: 78.9, grade: nil),
            .init(id: "moodle:4", source: "moodle", name: "Writing & Rhetoric", code: "PWR 1", score: nil, grade: nil),
        ]
        missing = [.init(id: "classroom:3/9", courseID: "classroom:3", name: "Problem Set 4: Elasticity",
                         due: Due.string(.now.addingTimeInterval(-86_400 * 2), hasTime: true),
                         points: 10, score: nil, submitted: false, graded: false, missing: true, late: false, url: nil)]
        announcements = [
            .init(id: "a1", title: "Midterm review session moved to Thursday", courseID: "classroom:3", posted: .now.addingTimeInterval(-7_200),
                  text: "The review session is now Thursday at 6 PM in room 200.", url: nil),
            .init(id: "a2", title: "Lab 6 rubric posted", courseID: "canvas:1", posted: .now.addingTimeInterval(-86_400),
                  text: "Graphs must include error bars.", url: nil),
        ]
        loadedAt = .now
    }
    #endif
}

struct SchoolView: View {
    @Environment(AppModel.self) private var model
    @State private var school = SchoolData()
    @State private var reading: SchoolAnnouncement?
    @State private var addedCount: Int?
    /// Work the student said isn't theirs ("Not mine"), one id per line.
    @AppStorage("school.notMine") private var notMine = ""

    var body: some View {
        let sources = model.settings.schoolSources
        let key = ([model.settings.canvasBaseURL, model.settings.moodleSite, "\(model.settings.useClassroom)"] + sources.map(\.sourceName)).joined(separator: "|")
        NavigationStack {
            Form {
                Section {
                    NavigationLink { StudyPlanView() } label: {
                        Label("Study Plan", systemImage: "book.pages.fill").labelStyle(TintedIcon(color: .indigo))
                    }
                } footer: {
                    Text("Fits your due work into free time around your calendar, on this \(Device.name).")
                }

                if sources.isEmpty && !isDemo {
                    Section {
                        NavigationLink { CanvasSetup() } label: { platform("Canvas", "graduationcap.fill", .red) }
                        NavigationLink { GoogleSetup() } label: { platform("Google Classroom", "studentdesk", .green) }
                        NavigationLink { MoodleSetup() } label: { platform("Moodle", "building.columns.fill", .orange) }
                    } header: {
                        Text("Connect your school")
                    } footer: {
                        Text("Optional. Canvas App works without any of these; connecting one adds grades, missing work and announcements.")
                    }
                } else {
                    gradesAndWork
                }
            }
            .navigationTitle("School")
            .refreshable { await CourseFiles.shared.refresh(); await refresh(sources, key) }
            .task { if CourseFiles.shared.entries.isEmpty { await CourseFiles.shared.refresh() } }
            .toolbar {
                if !sources.isEmpty {
                    ToolbarItem(placement: .primaryAction) {
                        Button { Task { await refresh(sources, key) } } label: {
                            if school.loading || model.isSyncing { ProgressView().controlSize(.small) }
                            else { Label("Sync", systemImage: "arrow.triangle.2.circlepath") }
                        }
                        .disabled(school.loading || model.isSyncing)
                        .help("Reload grades and sync your school items")
                    }
                }
            }
            .task(id: key) {
                if isDemo && sources.isEmpty { if school.loadedAt == nil { loadDemo() } }
                else if !sources.isEmpty {
                    // A different account or platform set must not show the old data.
                    if school.loadedKey != key { school.clear() }
                    // load() is a no-op while another load runs; wait it out so loadedKey is never stamped for data that wasn't fetched.
                    while school.loading, !Task.isCancelled { try? await Task.sleep(for: .milliseconds(200)) }
                    if school.loadedKey != key { school.clear() }
                    // Switching tabs re-runs this; only refetch when the data is a few minutes old.
                    if Date.now.timeIntervalSince(school.loadedAt ?? .distantPast) > 300 {
                        await school.load(sources)
                        school.loadedKey = key
                    }
                }
            }
            .sheet(item: $reading) { AnnouncementSheet(item: $0, course: school.course($0.courseID)?.code ?? "").sheetSize(height: 480) }
        }
    }

    private func refresh(_ sources: [any SchoolSource], _ key: String) async {
        GoogleClassroom.clearCache()
        async let sync: Void = model.syncSources()
        await school.load(sources)
        school.loadedKey = key
        await sync
    }

    /// Open school work due in the next two weeks, from the last sync (no extra network calls).
    private var upcoming: [(a: SchoolAssignment, course: String)] {
        let limit = Date.now.addingTimeInterval(14 * 86_400)
        var rows: [(due: Date, a: SchoolAssignment, course: String)] = []
        for r in model.references where ["canvas", "classroom", "moodle"].contains(r.source) && !r.submitted && !Due.isOverdue(r.due) {
            guard let d = Due.date(r.due), d <= limit else { continue }
            let a = SchoolAssignment(id: r.id, courseID: "", name: r.title, due: r.due, points: r.points, score: nil,
                                     submitted: false, graded: false, missing: false, late: false, url: r.url)
            rows.append((d, a, r.course))
        }
        return rows.sorted { $0.due < $1.due }.map { ($0.a, $0.course) }
    }

    /// What's owed, late first, then today, tomorrow and this week (canvas-brief's Reminders view).
    /// Within a day, exams outrank projects, essays and quizzes: they need runway.
    private func owed(_ soon: [(a: SchoolAssignment, course: String)]) -> [Owed] {
        let hidden = Set(notMine.split(separator: "\n").map(String.init))
        let finished = Set(model.tasks.filter { $0.status != .open }.compactMap(\.refId))
        var seen = Set<String>()
        let all = school.missing.map { ($0, school.course($0.courseID)?.code ?? "") } + soon.map { ($0.a, $0.course) }
        let cal = Calendar.current
        return all.compactMap { a, course -> Owed? in
            guard !a.submitted, !hidden.contains(a.id), !finished.contains(a.id), let due = Due.date(a.due),
                  seen.insert(a.id).inserted else { return nil }
            let bucket: Owed.Bucket
            if Due.isOverdue(a.due) { bucket = .late }
            else if cal.isDateInToday(due) { bucket = .today }
            else if cal.isDateInTomorrow(due) { bucket = .tomorrow }
            else if due.timeIntervalSinceNow <= 7 * 86_400 { bucket = .soon }
            else { return nil }
            return Owed(a: a, course: course, bucket: bucket, due: due)
        }
        .sorted { ($0.bucket, -$0.weight, $0.due) < ($1.bucket, -$1.weight, $1.due) }
    }

    private var isDemo: Bool {
        #if DEBUG
        ProcessInfo.processInfo.arguments.contains("-demo")
        #else
        false
        #endif
    }

    private func loadDemo() {
        #if DEBUG
        school.loadDemo()
        #endif
    }

    /// One tap puts every missing and upcoming item on the list, skipping ones already there.
    @ViewBuilder private func addAll(missing: [(SchoolAssignment, String)], upcoming: [(a: SchoolAssignment, course: String)]) -> some View {
        let linked = Set(model.tasks.compactMap(\.refId))
        var seen = Set<String>()
        let todo = (missing + upcoming.map { ($0.a, $0.course) }).filter { !linked.contains($0.0.id) && !$0.0.submitted && seen.insert($0.0.id).inserted }
        if !todo.isEmpty {
            Section {
                Button {
                    for (a, course) in todo { _ = model.addTask(title: a.name, list: course, due: a.due, ref: a.id) }
                    addedCount = todo.count
                } label: {
                    Label("Add all \(todo.count) to Tasks", systemImage: "text.badge.plus")
                }
                .rowButton()
            }
        } else if let n = addedCount {
            Section {
                Label("\(n) added to your list", systemImage: "checkmark.circle.fill").foregroundStyle(.green)
            }
        }
    }

    private func platform(_ name: String, _ symbol: String, _ color: Color) -> some View {
        Label(name, systemImage: symbol).labelStyle(TintedIcon(color: color))
    }

    @ViewBuilder private var gradesAndWork: some View {
        ForEach(school.problems, id: \.self) { problem in
            Label(problem, systemImage: "exclamationmark.triangle.fill").foregroundStyle(.orange)
        }
        let soon = upcoming
        OwedCard(items: owed(soon), notMine: $notMine, checking: school.loadedAt == nil, failed: !school.problems.isEmpty)
        Section {
            ForEach(school.courses) { course in
                NavigationLink { CourseView(course: course) } label: { GradeRow(course: course) }
            }
            if school.courses.isEmpty {
                if school.loading { ProgressView() } else { Text("No active courses.").foregroundStyle(.secondary) }
            }
        } header: {
            Text("Grades")
        } footer: {
            Text("Grades stay on this \(Device.name). They are never stored or sent to an AI.")
        }
        if !soon.isEmpty {
            Section("Upcoming") {
                ForEach(soon, id: \.a.id) { AssignmentRow(assignment: $0.a, course: $0.course, countdown: true) }
            }
        }
        if !school.missing.isEmpty {
            Section {
                ForEach(school.missing) { a in
                    AssignmentRow(assignment: a, course: school.course(a.courseID)?.code)
                }
            } header: {
                Text("Missing")
            } footer: {
                Text("\(Device.tap) + to put it on your list.")
            }
        }
        addAll(missing: school.missing.map { ($0, school.course($0.courseID)?.code ?? "Inbox") }, upcoming: soon)
        if !school.announcements.isEmpty {
            Section("Announcements") {
                ForEach(school.announcements.prefix(10)) { a in
                    Button { reading = a } label: {
                        VStack(alignment: .leading, spacing: 3) {
                            Text(a.title).foregroundStyle(.primary).lineLimit(2)
                            HStack(spacing: 6) {
                                Text(school.course(a.courseID)?.code ?? "")
                                if let posted = a.posted { Text("·"); Text(posted.formatted(.relative(presentation: .named))) }
                            }
                            .font(.caption).foregroundStyle(.secondary)
                        }
                    }
                    .rowButton()
                }
            }
        }
    }
}

struct Owed {
    enum Bucket: Int, Comparable {
        case late, today, tomorrow, soon
        static func < (l: Bucket, r: Bucket) -> Bool { l.rawValue < r.rawValue }
    }
    let a: SchoolAssignment
    let course: String
    let bucket: Bucket
    let due: Date

    /// Kind of work from its title, as canvas-brief weighs it.
    var weight: Double {
        let t = a.name.lowercased()
        func has(_ words: [String]) -> Bool { words.contains { t.contains($0) } }
        if has(["exam", "midterm", "final"]) { return 1.7 }
        if has(["project", "presentation", "portfolio"]) { return 1.45 }
        if has(["essay", "paper", "report", "draft"]) { return 1.35 }
        if has(["quiz"]) { return 1.25 }
        return 1
    }

    /// Why this is first: how close the deadline is, plus what makes it heavy.
    var why: String {
        let s = due.timeIntervalSinceNow
        let n = Int(abs(s) / 3600)
        let span = n < 1 ? "under an hour" : n < 48 ? "\(n) hour\(n == 1 ? "" : "s")" : "\(n / 24) days"
        var parts = [s < 0 ? "Overdue by \(span)" : "Due in \(span)"]
        if !a.missing, s < 0 { parts.append("nothing submitted") } // the meta line already says it for missing work
        let t = a.name.lowercased()
        if ["exam", "midterm", "final"].contains(where: t.contains) { parts.append("exams need runway") }
        else if weight > 1 { parts.append("bigger than a usual assignment") }
        return parts.joined(separator: " · ")
    }

    var label: String {
        switch bucket {
        case .late:
            let days = Int(-due.timeIntervalSinceNow / 86_400)
            return days < 1 ? "LATE" : "LATE · \(days) day\(days == 1 ? "" : "s") late"
        case .today: return Due.hasTime(a.due) ? "DUE TODAY · \(due.formatted(date: .omitted, time: .shortened))" : "DUE TODAY"
        case .tomorrow: return "DUE TOMORROW"
        case .soon: return "DUE \(due.formatted(.dateTime.weekday(.wide)).uppercased())"
        }
    }
}

/// One question, answered bluntly: what do I have to do? The nearest thing is the focus.
private struct OwedCard: View {
    @Environment(AppModel.self) private var model
    let items: [Owed]
    @Binding var notMine: String
    let checking: Bool
    let failed: Bool

    /// Never "all clear" on data that did not arrive.
    private var nothingOwed: String {
        checking ? "Checking your school work…" : failed ? "Some school work couldn't be checked" : "Nothing due in the next 7 days"
    }

    var body: some View {
        let now = items.filter { $0.bucket <= .today }.count
        let tomorrow = items.filter { $0.bucket == .tomorrow }.count
        Section {
            VStack(alignment: .leading, spacing: 10) {
                Text(now > 0 ? "You have \(now) thing\(now == 1 ? "" : "s") to do right now"
                     : tomorrow > 0 ? "Nothing due today. \(tomorrow) for tomorrow"
                     : items.isEmpty ? nothingOwed : "Nothing due today or tomorrow")
                    .font(.headline)
                if let f = items.first {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(f.label).font(.caption.weight(.bold)).foregroundStyle(f.bucket <= .today ? .red : .orange)
                        Text(f.a.name).font(.title3.weight(.semibold)).lineLimit(3)
                        Text(([f.course] + [f.a.points.map { "\($0.formatted()) points" }, f.a.missing ? "nothing submitted" : nil].compactMap { $0 })
                                .filter { !$0.isEmpty }.joined(separator: " · "))
                            .font(.subheadline).foregroundStyle(.secondary)
                        Text(f.why).font(.footnote).foregroundStyle(.secondary)
                        DocChips(title: f.a.name, course: f.course)
                    }
                    HStack {
                        if let url = f.a.url.flatMap(URL.init(string:)) { Link("Open", destination: url) }
                        Button("I did it", systemImage: "checkmark") { finish(f) }.buttonStyle(.borderedProminent)
                        Button("Not mine") { notMine += (notMine.isEmpty ? "" : "\n") + f.a.id }
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                }
            }
            .padding(.vertical, 4)
        } footer: {
            if items.count > 1 {
                Text("Then: " + items.dropFirst().prefix(3).map(\.a.name).joined(separator: ", "))
            }
        }
    }

    /// Ticks off the linked task, or records it as done so it counts toward today's goal.
    private func finish(_ f: Owed) {
        if let task = model.tasks.first(where: { $0.refId == f.a.id && $0.status == .open }) { return model.toggleDone(task) }
        if let task = model.addTask(title: f.a.name, list: f.course.isEmpty ? "Inbox" : f.course, due: f.a.due, ref: f.a.id) { model.toggleDone(task) }
    }
}

private struct GradeRow: View {
    let course: SchoolCourse

    /// Green from 90, plain from 70, orange from 60, red below.
    static func tint(_ score: Double) -> Color {
        score >= 90 ? .green : score >= 70 ? .primary : score >= 60 ? .orange : .red
    }

    var body: some View {
        HStack(spacing: 12) {
            ListIcon(list: course.code)
            VStack(alignment: .leading, spacing: 2) {
                Text(course.code).font(.body.weight(.semibold))
                Text("\(course.name) · \(SourceStyle.name(course.source))").font(.caption).foregroundStyle(.secondary).lineLimit(1)
                if let score = course.score {
                    ProgressView(value: min(max(score, 0), 100), total: 100)
                        .tint(Self.tint(score)).padding(.top, 2)
                }
            }
            Spacer()
            let percent = course.score.map { String(format: "%.1f%%", $0) }
            VStack(alignment: .trailing, spacing: 0) {
                if let main = course.grade ?? percent {
                    Text(main)
                        .font(.system(.title3, design: .rounded, weight: .bold)).monospacedDigit()
                        .foregroundStyle(course.score.map(Self.tint) ?? .primary)
                } else {
                    // Canvas reports no total when the teacher hides it; other platforms just have nothing yet.
                    Text(course.source == "canvas" ? "Hidden" : "No grade yet").font(.subheadline).foregroundStyle(.secondary)
                }
                if course.grade != nil, let percent {
                    Text(percent).font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                }
            }
        }
        .accessibilityElement(children: .combine)
    }
}

struct AssignmentRow: View {
    @Environment(AppModel.self) private var model
    let assignment: SchoolAssignment
    var course: String?
    var countdown = false

    var body: some View {
        let a = assignment
        let onList = model.tasks.contains(where: { $0.refId == a.id })
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 3) {
                Text(a.name).lineLimit(2)
                HStack(spacing: 6) {
                    if let course { Text(course) }
                    if let due = Due.label(a.due) { Text(due) }
                    status
                }
                .font(.caption).foregroundStyle(.secondary).lineLimit(1)
                DocChips(title: a.name, course: course ?? "")
            }
            Spacer()
            if countdown, let chip = Self.chip(a.due) {
                Text(chip.text).font(.caption.weight(.semibold))
                    .foregroundStyle(chip.soon ? Color.red : Color.secondary)
                    .padding(.horizontal, 8).padding(.vertical, 3)
                    .background((chip.soon ? Color.red : Color.secondary).opacity(0.12), in: Capsule())
            }
            if a.graded, let score = a.score {
                Text(a.points.map { "\(score.formatted())/\($0.formatted())" } ?? score.formatted())
                    .font(.subheadline.monospacedDigit().weight(.semibold))
            } else if !a.submitted && !onList {
                Button("Add to tasks", systemImage: "plus.circle.fill") {
                    model.addTask(title: a.name, list: course ?? "Inbox", due: a.due, ref: a.id)
                }
                .labelStyle(.iconOnly).font(.title3).frame(width: 44, height: 44).buttonStyle(.borderless)
            } else if !a.submitted {
                Label("On your list", systemImage: "checkmark").font(.caption.weight(.medium)).foregroundStyle(.green)
            }
        }
    }

    /// "Today" or "in 2 days"; red when under 24 hours away.
    private static func chip(_ due: String?) -> (text: String, soon: Bool)? {
        guard let date = Due.date(due) else { return nil }
        let soon = date.timeIntervalSinceNow < 86_400
        if Due.isToday(due) { return ("Today", true) }
        let f = RelativeDateTimeFormatter()
        f.dateTimeStyle = .named
        f.unitsStyle = .short
        return (f.localizedString(for: date, relativeTo: .now), soon)
    }

    @ViewBuilder private var status: some View {
        if assignment.missing && !assignment.submitted { Text("Missing").foregroundStyle(.red) }
        else if assignment.late { Text("Late").foregroundStyle(.orange) }
        else if assignment.graded { Text("Graded").foregroundStyle(.green) }
        else if assignment.submitted { Text("Submitted").foregroundStyle(.green) }
    }
}

private struct CourseView: View {
    @Environment(AppModel.self) private var model
    let course: SchoolCourse
    @State private var assignments: [SchoolAssignment] = []
    @State private var problem: String?
    @State private var loading = true

    var body: some View {
        Form {
            Section {
                LabeledContent {
                    Text([course.grade, course.score.map { String(format: "%.1f%%", $0) }].compactMap { $0 }.joined(separator: " · ").nilIfEmpty ?? (course.source == "canvas" ? "Hidden" : "No grade yet"))
                        .font(.title2.weight(.bold)).monospacedDigit().foregroundStyle(.primary)
                } label: {
                    VStack(alignment: .leading) {
                        Text(course.name).font(.headline)
                        Text("Current grade · \(SourceStyle.name(course.source))").font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
            if let score = course.score { FinalPlanner(current: score) }
            if let problem { Label(problem, systemImage: "exclamationmark.triangle.fill").foregroundStyle(.orange) }
            let missing = assignments.filter { $0.missing && !$0.submitted }
            let upcoming = assignments.filter { !$0.submitted && !$0.missing }
            let done = assignments.filter { $0.submitted || $0.graded }
            if !missing.isEmpty { Section("Missing") { ForEach(missing) { AssignmentRow(assignment: $0, course: course.code) } } }
            if !upcoming.isEmpty { Section("Upcoming") { ForEach(upcoming) { AssignmentRow(assignment: $0, course: course.code) } } }
            if !done.isEmpty { Section("Submitted") { ForEach(done.reversed()) { AssignmentRow(assignment: $0, course: course.code) } } }
        }
        .overlay { if loading { ProgressView() } }
        .navigationTitle(course.code)
        .task {
            defer { loading = false }
            guard let source = model.settings.schoolSources.first(where: { $0.sourceName.lowercased().contains(course.source) }) else { return }
            do { assignments = try await source.assignments(in: course) } catch { problem = error.localizedDescription }
        }
    }
}

/// "What do I need on the final?" Worked out here from the current grade; nothing is saved or sent.
private struct FinalPlanner: View {
    let current: Double
    @State private var goal: Int
    @State private var weight = 20

    init(current: Double) {
        self.current = current
        // Aim for the next letter boundary up, or hold the one already reached.
        _goal = State(initialValue: [60, 70, 80, 90].first { Double($0) > current } ?? 90)
    }

    var body: some View {
        let needed = GradeMath.needed(current: current, goal: Double(goal), finalWeight: Double(weight) / 100)
        Section {
            Stepper(value: $goal, in: 50...100) {
                LabeledContent("Goal", value: "\(goal)%")
            }
            Stepper(value: $weight, in: 5...80, step: 5) {
                LabeledContent("Final weight", value: "\(weight)%")
            }
            HStack(alignment: .firstTextBaseline) {
                Text(verdict(needed)).foregroundStyle(.secondary)
                Spacer()
                Text(needed > 0 ? String(format: "%.1f%%", needed) : "Safe")
                    .font(.system(.title, design: .rounded, weight: .bold))
                    .monospacedDigit()
                    .foregroundStyle(needed > 100 ? .red : needed > 0 ? .primary : .green)
                    .contentTransition(.numericText())
            }
            .animation(.snappy, value: needed)
            .accessibilityElement(children: .combine)
        } header: {
            Text("What you need on the final")
        } footer: {
            Text("Assumes your current grade covers everything except the final. Worked out on this \(Device.name); nothing is saved.")
        }
    }

    private func verdict(_ needed: Double) -> String {
        if needed > 100 { return "Out of reach with the final alone" }
        if needed <= 0 { return "Even a zero keeps \(goal)%" }
        return "Score at least"
    }
}

enum GradeMath {
    /// The final-exam percentage that lands the course on `goal`, when the final is `finalWeight` (0…1) of the grade.
    static func needed(current: Double, goal: Double, finalWeight: Double) -> Double {
        guard finalWeight > 0 else { return current >= goal ? 0 : .infinity }
        return (goal - current * (1 - finalWeight)) / finalWeight
    }
}

private struct AnnouncementSheet: View {
    let item: SchoolAnnouncement
    let course: String
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    Text(item.title).font(.title2.weight(.bold))
                    HStack(spacing: 6) {
                        Text(course)
                        if let posted = item.posted { Text("·"); Text(posted.formatted(date: .abbreviated, time: .shortened)) }
                    }
                    .font(.subheadline).foregroundStyle(.secondary)
                    Text(item.text).textSelection(.enabled)
                    if let url = item.url.flatMap(URL.init(string:)) { Link("Open in your school's site", destination: url).padding(.top, 8) }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding()
            }
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        }
        .presentationDetents([.medium, .large])
    }
}
