import Foundation

/// Result returned by the local acoustic wake worker (`freefall.audio.wake --continuous`).
public enum WakeVerdict: Equatable, Sendable {
    case noMatch
    case solo
    case continuous(splitOffset: Int)
}

/// Side effects requested by `WakeStateMachine` after consuming audio or resolving a wake check.
public enum WakeAction: Equatable, Sendable {
    case check(Data, token: UInt64)
    case wake
    case audio(Data)
}

/// Pure, deterministic chunk-level state machine for local acoustic wake listening.
///
/// Supports both:
/// - Standalone wake ("フリー" -> pause -> "はい、どうぞ" -> follow-up command)
/// - Continuous wake+command ("フリー、Slack閉じて" in one breath or with a brief pause ->
///   no "はい、どうぞ", short pre-roll retained, single command emission after end-of-speech silence)
public struct WakeStateMachine: Sendable {
    public static let bytesPerSecond = 48_000          // 24 kHz mono PCM16
    public static let chunkBytes = 1_920               // 40 ms
    public static let preRollBytes = 11_520            // 240 ms
    public static let leadingSilenceBytes = 4_800      // 100 ms
    public static let maxWakePacketBytes = 48_000 * 3  // 3 s sent to wake worker
    public static let maxUtteranceBytes = 48_000 * 16  // 16 s max utterance
    public static let wakeQuietChunks = 6              // 240 ms pause triggers wake check
    public static let continuationGraceChunks = 5      // 200 ms grace (~440 ms total) before "はい"
    public static let commandQuietChunks = 14          // 560 ms silence ends command
    public static let commandWindowSeconds: TimeInterval = 9.0
    public static let wakeMuteSeconds: TimeInterval = 0.40
    public static let unblockCooldownSeconds: TimeInterval = 0.22

    private enum Phase: Equatable, Sendable {
        case idle(audio: Data, voiced: Int, quiet: Int)
        case checking(
            token: UInt64,
            candidate: Data,
            quietSinceSpeech: Int,
            pending: Data,
            pendingVoiced: Int,
            pendingQuiet: Int,
            pendingSpeechOffset: Int?
        )
        case awaitingContinuation(
            preRoll: Data,
            audio: Data,
            voiced: Int,
            quiet: Int,
            elapsedChunks: Int
        )
        case waitingCommand(deadline: TimeInterval, audio: Data, voiced: Int, quiet: Int)
        case command(audio: Data, voiced: Int, quiet: Int)
    }

    private var phase: Phase = .idle(audio: Data(), voiced: 0, quiet: 0)
    private var ambientFloor: Double = 0.001
    private var tokenCounter: UInt64 = 0
    private var wasBlocked = false
    private var muteUntil: TimeInterval = 0

    public init() {}

    public var isWaitingForCommand: Bool {
        if case .waitingCommand = phase { return true }
        return false
    }

    public mutating func reset() {
        tokenCounter &+= 1
        phase = .idle(audio: Data(), voiced: 0, quiet: 0)
        wasBlocked = false
        muteUntil = 0
    }

    /// Decode the fixed 5-byte response from `freefall.audio.wake --continuous`.
    public static func decodeResponse(_ data: Data) -> WakeVerdict? {
        guard data.count == 5 else { return nil }
        let code = data[data.startIndex]
        switch code {
        case 48: // "0"
            return .noMatch
        case 49: // "1"
            return .solo
        case 50: // "2"
            let b0 = UInt32(data[data.startIndex + 1])
            let b1 = UInt32(data[data.startIndex + 2]) << 8
            let b2 = UInt32(data[data.startIndex + 3]) << 16
            let b3 = UInt32(data[data.startIndex + 4]) << 24
            return .continuous(splitOffset: Int(b0 | b1 | b2 | b3))
        default:
            return nil
        }
    }

