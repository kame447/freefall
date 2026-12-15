import Foundation
import FreefallClient
import FreefallCore

/// Match a local wake utterance, supporting both standalone wake ("フリー" -> "はい、どうぞ" ->
/// command) and continuous one-breath wake+command ("フリー、Slack閉じて").
/// Follow-up audio takes the same path as the push-to-talk shortcut.
final class WakeListener {
    private let mic = MicStreamer()
    private let worker = Process(), input = Pipe(), output = Pipe()
    private let workerQueue = DispatchQueue(label: "ai.freefall.wake.worker", qos: .userInitiated)
    private var machine = WakeStateMachine()
    var blocked: () -> Bool = { true }
    var onWake: () -> Void = {}
    var onAudio: (Data) -> Void = { _ in }
    var onFailure: () -> Void = {}

    func start() throws {
        guard let install = BrainProcess.readInstall(), let python = install.python, let root = install.root else {
            throw CocoaError(.fileNoSuchFile)
        }
        worker.executableURL = URL(fileURLWithPath: python)
        worker.currentDirectoryURL = URL(fileURLWithPath: root)
        worker.arguments = ["-I", "-u", "-m", "freefall.audio.wake", "--continuous"]
        worker.environment = ProcessInfo.processInfo.environment.filter { ["HOME","PATH","TMPDIR","LANG"].contains($0.key) }
        worker.standardInput = input
        worker.standardOutput = output
        worker.standardError = FileHandle.nullDevice
        worker.terminationHandler = { [weak self] _ in DispatchQueue.main.async { self?.onFailure() } }
        try worker.run()
        mic.onChunk = { [weak self] chunk in DispatchQueue.main.async { self?.consume(chunk) } }
        try mic.start()
    }

    func stop() {
        mic.onChunk = nil
        mic.stop()
        worker.terminationHandler = nil
        if worker.isRunning { worker.terminate() }
        machine.reset()
    }

    // MicStreamer supplies 40 ms chunks of mono, signed PCM16 at 24 kHz.
    private func consume(_ chunk: Data) {
        guard mic.running else { machine.reset(); return }
        let level = chunk.withUnsafeBytes { AudioLevel.rms(Array($0.bindMemory(to: Int16.self))) }
        let now = ProcessInfo.processInfo.systemUptime
        let actions = machine.consume(chunk, level: level, now: now, blocked: blocked())
        handle(actions)
    }

    private func handle(_ actions: [WakeAction]) {
        for action in actions {
            switch action {
            case .wake:
                onWake()
            case .audio(let data):
                onAudio(data)
            case .check(let candidate, let token):
                var size = UInt32(candidate.count).littleEndian
                let packet = withUnsafeBytes(of: &size) { Data($0) } + candidate
                let writer = input.fileHandleForWriting, reader = output.fileHandleForReading
                workerQueue.async { [weak self] in
                    do {
                        try writer.write(contentsOf: packet)
                        let reply = try Self.readExact(5, from: reader)
                        guard let verdict = WakeStateMachine.decodeResponse(reply) else {
                            throw CocoaError(.fileReadCorruptFile)
                        }
                        DispatchQueue.main.async {
                            guard let self, self.mic.running else { return }
                            let next = self.machine.resolve(
                                verdict,
                                token: token,
                                now: ProcessInfo.processInfo.systemUptime,
                                blocked: self.blocked()
                            )
                            self.handle(next)
                        }
                    } catch {
                        DispatchQueue.main.async { self?.onFailure() }
                    }
                }
            }
        }
    }

    private static func readExact(_ count: Int, from handle: FileHandle) throws -> Data {
        var buffer = Data(capacity: count)
        while buffer.count < count {
            guard let part = try handle.read(upToCount: count - buffer.count), !part.isEmpty else {
                throw CocoaError(.fileReadUnknown)
            }
            buffer.append(part)
        }
        return buffer
    }
}
