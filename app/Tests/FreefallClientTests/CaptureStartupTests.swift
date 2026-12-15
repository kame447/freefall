@testable import FreefallClient
import Testing

@Test func firstFrameTimeoutRetriesOnceAndRejectsOldCallbacks() {
    var state = CaptureStartup()
    let initial = state.begin()
    let observed1 = state.fail(initial, onlyBeforeFrame: true, allowRetry: true)
    #expect(observed1 == .retry)
    let second = state.begin()
    #expect(!state.isCurrent(initial))
    let observed2 = state.noteFrame(initial)
    #expect(!observed2)
    let observed3 = state.fail(initial, onlyBeforeFrame: false, allowRetry: true)
    #expect(observed3 == .stale)
    #expect(state.isCurrent(second))
    let observed4 = state.fail(second, onlyBeforeFrame: true, allowRetry: true)
    #expect(observed4 == .stop)
    #expect(!state.isCurrent(second))
}

@Test func watchdogCannotRestartAStreamThatAlreadyQueuedAFrame() {
    var state = CaptureStartup()
    let ticket = state.begin()
    let observed5 = state.noteFrame(ticket)
    #expect(observed5)
    let observed6 = state.noteFrame(ticket)
    #expect(!observed6)
    let observed7 = state.fail(ticket, onlyBeforeFrame: true, allowRetry: true)
    #expect(observed7 == .stale)
    #expect(state.isCurrent(ticket))
    let observed8 = state.fail(ticket, onlyBeforeFrame: false, allowRetry: true)
    #expect(observed8 == .stop)
}

@Test func disabledRetryAndClosedSessionNeverReopenFromAStaleCallback() {
    var state = CaptureStartup()
    let refused = state.begin()
    let observed9 = state.fail(refused, onlyBeforeFrame: false, allowRetry: false)
    #expect(observed9 == .stop)
    let closed = state.begin()
    state.cancel()
    #expect(!state.isCurrent(closed))
    let observed10 = state.noteFrame(closed)
    #expect(!observed10)
    let observed11 = state.fail(closed, onlyBeforeFrame: false, allowRetry: true)
    #expect(observed11 == .stale)
}