    /// Compute normalized RMS [0, 1] for little-endian mono PCM16 bytes.
    public static func rms(pcm16 data: Data) -> Double {
        let count = data.count / 2
        guard count > 0 else { return 0 }
        var sum = 0.0
        data.withUnsafeBytes { raw in
            guard let base = raw.baseAddress else { return }
            for i in 0..<count {
                let lo = UInt16(base.load(fromByteOffset: i * 2, as: UInt8.self))
                let hi = UInt16(base.load(fromByteOffset: i * 2 + 1, as: UInt8.self)) << 8
                let sample = Int16(bitPattern: lo | hi)
                let f = Double(sample) / 32768.0
                sum += f * f
            }
        }
        return (sum / Double(count)).squareRoot()
    }

    private mutating func isVoiced(level: Double) -> Bool {
        let threshold = max(0.0011, ambientFloor * 1.95)
        let voiced = level > threshold
        // Asymmetric ambient floor: recover downward quickly in quiet rooms,
        // adapt upward very slowly during speech so a 3-5 s sentence never
        // raises the floor enough to deafen the next "フリー".
        if level < ambientFloor {
            ambientFloor = max(0.0004, 0.85 * ambientFloor + 0.15 * level)
        } else if !voiced {
            ambientFloor = 0.96 * ambientFloor + 0.04 * level
        } else {
            let capped = min(level, max(ambientFloor * 2.5, 0.004))
            ambientFloor = 0.996 * ambientFloor + 0.004 * capped
        }
        return voiced
    }

    private static func trimPreRoll(_ data: Data) -> Data {
        if data.count <= preRollBytes { return data }
        return Data(data.suffix(preRollBytes))
    }

