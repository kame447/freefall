import Foundation
import Testing
import FreefallClient
import FreefallCore
@testable import FreefallApp

/// The fake brain deliberately never opens a socket or a microphone.
@MainActor
struct WakeConnectionTests {
    func fixture() -> (AppState, () -> Int) {
        let state = onboardingState()
        state.brainURL = "ws://127.0.0.1:8765/v1/session"
        state.autoStartBrain = true
        var attempts = 0
        state.ensureBrain = { _, _ in attempts += 1 }
        return (state, { attempts })
    }

    @Test func enablingFromOffConnectsOnce() {
        let (state, attempts) = fixture()
        #expect(state.status == .off)
        state.wakeEnabled = true
        #expect(state.status == .connecting && attempts() == 1)
        #expect(!state.wakeRunning)
        state.wakeEnabled = false
        state.wakeEnabled = true
        #expect(attempts() == 1)
        state.wakeEnabled = false
    }

    @Test func connectedModeChangeReopensSession() {
        let (state, attempts) = fixture()
        state.mode = .background
        state.session = ClientSession(config: SessionConfig())
        state.status = .connected
        state.mode = .guide
        #expect(state.status == .connecting && attempts() == 1)
        #expect(state.session == nil && !state.wakeRunning)
    }

    @Test func closingOldSessionCannotDisableWakeOnModeChange() {
        let (state, attempts) = fixture()
        state.mode = .background
        let old = ClientSession(config: SessionConfig())
        old.events.wakeOff = { [weak state, weak old] in
            if state?.session === old { state?.wakeEnabled = false }
        }
        state.session = old
        state.status = .connecting
        state.wakeEnabled = true
        state.mode = .guide
        #expect(old.stopped && state.wakeEnabled && attempts() == 1)
        #expect(!state.wakeRunning)
        state.wakeEnabled = false
    }

    @Test func failedConnectionDisarmsAndNextOptInRetries() {
        let (state, attempts) = fixture()
        state.wakeEnabled = true
        state.status = .unreachable("offline")
        #expect(!state.wakeEnabled && !state.wakeRunning)
        state.wakeEnabled = true
        #expect(state.status == .connecting && attempts() == 2)
        state.wakeEnabled = false
    }

    @Test func activationWaitsForDisclosure() {
        let (state, attempts) = fixture()
        state.consent = Disclosure.Consent()
        state.wakeEnabled = true
        #expect(state.needsDisclosure && attempts() == 0 && !state.wakeRunning)
        state.wakeEnabled = false
    }
}
