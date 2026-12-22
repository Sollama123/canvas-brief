import Foundation

/// Google Classroom (read-only) through the shared Google sign-in.
struct GoogleClassroom: SchoolSource {
    let google: Google
    var sourceName: String { "Google Classroom" }
    var idPrefix: String { "classroom" }
    private let base = "https://classroom.googleapis.com/v1"

    private static let cache = TTLCache<[SchoolAssignment]>(ttl: 120)
    private static var generation = 0
    /// Forget cached assignments, so a manual refresh shows current grades.
    static func clearCache() { generation += 1 }

    /// Every page of a Classroom list (up to 5), following `nextPageToken`.
    private func pages(_ url: String, key: String) async throws -> [[String: Any]] {
        var out: [[String: Any]] = []
        var token = ""
        for _ in 0..<5 {
            let reply = try await google.get(url + token)
            out += reply[key] as? [[String: Any]] ?? []
            guard let next = reply["nextPageToken"] as? String, !next.isEmpty,
                  let q = next.addingPercentEncoding(withAllowedCharacters: .alphanumerics) else { break }
            token = "&pageToken=\(q)"
        }
        return out
    }

    func courses() async throws -> [SchoolCourse] {
        let rows = try await pages("\(base)/courses?studentId=me&courseStates=ACTIVE&pageSize=50", key: "courses")
        return try await withThrowingTaskGroup(of: SchoolCourse?.self) { group in
            for c in rows {
                group.addTask {
                    guard let id = c["id"] as? String, let name = c["name"] as? String else { return nil }
                    let code = (c["section"] as? String).map { courseCode("\(name) \($0)") } ?? courseCode(name)
                    let course = SchoolCourse(id: "classroom:\(id)", source: "classroom", name: name, code: code, score: nil, grade: nil)
                    // Classroom has no course total; average the returned grades.
                    let graded = ((try? await assignments(in: course)) ?? []).filter { $0.score != nil && ($0.points ?? 0) > 0 }
                    let total = graded.compactMap(\.points).reduce(0, +)
                    let score = graded.isEmpty ? nil : graded.compactMap(\.score).reduce(0, +) / total * 100
                    return SchoolCourse(id: course.id, source: "classroom", name: name, code: code, score: score, grade: nil)
                }
            }
            return try await group.reduce(into: []) { if let c = $1 { $0.append(c) } }
        }
    }

    func missing(in courses: [SchoolCourse]) async throws -> [SchoolAssignment] {
        var out: [SchoolAssignment] = []
        for course in courses where course.source == "classroom" {
            out += try await assignments(in: course).filter { $0.missing && !$0.submitted }
        }
        return out
    }

    func announcements(in courses: [SchoolCourse]) async throws -> [SchoolAnnouncement] {
        var out: [SchoolAnnouncement] = []
        let iso = ISO8601DateFormatter()
        iso.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let plain = ISO8601DateFormatter() // Google drops the fractional part when it is zero
        for course in courses where course.source == "classroom" {
            let id = course.id.dropFirst("classroom:".count)
            // One course the student can't read must not blank every announcement.
            let rows = (try? await google.get("\(base)/courses/\(id)/announcements?pageSize=5"))?["announcements"] as? [[String: Any]] ?? []
            for a in rows {
                let text = a["text"] as? String ?? ""
                out.append(SchoolAnnouncement(id: "classroom:\(a["id"] as? String ?? UUID().uuidString)",
                                              title: String(text.split(separator: "\n").first ?? "Announcement").prefix(120).description,
                                              courseID: course.id,
                                              posted: (a["updateTime"] as? String).flatMap { iso.date(from: $0) ?? plain.date(from: $0) },
                                              text: text, url: a["alternateLink"] as? String))
            }
        }
        return out
    }

    func assignments(in course: SchoolCourse) async throws -> [SchoolAssignment] {
        let cacheKey = "\(Self.generation)|\(course.id)"
        if let cached = await Self.cache.get(cacheKey) { return cached }
        let id = String(course.id.dropFirst("classroom:".count))
        async let workTask = courseWork(course: id)
        async let subsTask = submissions(course: id)
        let (work, subs) = try await (workTask, subsTask)
        let result = work.map { w in
            let s = subs[w.workID]
            let turnedIn = ["TURNED_IN", "RETURNED"].contains(s?.state ?? "")
            return SchoolAssignment(id: "classroom:\(id)/\(w.workID)", courseID: course.id, name: w.title, due: w.due,
                                    points: w.points, score: s?.grade, submitted: turnedIn, graded: s?.grade != nil,
                                    missing: !turnedIn && Due.isOverdue(w.due), late: s?.late ?? false, url: w.url)
        }
        await Self.cache.put(cacheKey, result)
        return result
    }

    func references() async throws -> [Reference] {
        let list = try await courses()
        var refs: [Reference] = []
        for course in list {
            refs += try await assignments(in: course).filter { !$0.submitted }.map { a in
                var r = a.asReference
                r.course = course.code
                return r
            }
        }
        return refs
    }

    // MARK: API

    private struct Work {
        let workID: String
        let title: String
        let due: String?
        let points: Double?
        let url: String?
    }

    private struct Submission {
        let state: String
        let grade: Double?
        let late: Bool
    }

    private func courseWork(course: String) async throws -> [Work] {
        let rows = try await pages("\(base)/courses/\(course)/courseWork?pageSize=100", key: "courseWork")
        return rows.compactMap { w in
            guard let id = w["id"] as? String else { return nil }
            var due: String?
            if let d = w["dueDate"] as? [String: Int], let y = d["year"], let m = d["month"], let day = d["day"] {
                // Google omits zero fields, so {} is midnight UTC; no dueTime at all means end of day.
                let t = w["dueTime"] as? [String: Int]
                let noTime = w["dueTime"] == nil
                var comps = DateComponents(timeZone: .gmt, year: y, month: m, day: day, hour: t?["hours"] ?? (noTime ? 23 : 0), minute: t?["minutes"] ?? (noTime ? 59 : 0))
                comps.calendar = Calendar(identifier: .gregorian)
                due = comps.date.map { Due.string($0, hasTime: true) }
            }
            return Work(workID: id, title: w["title"] as? String ?? "Assignment", due: due,
                        points: w["maxPoints"] as? Double, url: w["alternateLink"] as? String)
        }
    }

    private func submissions(course: String) async throws -> [String: Submission] {
        let rows = try await pages("\(base)/courses/\(course)/courseWork/-/studentSubmissions?userId=me&pageSize=100", key: "studentSubmissions")
        var out: [String: Submission] = [:]
        for s in rows {
            guard let work = s["courseWorkId"] as? String else { continue }
            out[work] = Submission(state: s["state"] as? String ?? "", grade: s["assignedGrade"] as? Double, late: s["late"] as? Bool ?? false)
        }
        return out
    }
}