    /// Consume one 40 ms PCM16 chunk at 24 kHz.
    public mutating func consume(
        _ chunk: Data,
        level: Double? = nil,
        now: TimeInterval,
        blocked: Bool
    ) -> [WakeAction] {
        if blocked {
            wasBlocked = true
            switch phase {
            case .waitingCommand(let deadline, _, _, _):
                // Keep the 9 s follow-up window while "はい、どうぞ" is playing,
                // but drop every audio frame so the greeting never enters recording.
                phase = .waitingCommand(deadline: deadline, audio: Data(), voiced: 0, quiet: 0)
            default:
                tokenCounter &+= 1
                phase = .idle(audio: Data(), voiced: 0, quiet: 0)
            }
            return []
        }

        if wasBlocked {
            wasBlocked = false
            muteUntil = max(muteUntil, now + Self.unblockCooldownSeconds)
        }

        if now < muteUntil {
            // Do not update the ambient noise floor or record acoustic tail of greeting/TTS.
            if case .waitingCommand(let deadline, _, _, _) = phase, now > deadline {
                phase = .idle(audio: Data(), voiced: 0, quiet: 0)
            }
            return []
        }

        let voicedChunk = isVoiced(level: level ?? Self.rms(pcm16: chunk))

        switch phase {
        case .idle(var audio, var voiced, var quiet):
            if voicedChunk { voiced += 1; quiet = 0 } else { quiet += 1 }
            audio.append(chunk)
            if voiced == 0 {
                audio = Self.trimPreRoll(audio)
                phase = .idle(audio: audio, voiced: 0, quiet: quiet)
                return []
            }
            if audio.count > Self.maxUtteranceBytes {
                phase = .idle(audio: Data(), voiced: 0, quiet: 0)
                return []
            }
            guard quiet >= Self.wakeQuietChunks else {
                phase = .idle(audio: audio, voiced: voiced, quiet: quiet)
                return []
            }
            guard voiced >= 2 else {
                phase = .idle(audio: Self.trimPreRoll(audio), voiced: 0, quiet: 0)
                return []
            }
            tokenCounter &+= 1
            let token = tokenCounter
            let packet = Data(audio.prefix(Self.maxWakePacketBytes))
            phase = .checking(
                token: token,
                candidate: audio,
                quietSinceSpeech: quiet,
                pending: Data(),
                pendingVoiced: 0,
                pendingQuiet: 0,
                pendingSpeechOffset: nil
            )
            return [.check(packet, token: token)]

        case .checking(let token, let candidate, let quietSinceSpeech, var pending, var pVoiced, var pQuiet, var pSpeechOffset):
            if voicedChunk {
                if pSpeechOffset == nil { pSpeechOffset = pending.count }
                pVoiced += 1
                pQuiet = 0
            } else {
                pQuiet += 1
            }
            pending.append(chunk)
            if pending.count > Self.maxUtteranceBytes {
                tokenCounter &+= 1
                phase = .idle(audio: Data(), voiced: 0, quiet: 0)
                return []
            }
            phase = .checking(
                token: token,
                candidate: candidate,
                quietSinceSpeech: quietSinceSpeech,
                pending: pending,
                pendingVoiced: pVoiced,
                pendingQuiet: pQuiet,
                pendingSpeechOffset: pSpeechOffset
            )
            return []

        case .awaitingContinuation(var preRoll, var audio, var voiced, var quiet, var elapsed):
            elapsed += 1
            if voicedChunk { voiced += 1; quiet = 0 } else { quiet += 1 }
            if voiced == 0 {
                preRoll.append(chunk)
                preRoll = Self.trimPreRoll(preRoll)
                if elapsed >= Self.continuationGraceChunks {
                    return enterStandaloneWake(now: now)
                }
                phase = .awaitingContinuation(preRoll: preRoll, audio: audio, voiced: 0, quiet: quiet, elapsedChunks: elapsed)
                return []
            }
            audio.append(chunk)
            if voiced >= 2 {
                // Continuous command started right after wake word: skip "はい、どうぞ"
                // and carry pre-roll + speech seamlessly into command capture.
                var combined = preRoll
                combined.append(audio)
                phase = .command(audio: combined, voiced: voiced, quiet: quiet)
                return []
            }
            // Single voiced chunk (40 ms): wait up to 2 extra chunks to confirm speech vs click.
            if elapsed >= Self.continuationGraceChunks + 2 {
                return enterStandaloneWake(now: now)
            }
            phase = .awaitingContinuation(preRoll: preRoll, audio: audio, voiced: voiced, quiet: quiet, elapsedChunks: elapsed)
            return []

        case .waitingCommand(let deadline, var audio, var voiced, var quiet):
            if now > deadline && voiced == 0 {
                phase = .idle(audio: Data(), voiced: 0, quiet: 0)
                return []
            }
            if voicedChunk { voiced += 1; quiet = 0 } else { quiet += 1 }
            audio.append(chunk)
            if voiced == 0 {
                audio = Self.trimPreRoll(audio)
                phase = .waitingCommand(deadline: deadline, audio: audio, voiced: 0, quiet: quiet)
                return []
            }
            if audio.count > Self.maxUtteranceBytes {
                phase = .idle(audio: Data(), voiced: 0, quiet: 0)
                return []
            }
            guard quiet >= Self.commandQuietChunks else {
                phase = .waitingCommand(deadline: deadline, audio: audio, voiced: voiced, quiet: quiet)
                return []
            }
            phase = .idle(audio: Data(), voiced: 0, quiet: 0)
            return voiced >= 3 ? [.audio(audio)] : []

        case .command(var audio, var voiced, var quiet):
            if voicedChunk { voiced += 1; quiet = 0 } else { quiet += 1 }
            audio.append(chunk)
            if audio.count > Self.maxUtteranceBytes {
                phase = .idle(audio: Data(), voiced: 0, quiet: 0)
                return []
            }
            guard quiet >= Self.commandQuietChunks else {
                phase = .command(audio: audio, voiced: voiced, quiet: quiet)
                return []
            }
            phase = .idle(audio: Data(), voiced: 0, quiet: 0)
            return voiced >= 3 ? [.audio(audio)] : []
        }
    }

