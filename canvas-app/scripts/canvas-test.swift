import Foundation

// Stand-ins for the two types the client borrows from the rest of the app.
struct AIError: LocalizedError {
    let message: String
    init(_ message: String) { self.message = message }
    var errorDescription: String? { message }
}

struct Reference {
    var id: String, source: String, kind: String, title: String, course: String
    var due: String?, url: String?, points: Double?, submitted: Bool
}

/// Answers every request from `answers`, keyed by path and page.
final class FakeCanvas: URLProtocol {
    struct Answer { var status = 200; var headers: [String: String] = [:]; var body = "[]" }
    nonisolated(unsafe) static var answers: [String: [Answer]] = [:]
    nonisolated(unsafe) static var seen: [URLRequest] = []

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        Self.seen.append(request)
        let url = request.url!
        let page = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems?.first { $0.name == "page" }?.value
        let key = url.lastPathComponent + (page.map { "?\($0)" } ?? "")
        var queue = Self.answers[key] ?? [Answer(status: 404, body: "{}")]
        let a = queue.count > 1 ? queue.removeFirst() : queue[0]
        Self.answers[key] = queue
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: url, statusCode: a.status, httpVersion: nil, headerFields: a.headers)!, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(a.body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
}

func check(_ ok: Bool, _ what: String) {
    print(ok ? "ok   \(what)" : "FAIL \(what)")
    if !ok { exit(1) }
}

func fails(_ work: () async throws -> Void) async -> String? {
    do { try await work(); return nil } catch { return error.localizedDescription }
}

@main
struct CanvasTest {
    static func main() async throws {
        URLProtocol.registerClass(FakeCanvas.self)
        typealias A = FakeCanvas.Answer
        let canvas = CanvasLMS(baseURL: "http://school.example/login", token: "not-a-real-token")!
        check(canvas.base.absoluteString == "https://school.example", "a typed http address becomes https")

        func next(_ url: String) -> [String: String] { ["Link": "<\(url)>; rel=\"next\""] }
        let more = "https://school.example/api/v1/courses?page="
        FakeCanvas.answers["courses"] = [A(headers: next(more + "2"), body: #"[{"id":1,"name":"One"}]"#)]
        for i in 2...12 { FakeCanvas.answers["courses?\(i)"] = [A(headers: i < 12 ? next(more + "\(i + 1)") : [:], body: "[{\"id\":\(i),\"name\":\"C\(i)\"}]")] }
        check(try await canvas.courses().count == 12, "every page is read, not only the first ten")

        FakeCanvas.answers["courses"] = [A(headers: next("https://elsewhere.example/api/v1/courses?page=2"))]
        FakeCanvas.seen = []
        check(await fails { _ = try await canvas.courses() }?.contains("another server") == true, "a next page on another server is refused")
        check(FakeCanvas.seen.allSatisfy { $0.url?.host() == "school.example" }, "the token is not sent there")

        FakeCanvas.answers["courses"] = [A(status: 429, headers: ["Retry-After": "0"], body: "{}"),
                                         A(status: 403, headers: ["Retry-After": "0"], body: "403 Forbidden (Rate Limit Exceeded)"),
                                         A(body: #"[{"id":1,"name":"One"}]"#)]
        check(try await canvas.courses().count == 1, "throttling is waited out")
        check(HTTP.retryDelay(status: 403, retryAfter: nil, body: Data("{}".utf8), attempt: 0) == nil, "a plain 403 is not repeated")
        check(HTTP.retryDelay(status: 500, retryAfter: nil, body: Data(), attempt: 3) == nil, "retries end")

        FakeCanvas.answers["courses"] = [A(body: #"{"login":"page"}"#)]
        check(await fails { _ = try await canvas.courses() } != nil, "an answer that is not a list is an error, not zero courses")

        FakeCanvas.answers["items"] = [A(body: """
        [{"plannable_type":"assignment","plannable_id":7,"plannable":{"title":"Paper","due_at":"2026-12-09T04:59:59Z"},"submissions":{"submitted":false,"graded":true}},
         {"plannable_type":"assignment","plannable_id":8,"plannable":{"title":"Open"},"submissions":{"submitted":false,"graded":false}}]
        """)]
        let items = try await canvas.plannerItems()
        check(items.map(\.submitted) == [true, false], "graded paper work counts as done")
        check(items[0].due == Due.string(Date(timeIntervalSince1970: 1_796_792_399), hasTime: true), "UTC becomes local time")

        // Courses load, missing work does not: keep the old rows and say so.
        FakeCanvas.answers["courses"] = [A(body: #"[{"id":1,"name":"One"}]"#)]
        FakeCanvas.answers["missing_submissions"] = [A(status: 403, body: "{}")]
        FakeCanvas.answers["announcements"] = [A()]
        let load = await SchoolLoad(canvas)
        check(load.courses?.count == 1 && load.missing == nil && load.news?.isEmpty == true, "a failed part is nil, not empty")
        check(load.problems.count == 1 && load.problems[0].contains("missing work"), "and it is named")
        let old = [SchoolAssignment(id: "canvas:assignment:1", courseID: "canvas:1", name: "Late", due: nil, points: nil, score: nil,
                                    submitted: false, graded: false, missing: true, late: false, url: nil)]
        check(SchoolLoad.merge([load], \.missing, old: old) { $0.id } == old, "the last known missing work stays")
    }
}
