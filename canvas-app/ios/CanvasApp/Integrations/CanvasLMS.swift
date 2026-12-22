import Foundation

/// Canvas LMS (Instructure) REST client. The personal access token stays in
/// the Keychain and only ever talks to your school's Canvas server.
struct CanvasLMS: SchoolSource {
    var sourceName: String { "Canvas" }
    var idPrefix: String { "canvas" }
    let base: URL
    let token: String

    init?(baseURL: String, token: String?) {
        var s = baseURL.trimmingCharacters(in: .whitespacesAndNewlines)
        if !s.isEmpty, !s.contains("://") { s = "https://" + s }
        // Keep scheme, host and port only, so pasting https://school.edu/login works.
        guard let token, let url = URL(string: s), let host = url.host(), !host.isEmpty else { return nil }
        var parts = URLComponents()
        // The token must not cross a network unencrypted; plain http is for a server on this device.
        parts.scheme = ["localhost", "127.0.0.1"].contains(host) ? url.scheme : "https"
        parts.host = host
        parts.port = parts.scheme == url.scheme ? url.port : nil
        guard let root = parts.url else { return nil }
        base = root
        self.token = token
    }

    private var headers: [String: String] { ["Authorization": "Bearer \(token)"] }

    func userName() async throws -> String {
        let me = try await HTTP.json(base.appending(path: "api/v1/users/self"), headers: headers) as? [String: Any]
        guard me?["id"] != nil else { throw AIError("That address didn't answer like Canvas. Use your school's Canvas address, e.g. school.instructure.com.") }
        return me?["short_name"] as? String ?? me?["name"] as? String ?? "Canvas user"
    }

    /// The same planner feed Canvas's own student To Do list uses.
    func plannerItems(daysBack: Int = 3, daysAhead: Int = 35) async throws -> [Reference] {
        let cal = Calendar.current
        let start = cal.date(byAdding: .day, value: -daysBack, to: .now)!
        let end = cal.date(byAdding: .day, value: daysAhead, to: .now)!
        var url = base.appending(path: "api/v1/planner/items")
        url.append(queryItems: [
            URLQueryItem(name: "start_date", value: Due.string(start, hasTime: false)),
            URLQueryItem(name: "end_date", value: Due.string(end, hasTime: false)),
            URLQueryItem(name: "per_page", value: "100"),
        ])
        let rows = try await HTTP.jsonPages(url, headers: headers).compactMap { $0 as? [String: Any] }
        return rows.compactMap { row in
            guard let type = row["plannable_type"] as? String,
                  let plannable = row["plannable"] as? [String: Any] else { return nil }
            let id = row["plannable_id"].map { "\($0)" } ?? UUID().uuidString
            let submissions = row["submissions"] as? [String: Any]
            let done = (submissions?["submitted"] as? Bool ?? false)
                || (submissions?["graded"] as? Bool ?? false) // paper hand-ins are graded, never "submitted"
                || (submissions?["excused"] as? Bool ?? false)
                || ((row["planner_override"] as? [String: Any])?["marked_complete"] as? Bool ?? false)
            let link = (row["html_url"] as? String).flatMap { URL(string: $0, relativeTo: base)?.absoluteString }
            return Reference(
                id: "canvas:\(type):\(id)",
                source: "canvas",
                kind: type.replacingOccurrences(of: "_", with: " "),
                title: plannable["title"] as? String ?? plannable["name"] as? String ?? "Untitled",
                course: row["context_name"] as? String ?? "",
                due: Due.fromISO8601(row["plannable_date"] as? String ?? plannable["due_at"] as? String),
                url: link,
                points: plannable["points_possible"] as? Double,
                submitted: done
            )
        }
    }

    // MARK: - School: grades, assignments, missing work, announcements

    /// Every page of a Canvas list endpoint.
    private func get(_ path: String, _ query: [URLQueryItem]) async throws -> [[String: Any]] {
        var url = base.appending(path: path)
        url.append(queryItems: query)
        return try await HTTP.jsonPages(url, headers: headers).compactMap { $0 as? [String: Any] }
    }

    private static func number(_ id: String) -> String { String(id.split(separator: ":").last ?? "") }

