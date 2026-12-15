import Foundation
import Testing
@testable import FreefallApp

@Test func cachedTasksCannotStayActiveAfterRelaunch() throws {
    let started = Date(timeIntervalSince1970: 10)
    let recovered = Date(timeIntervalSince1970: 20)
    let rows = ["active", "queued", "done", "stopped"].enumerated().map { i, state in
        TaskRecord(id: String(i), title: "Synthetic task", state: state, started: started,
                   ended: state == "done" ? started : nil, mode: "dry-run", notes: ["note"])
    }
    let data = try JSONEncoder().encode(rows)
    let result = HistoryStore.decode(data, recoveredAt: recovered)
    #expect(result.map(\.state) == ["stopped", "stopped", "done", "stopped"])
    #expect(result.map(\.id) == rows.map(\.id))
    #expect(result.map(\.notes) == rows.map(\.notes))
    #expect(result[0].ended == recovered)
    #expect(result[2].ended == started)
    #expect(result[3].ended == nil)
    #expect(HistoryStore.decode(Data("invalid".utf8)).isEmpty)
}
