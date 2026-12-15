import Foundation

public enum ScreenCaptureState: Equatable, Sendable {
    case disabled
    case permissionRequired
    case starting
    /// A JPEG was queued on the Mac; this is not a server acknowledgement.
    case frameQueued
    case unavailable(String)
}

/// Main-queue capture generation and one retry budget for an unopened frame
/// stream. Never automatically reuse sequence numbers after queuing a frame.
struct CaptureStartup {
    enum Failure: Equatable { case stale, retry, stop }

    private var current: UUID?
    private var hasQueuedFrame = false
    private var spentRetry = false

    mutating func begin() -> UUID {
        let ticket = UUID()
        current = ticket
        return ticket
    }

    func isCurrent(_ ticket: UUID) -> Bool { current == ticket }

    mutating func noteFrame(_ ticket: UUID) -> Bool {
        guard isCurrent(ticket), !hasQueuedFrame else { return false }
        hasQueuedFrame = true
        return true
    }

    mutating func fail(_ ticket: UUID, onlyBeforeFrame: Bool, allowRetry: Bool) -> Failure {
        guard isCurrent(ticket), !onlyBeforeFrame || !hasQueuedFrame else { return .stale }
        current = nil
        guard allowRetry, !hasQueuedFrame, !spentRetry else { return .stop }
        spentRetry = true
        return .retry
    }

    mutating func cancel() { current = nil }
}