    private static func assignment(_ a: [String: Any], course: Int, missing: Bool = false) -> SchoolAssignment? {
        guard let id = a["id"] as? Int else { return nil }
        let sub = a["submission"] as? [String: Any]
        let state = sub?["workflow_state"] as? String ?? ""
        return SchoolAssignment(
            id: "canvas:assignment:\(id)", courseID: "canvas:\(course)", name: a["name"] as? String ?? "Assignment",
            due: Due.fromISO8601(a["due_at"] as? String), points: a["points_possible"] as? Double,
            score: sub?["score"] as? Double, submitted: sub?["submitted_at"] is String || state == "submitted" || state == "graded" || sub?["excused"] as? Bool ?? false,
            graded: state == "graded", missing: missing || (sub?["missing"] as? Bool ?? false),
            late: sub?["late"] as? Bool ?? false, url: a["html_url"] as? String
        )
    }

    /// Canvas messages are HTML; show them as plain text without a web view.
    static func plainText(_ html: String) -> String {
        html.replacingOccurrences(of: "<br ?/?>|</p>|</li>", with: "\n", options: .regularExpression)
            .replacingOccurrences(of: "<[^>]+>", with: "", options: .regularExpression)
            .replacingOccurrences(of: "&nbsp;", with: " ").replacingOccurrences(of: "&amp;", with: "&")
            .replacingOccurrences(of: "&lt;", with: "<").replacingOccurrences(of: "&gt;", with: ">")
            .replacingOccurrences(of: "&#39;", with: "'").replacingOccurrences(of: "&quot;", with: "\"")
            .replacingOccurrences(of: "\n{3,}", with: "\n\n", options: .regularExpression)
            .trimmingCharacters(in: .whitespacesAndNewlines)
    }
}

extension CanvasLMS {
    func courses() async throws -> [SchoolCourse] {
        let rows = try await get("api/v1/courses", [
            URLQueryItem(name: "enrollment_state", value: "active"),
            URLQueryItem(name: "include[]", value: "total_scores"),
            URLQueryItem(name: "per_page", value: "50"),
        ])
        return rows.compactMap { c in
            guard let id = c["id"] as? Int, let name = c["name"] as? String else { return nil }
            let e = (c["enrollments"] as? [[String: Any]] ?? []).first { ($0["type"] as? String) == "student" }
            return SchoolCourse(id: "canvas:\(id)", source: "canvas", name: name, code: c["course_code"] as? String ?? name,
                                score: e?["computed_current_score"] as? Double, grade: e?["computed_current_grade"] as? String)
        }
    }

    func assignments(in course: SchoolCourse) async throws -> [SchoolAssignment] {
        let id = Int(Self.number(course.id)) ?? 0
        let rows = try await get("api/v1/courses/\(id)/assignments", [
            URLQueryItem(name: "include[]", value: "submission"),
            URLQueryItem(name: "order_by", value: "due_at"),
            URLQueryItem(name: "per_page", value: "100"),
        ])
        return rows.compactMap { Self.assignment($0, course: id) }
    }

    func missing(in courses: [SchoolCourse]) async throws -> [SchoolAssignment] {
        let rows = try await get("api/v1/users/self/missing_submissions", [
            URLQueryItem(name: "filter[]", value: "submittable"),
            URLQueryItem(name: "per_page", value: "50"),
        ])
        return rows.compactMap { Self.assignment($0, course: $0["course_id"] as? Int ?? 0, missing: true) }
    }

    func announcements(in courses: [SchoolCourse]) async throws -> [SchoolAnnouncement] {
        let ids = courses.filter { $0.source == "canvas" }.map { Self.number($0.id) }
        guard !ids.isEmpty else { return [] }
        let start = Calendar.current.date(byAdding: .day, value: -21, to: .now)!
        var query = ids.map { URLQueryItem(name: "context_codes[]", value: "course_\($0)") }
        query += [URLQueryItem(name: "start_date", value: Due.string(start, hasTime: false)),
                  URLQueryItem(name: "per_page", value: "30")]
        let rows = try await get("api/v1/announcements", query)
        let iso = ISO8601DateFormatter()
        return rows.compactMap { a in
            guard let id = a["id"] as? Int else { return nil }
            let course = (a["context_code"] as? String ?? "").replacingOccurrences(of: "course_", with: "")
            return SchoolAnnouncement(id: "canvas:announcement:\(id)", title: a["title"] as? String ?? "Announcement",
                                      courseID: "canvas:\(course)", posted: (a["posted_at"] as? String).flatMap { iso.date(from: $0) },
                                      text: Self.plainText(a["message"] as? String ?? ""), url: a["html_url"] as? String)
        }
    }

    func references() async throws -> [Reference] { try await plannerItems() }
}
