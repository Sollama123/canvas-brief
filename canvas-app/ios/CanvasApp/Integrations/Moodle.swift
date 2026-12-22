import Foundation

/// Moodle through its web-service REST API, with the "Moodle mobile web
/// service" key from Preferences › Security keys (no password is stored).
struct Moodle: SchoolSource {
    let site: URL
    let token: String
    var sourceName: String { "Moodle" }
    var idPrefix: String { "moodle" }

    init?(site: String, token: String?) {
        var s = site.trimmingCharacters(in: .whitespacesAndNewlines)
        if !s.isEmpty, !s.hasPrefix("http://"), !s.hasPrefix("https://") { s = "https://" + s }
        guard let token, !token.isEmpty, var parts = URLComponents(string: s), parts.host?.isEmpty == false else { return nil }
        parts.query = nil
        parts.fragment = nil
        guard let url = parts.url else { return nil }
        self.site = url
        self.token = token
    }

    private func call(_ function: String, _ params: [String: String] = [:]) async throws -> Any {
        var url = site.appending(path: "webservice/rest/server.php")
        url.append(queryItems: [
            URLQueryItem(name: "wstoken", value: token),
            URLQueryItem(name: "wsfunction", value: function),
            URLQueryItem(name: "moodlewsrestformat", value: "json"),
        ] + params.map { URLQueryItem(name: $0, value: $1) })
        let json = try await HTTP.json(url)
        if let err = json as? [String: Any], err["exception"] != nil {
            throw AIError("Moodle: \(err["message"] as? String ?? "request failed")")
        }
        return json
    }

    /// Short caches: one load asks for the user and the timeline once per course.
    private static let infoCache = TTLCache<(user: Int, name: String)>(ttl: 30)
    private static let timelineCache = TTLCache<[SchoolAssignment]>(ttl: 30)

    func siteInfo() async throws -> (user: Int, name: String) {
        let key = site.absoluteString + token
        if let hit = await Self.infoCache.get(key) { return hit }
        let result = try await fetchSiteInfo()
        await Self.infoCache.put(key, result)
        return result
    }

    private func fetchSiteInfo() async throws -> (user: Int, name: String) {
        let info = try await call("core_webservice_get_site_info") as? [String: Any]
        guard let user = info?["userid"] as? Int else { throw AIError("Moodle did not return your account.") }
        return (user, info?["sitename"] as? String ?? "Moodle")
    }

    func courses() async throws -> [SchoolCourse] {
        let user = try await siteInfo().user
        let rows = try await call("core_enrol_get_users_courses", ["userid": "\(user)"]) as? [[String: Any]] ?? []
        let grades = (try? await call("gradereport_overview_get_course_grades") as? [String: Any])?["grades"] as? [[String: Any]] ?? []
        return rows.compactMap { c in
            guard let id = c["id"] as? Int else { return nil }
            let g = grades.first { ($0["courseid"] as? Int) == id }
            let text = (g?["grade"] as? String).map { $0.trimmingCharacters(in: .whitespaces) }
            // Only "85 %" is a percentage; "17.00" may be raw points and "A-" is a letter grade, shown as text.
            let percent = text.flatMap { !$0.contains("%") ? nil : Double($0.replacingOccurrences(of: "%", with: "").replacingOccurrences(of: ",", with: ".").trimmingCharacters(in: .whitespaces)) }
            return SchoolCourse(id: "moodle:\(id)", source: "moodle", name: c["fullname"] as? String ?? "Course",
                                code: c["shortname"] as? String ?? "Course",
                                score: percent,
                                grade: percent == nil ? text.flatMap { $0 == "-" || $0.isEmpty ? nil : $0 } : nil)
        }
    }

    /// Deadlines from the Moodle timeline (assignments, quizzes, forums…).
    private func timeline() async throws -> [SchoolAssignment] {
        let key = site.absoluteString + token
        if let hit = await Self.timelineCache.get(key) { return hit }
        let result = try await fetchTimeline()
        await Self.timelineCache.put(key, result)
        return result
    }

    private func fetchTimeline() async throws -> [SchoolAssignment] {
        let from = Int(Date.now.addingTimeInterval(-14 * 86_400).timeIntervalSince1970)
        let result = try await call("core_calendar_get_action_events_by_timesort",
                                    ["timesortfrom": "\(from)", "limitnum": "50"]) as? [String: Any]
        return (result?["events"] as? [[String: Any]] ?? []).compactMap { e in
            guard let id = e["id"] as? Int, let time = e["timesort"] as? Double else { return nil }
            let due = Date(timeIntervalSince1970: time)
            let course = (e["course"] as? [String: Any])?["id"] as? Int ?? 0
            return SchoolAssignment(id: "moodle:event:\(id)", courseID: "moodle:\(course)", name: e["activityname"] as? String ?? e["name"] as? String ?? "Activity",
                                    due: Due.string(due, hasTime: true), points: nil, score: nil, submitted: false, graded: false,
                                    missing: due < .now, late: false, url: e["url"] as? String)
        }
    }

    func missing(in courses: [SchoolCourse]) async throws -> [SchoolAssignment] {
        try await timeline().filter(\.missing)
    }

    func announcements(in courses: [SchoolCourse]) async throws -> [SchoolAnnouncement] { [] }

    func assignments(in course: SchoolCourse) async throws -> [SchoolAssignment] {
        let id = String(course.id.dropFirst("moodle:".count))
        let user = try await siteInfo().user
        let report = try await call("gradereport_user_get_grade_items", ["courseid": id, "userid": "\(user)"]) as? [String: Any]
        let items = ((report?["usergrades"] as? [[String: Any]])?.first?["gradeitems"] as? [[String: Any]]) ?? []
        let graded = items.filter { ($0["itemtype"] as? String) == "mod" }.map { g in
            SchoolAssignment(id: "moodle:item:\(g["id"] as? Int ?? 0)", courseID: course.id, name: g["itemname"] as? String ?? "Item",
                             due: nil, points: g["grademax"] as? Double, score: g["graderaw"] as? Double,
                             submitted: g["graderaw"] is Double, graded: g["graderaw"] is Double, missing: false, late: false, url: nil)
        }
        // One row per assignment: keep the graded item and borrow its due date and event id (the id tasks are created with) from the timeline.
        let events = try await timeline().filter { $0.courseID == course.id }
        var byName: [String: SchoolAssignment] = [:]
        for g in graded { byName[g.name.lowercased()] = g }
        var out: [SchoolAssignment] = []
        for e in events {
            if let g = byName[e.name.lowercased()] {
                byName[e.name.lowercased()] = SchoolAssignment(id: e.id, courseID: g.courseID, name: g.name, due: e.due, points: g.points,
                                                               score: g.score, submitted: g.submitted, graded: g.graded,
                                                               missing: e.missing && !g.submitted, late: g.late, url: e.url)
            } else if !out.contains(where: { $0.name.lowercased() == e.name.lowercased() }) {
                out.append(e)
            }
        }
        return out + graded.map { byName[$0.name.lowercased()] ?? $0 }
    }

    func references() async throws -> [Reference] {
        let list = try await courses()
        return try await timeline().map { a in
            var r = a.asReference
            r.course = list.first { $0.id == a.courseID }?.code ?? "Moodle"
            return r
        }
    }
}
