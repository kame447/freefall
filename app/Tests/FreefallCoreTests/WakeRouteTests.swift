import Foundation
import Testing
@testable import FreefallCore

struct WakeRouteTests {
    private func quietChunk(_ tag: Int16 = 0) -> Data {
        var samples = [Int16](repeating: tag, count: WakeStateMachine.chunkBytes / 2)
        return samples.withUnsafeMutableBytes { Data($0) }
    }

    private func voicedChunk(amplitude: Int16 = 4000, marker: Int16 = 4000) -> Data {
        var samples = [Int16](repeating: amplitude, count: WakeStateMachine.chunkBytes / 2)
        samples[0] = marker
        return samples.withUnsafeMutableBytes { Data($0) }
    }

    private func firstSample(_ data: Data, atByte offset: Int) -> Int16 {
        let lo = UInt16(data[data.startIndex + offset])
        let hi = UInt16(data[data.startIndex + offset + 1]) << 8
        return Int16(bitPattern: lo | hi)
    }

    @Test func sshIsOptionalAndDisclosed() throws {
        let p = BrainLaunch.spec(provider: "Qwen (SSH)", model: "test")
        #expect(p == "openai-ssh:test")
        #expect(Disclosure.recipients(provider: "Qwen (SSH)", liveProvider: nil, openAIKey: false) == ["Qwen (SSH)"])
        for spec in [p, "openai:test", "ollama:test", "fake:demo"] {
            let cmd = try BrainLaunch.command(install: nil, bundlePath: "/a/app/build/Freefall.app",
                                              uvCandidates: [], host: "127.0.0.1", port: 8765,
                                              providerSpec: spec, exists: { _ in true })
            #expect(cmd.arguments.contains("qwen-asr:ja") == (spec == p))
            #expect(cmd.arguments.contains(spec))
        }
    }

    @Test func decodeContinuousWorkerResponses() {
        #expect(WakeStateMachine.decodeResponse(Data([48, 0, 0, 0, 0])) == .noMatch)
        #expect(WakeStateMachine.decodeResponse(Data([49, 0, 0, 0, 0])) == .solo)
        var off = UInt32(24_960).littleEndian
        let payload = Data([50]) + withUnsafeBytes(of: &off) { Data($0) }
        #expect(WakeStateMachine.decodeResponse(payload) == .continuous(splitOffset: 24_960))
        #expect(WakeStateMachine.decodeResponse(Data([50, 0, 0])) == nil)
        #expect(WakeStateMachine.decodeResponse(Data([99, 0, 0, 0, 0])) == nil)
    }

