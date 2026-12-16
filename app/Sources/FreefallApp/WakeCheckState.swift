import Foundation

/// Only a fresh, single-use reply can finish a check. A request overlapping
/// another task may stop it, but cannot start work after that task ends.
struct WakeCheckState {
    private var token: String?
    private var deadline = 0.0
    private(set) var stopOnly = false
    var pending: Bool { token != nil }

    mutating func begin(stopOnly: Bool, now: TimeInterval = ProcessInfo.processInfo.systemUptime) -> String {
        let id = UUID().uuidString
        self.stopOnly = stopOnly
        deadline = now + 12
        token = id
        return id
    }

    mutating func markBusy() { if pending { stopOnly = true } }

    mutating func cancel(_ id: String) -> Bool {
        guard token == id else { return false }
        token = nil
        return true
    }

    mutating func consume(_ id: String, now: TimeInterval = ProcessInfo.processInfo.systemUptime) -> Bool {
        cancel(id) && now < deadline
    }
}
