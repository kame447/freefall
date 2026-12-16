import Testing
@testable import FreefallApp

@Test func wakeReplyMustBeFreshAndSingleUse() {
    var check = WakeCheckState()
    let first = check.begin(stopOnly: false, now: 1)
    let next = check.begin(stopOnly: false, now: 2)
    let outdated = check.consume(first, now: 3)
    #expect(!outdated)
    let replaced = check.cancel(first)
    #expect(!replaced)
    #expect(check.pending)
    let fresh = check.consume(next, now: 4)
    #expect(fresh)
    #expect(!check.pending)
    let replayed = check.consume(next, now: 4)
    #expect(!replayed)
    let late = check.begin(stopOnly: false, now: 5)
    let expired = check.consume(late, now: 17)
    #expect(!expired)
    #expect(!check.pending)
}

@Test func wakeReplyCannotSurviveStopDisconnectOrAnotherTask() {
    var check = WakeCheckState()
    let stopped = check.begin(stopOnly: false, now: 1)
    check = WakeCheckState()
    let cancelled = check.consume(stopped, now: 2)
    #expect(!cancelled)
    let busy = check.begin(stopOnly: false, now: 3)
    check.markBusy()
    let overlap = check.consume(busy, now: 4)
    #expect(overlap)
    #expect(check.stopOnly)
    let active = check.begin(stopOnly: true, now: 5)
    let activeTask = check.consume(active, now: 6)
    #expect(activeTask)
    #expect(check.stopOnly)
}