    /// Resolve an in-flight wake check result from the worker process.
    public mutating func resolve(
        _ verdict: WakeVerdict,
        token: UInt64,
        now: TimeInterval,
        blocked: Bool
    ) -> [WakeAction] {
        guard !blocked,
              case .checking(let expected, let candidate, let quietSinceSpeech, let pending, let pVoiced, let pQuiet, let pSpeechOffset) = phase,
              expected == token else {
            return []
        }

        // Split (candidate tail + pending) cleanly into preRoll before pending speech and pending speech itself.
        let tailPreRoll: Data
        let pendingSpeech: Data
        if let speechOffset = pSpeechOffset {
            var beforeSpeech = Self.trimPreRoll(candidate)
            beforeSpeech.append(pending.prefix(speechOffset))
            tailPreRoll = Self.trimPreRoll(beforeSpeech)
            pendingSpeech = Data(pending.suffix(from: speechOffset))
        } else {
            var allQuiet = Self.trimPreRoll(candidate)
            allQuiet.append(pending)
            tailPreRoll = Self.trimPreRoll(allQuiet)
            pendingSpeech = Data()
        }

        switch verdict {
        case .noMatch:
            if pVoiced > 0 {
                // Keep any new utterance that started while we were checking the previous one.
                var carry = tailPreRoll
                carry.append(pendingSpeech)
                if carry.count > Self.maxUtteranceBytes {
                    phase = .idle(audio: Data(), voiced: 0, quiet: 0)
                    return []
                }
                phase = .idle(audio: carry, voiced: pVoiced, quiet: pQuiet)
            } else {
                phase = .idle(audio: tailPreRoll, voiced: 0, quiet: 0)
            }
            return []

        case .continuous(let splitOffset):
            let safeSplit = max(0, min(splitOffset & ~1, candidate.count & ~1))
            var cmdAudio = Data(count: Self.leadingSilenceBytes)
            cmdAudio.append(candidate.suffix(from: safeSplit))
            cmdAudio.append(pending)
            if cmdAudio.count > Self.maxUtteranceBytes {
                phase = .idle(audio: Data(), voiced: 0, quiet: 0)
                return []
            }
            let cmdVoiced = max(3, 3 + pVoiced)
            let cmdQuiet = pVoiced > 0 ? pQuiet : (quietSinceSpeech + pQuiet)
            if cmdQuiet >= Self.commandQuietChunks {
                phase = .idle(audio: Data(), voiced: 0, quiet: 0)
                return [.audio(cmdAudio)]
            }
            phase = .command(audio: cmdAudio, voiced: cmdVoiced, quiet: cmdQuiet)
            return []

        case .solo:
            if pVoiced >= 2 {
                // Follow-up command already began while the worker was checking.
                var cmdAudio = tailPreRoll
                cmdAudio.append(pendingSpeech)
                if pQuiet >= Self.commandQuietChunks {
                    phase = .idle(audio: Data(), voiced: 0, quiet: 0)
                    return [.audio(cmdAudio)]
                }
                phase = .command(audio: cmdAudio, voiced: pVoiced, quiet: pQuiet)
                return []
            }
            let elapsed = pending.count / Self.chunkBytes
            if pVoiced == 0 && elapsed >= Self.continuationGraceChunks {
                return enterStandaloneWake(now: now)
            }
            phase = .awaitingContinuation(
                preRoll: tailPreRoll,
                audio: pendingSpeech,
                voiced: pVoiced,
                quiet: pQuiet,
                elapsedChunks: elapsed
            )
            return []
        }
    }

    private mutating func enterStandaloneWake(now: TimeInterval) -> [WakeAction] {
        muteUntil = max(muteUntil, now + Self.wakeMuteSeconds)
        phase = .waitingCommand(
            deadline: now + Self.commandWindowSeconds,
            audio: Data(),
            voiced: 0,
            quiet: 0
        )
        return [.wake]
    }
}