    @Test func continuousOneBreathSkipsGreetingPreservesOnsetAndRunsOnce() {
        var sm = WakeStateMachine()
        var now = 1.0
        func step(_ chunk: Data, blocked: Bool = false) -> [WakeAction] {
            now += 0.04
            return sm.consume(chunk, now: now, blocked: blocked)
        }

        // Pre-roll silence -> wake ("フリー") -> 120ms pause -> command ("Slack閉じて") -> 240ms silence
        for _ in 0..<3 { #expect(step(quietChunk()).isEmpty) }
        for _ in 0..<8 { #expect(step(voicedChunk(marker: 4111)).isEmpty) }
        for _ in 0..<3 { #expect(step(quietChunk()).isEmpty) }
        // Distinct marker at the very first sample of the command to verify zero leading clipping
        #expect(step(voicedChunk(marker: 5222)).isEmpty)
        for _ in 0..<9 { #expect(step(voicedChunk(marker: 4333)).isEmpty) }

        var checkAction: (Data, UInt64)?
        for _ in 0..<WakeStateMachine.wakeQuietChunks {
            for a in step(quietChunk()) {
                if case .check(let packet, let token) = a { checkAction = (packet, token) }
                if case .wake = a { Issue.record("continuous utterance must not play greeting") }
                if case .audio = a { Issue.record("audio emitted before wake check resolved") }
            }
        }
        guard let (packet, token) = checkAction else {
            Issue.record("expected wake check")
            return
        }

        // Split right before the 120 ms pause + command (chunk index 3 + 8 + 2 = 13 -> 1 chunk pre-roll before marker 5222)
        let splitOffset = 13 * WakeStateMachine.chunkBytes
        #expect(packet.count > splitOffset)
        let resolved = sm.resolve(.continuous(splitOffset: splitOffset), token: token, now: now, blocked: false)
        #expect(resolved.isEmpty) // still needs remaining silence chunks to reach 560 ms

        var emitted: [Data] = []
        var woke = 0
        for _ in 0..<(WakeStateMachine.commandQuietChunks - WakeStateMachine.wakeQuietChunks) {
            for a in step(quietChunk()) {
                if case .wake = a { woke += 1 }
                if case .audio(let data) = a { emitted.append(data) }
            }
        }
        // Extra silence must not double-emit
        for _ in 0..<10 {
            for a in step(quietChunk()) {
                if case .wake = a { woke += 1 }
                if case .audio(let data) = a { emitted.append(data) }
            }
        }

        #expect(woke == 0)
        #expect(emitted.count == 1)
        let out = emitted[0]
        // Leading 100ms silence + 1 quiet pre-roll chunk -> command onset marker 5222 must be intact
        let markerOffset = WakeStateMachine.leadingSilenceBytes + WakeStateMachine.chunkBytes
        #expect(firstSample(out, atByte: markerOffset) == 5222)
    }

    @Test func briefPauseContinuationDuringCheckOrGraceSkipsGreetingAndPreservesPreRoll() {
        var sm = WakeStateMachine()
        var now = 10.0
        func step(_ chunk: Data, blocked: Bool = false) -> [WakeAction] {
            now += 0.04
            return sm.consume(chunk, now: now, blocked: blocked)
        }

        // Standalone "フリー" followed by 240 ms pause triggers wake check
        for _ in 0..<2 { #expect(step(quietChunk()).isEmpty) }
        for _ in 0..<7 { #expect(step(voicedChunk(marker: 4100)).isEmpty) }
        var token: UInt64?
        for _ in 0..<WakeStateMachine.wakeQuietChunks {
            for a in step(quietChunk()) {
                if case .check(_, let t) = a { token = t }
            }
        }
        guard let checkToken = token else {
            Issue.record("expected wake check")
            return
        }

        // User starts speaking "Slack閉じて" right as worker is checking (1st chunk arrives during .checking!)
        #expect(step(voicedChunk(marker: 6111)).isEmpty)
        // Worker resolves as .solo; state machine enters .awaitingContinuation with the buffered 1st chunk
        let afterResolve = sm.resolve(.solo, token: checkToken, now: now, blocked: false)
        #expect(afterResolve.isEmpty)

        // 2nd voiced chunk arrives immediately -> transitions straight to .command without .wake ("はい")
        var woke = 0
        var emitted: [Data] = []
        for a in step(voicedChunk(marker: 6222)) {
            if case .wake = a { woke += 1 }
            if case .audio(let d) = a { emitted.append(d) }
        }
        for _ in 0..<4 {
            for a in step(voicedChunk(marker: 4300)) {
                if case .wake = a { woke += 1 }
                if case .audio(let d) = a { emitted.append(d) }
            }
        }
        for _ in 0..<WakeStateMachine.commandQuietChunks {
            for a in step(quietChunk()) {
                if case .wake = a { woke += 1 }
                if case .audio(let d) = a { emitted.append(d) }
            }
        }

        #expect(woke == 0)
        #expect(emitted.count == 1)
        let out = emitted[0]
        // 240 ms pre-roll + first voiced chunk (6111) + second voiced chunk (6222) preserved without duplication
        #expect(firstSample(out, atByte: WakeStateMachine.preRollBytes) == 6111)
        #expect(firstSample(out, atByte: WakeStateMachine.preRollBytes + WakeStateMachine.chunkBytes) == 6222)
    }

    @Test func standaloneWakePlaysGreetingMutesEchoTailAndCapturesFollowUpCommand() {
        var sm = WakeStateMachine()
        var now = 20.0
        func step(_ chunk: Data, blocked: Bool = false) -> [WakeAction] {
            now += 0.04
            return sm.consume(chunk, now: now, blocked: blocked)
        }

        for _ in 0..<2 { #expect(step(quietChunk()).isEmpty) }
        for _ in 0..<7 { #expect(step(voicedChunk(marker: 4100)).isEmpty) }
        var token: UInt64?
        for _ in 0..<WakeStateMachine.wakeQuietChunks {
            for a in step(quietChunk()) {
                if case .check(_, let t) = a { token = t }
            }
        }
        #expect(sm.resolve(.solo, token: token!, now: now, blocked: false).isEmpty)

        // Grace window (200 ms) expires with silence -> emits .wake once
        var woke = 0
        for _ in 0..<WakeStateMachine.continuationGraceChunks {
            for a in step(quietChunk()) {
                if case .wake = a { woke += 1 }
            }
        }
        #expect(woke == 1)
        #expect(sm.isWaitingForCommand)

        // While "はい、どうぞ" is playing (blocked=true) AND during 220ms echo tail after unblock,
        // loud speaker audio (marker 9999) must NOT leak into command capture.
        for _ in 0..<15 { #expect(step(voicedChunk(amplitude: 9000, marker: 9999), blocked: true).isEmpty) }
        for _ in 0..<5 { #expect(step(voicedChunk(amplitude: 7000, marker: 8888), blocked: false).isEmpty) }
        #expect(sm.isWaitingForCommand)

        // After echo cooldown, user speaks follow-up command (marker 7111) and finishes with 560 ms silence
        for _ in 0..<3 { #expect(step(quietChunk()).isEmpty) }
        #expect(step(voicedChunk(marker: 7111)).isEmpty)
        for _ in 0..<5 { #expect(step(voicedChunk(marker: 4444)).isEmpty) }
        var emitted: [Data] = []
        for _ in 0..<WakeStateMachine.commandQuietChunks {
            for a in step(quietChunk()) {
                if case .audio(let d) = a { emitted.append(d) }
            }
        }

        #expect(emitted.count == 1)
        let out = emitted[0]
        // Verify greeting markers 9999 / 8888 never leaked, while command onset 7111 is present
        var found7111 = false
        var foundEcho = false
        for offset in stride(from: 0, to: out.count, by: WakeStateMachine.chunkBytes) {
            let m = firstSample(out, atByte: offset)
            if m == 7111 { found7111 = true }
            if m == 9999 || m == 8888 { foundEcho = true }
        }
        #expect(found7111)
        #expect(!foundEcho)
    }

    @Test func falseTriggerStaleTokenAndTimeoutNeverExecute() {
        var sm = WakeStateMachine()
        var now = 30.0
        func step(_ chunk: Data, blocked: Bool = false) -> [WakeAction] {
            now += 0.04
            return sm.consume(chunk, now: now, blocked: blocked)
        }

        // 1. Non-wake utterance (.none verdict) produces no wake and no audio
        for _ in 0..<6 { _ = step(voicedChunk()) }
        var token1: UInt64?
        for _ in 0..<WakeStateMachine.wakeQuietChunks {
            for a in step(quietChunk()) {
                if case .check(_, let t) = a { token1 = t }
            }
        }
        #expect(sm.resolve(.noMatch, token: token1!, now: now, blocked: false).isEmpty)
        #expect(!sm.isWaitingForCommand)

        // 2. Stale token after blocked=true is ignored (prevents double/phantom triggers)
        for _ in 0..<6 { _ = step(voicedChunk()) }
        var token2: UInt64?
        for _ in 0..<WakeStateMachine.wakeQuietChunks {
            for a in step(quietChunk()) {
                if case .check(_, let t) = a { token2 = t }
            }
        }
        #expect(step(quietChunk(), blocked: true).isEmpty)
        #expect(sm.resolve(.continuous(splitOffset: 0), token: token2!, now: now, blocked: false).isEmpty)

        // 3. Standalone wake expires cleanly after 9 s with no follow-up speech
        // Transition blocked -> false first, then advance past the 220 ms echo-tail mute
        #expect(step(quietChunk(), blocked: false).isEmpty)
        now += 0.30
        for _ in 0..<6 { _ = step(voicedChunk()) }
        var token3: UInt64?
        for _ in 0..<WakeStateMachine.wakeQuietChunks {
            for a in step(quietChunk()) {
                if case .check(_, let t) = a { token3 = t }
            }
        }
        #expect(sm.resolve(.solo, token: token3!, now: now, blocked: false).isEmpty)
        for _ in 0..<WakeStateMachine.continuationGraceChunks { _ = step(quietChunk()) }
        #expect(sm.isWaitingForCommand)
        now += WakeStateMachine.commandWindowSeconds + 1.0
        #expect(step(quietChunk()).isEmpty)
        #expect(!sm.isWaitingForCommand)
    }

    @Test func ambientFloorDoesNotDeafenQuietWakeAfterLoudSpeech() {
        var sm = WakeStateMachine()
        var now = 50.0
        func step(_ chunk: Data, blocked: Bool = false) -> [WakeAction] {
            now += 0.04
            return sm.consume(chunk, now: now, blocked: blocked)
        }

        // 4 seconds (100 chunks) of loud unrelated conversation (RMS ~0.09)
        for _ in 0..<100 { _ = step(voicedChunk(amplitude: 3000, marker: 3000)) }
        var token1: UInt64?
        for _ in 0..<WakeStateMachine.wakeQuietChunks {
            for a in step(quietChunk()) {
                if case .check(_, let t) = a { token1 = t }
            }
        }
        #expect(token1 != nil)
        #expect(sm.resolve(.noMatch, token: token1!, now: now, blocked: false).isEmpty)

        // Immediately followed by a soft-spoken "フリー" (amplitude 260 -> RMS ~0.008)
        for _ in 0..<8 { _ = step(voicedChunk(amplitude: 260, marker: 260)) }
        var token2: UInt64?
        for _ in 0..<WakeStateMachine.wakeQuietChunks {
            for a in step(quietChunk()) {
                if case .check(_, let t) = a { token2 = t }
            }
        }
        #expect(token2 != nil)
    }
}
