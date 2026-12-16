import Foundation
import FreefallClient

/// Match only a wake utterance locally. After the acknowledgement, the next
/// utterance takes the same audio path as the push-to-talk shortcut.
final class WakeListener {
    private let mic = MicStreamer()
    private let worker = Process(), input = Pipe(), output = Pipe()
    private var levels = [Double]()
    private var audio = Data()
    private var voiced = 0, quiet = 0
    private var busy = false
    private var deadline: TimeInterval = 0
    var blocked: () -> Bool = { true }
    var onWake: () -> Void = {}
    var onAudio: (Data) -> Void = { _ in }
    var onFailure: () -> Void = {}

    func start(deviceID: UInt32?) throws {
        guard let install = BrainProcess.readInstall(), let python = install.python, let root = install.root else {
            throw CocoaError(.fileNoSuchFile)
        }
        worker.executableURL = URL(fileURLWithPath: python)
        worker.currentDirectoryURL = URL(fileURLWithPath: root)
        worker.arguments = ["-I", "-u", "-m", "freefall.audio.wake"]
        worker.environment = ProcessInfo.processInfo.environment.filter { ["HOME","PATH","TMPDIR","LANG"].contains($0.key) }
        worker.standardInput = input
        worker.standardOutput = output
        worker.standardError = FileHandle.nullDevice
        worker.terminationHandler = { [weak self] _ in DispatchQueue.main.async { self?.onFailure() } }
        try worker.run()
        mic.onChunk = { [weak self] chunk in DispatchQueue.main.async { self?.consume(chunk) } }
        mic.deviceID = deviceID
        try mic.start()
    }

    func stop() {
        mic.onChunk = nil
        mic.stop()
        worker.terminationHandler = nil
        if worker.isRunning { worker.terminate() }
        clear()
    }

    private func clear() {
        audio.removeAll(keepingCapacity: true)
        voiced = 0
        quiet = 0
    }

    // MicStreamer supplies 40 ms chunks of mono, signed PCM16 at 24 kHz.
    private func consume(_ chunk: Data) {
        guard mic.running, !busy, !blocked() else { clear(); return }
        let now = ProcessInfo.processInfo.systemUptime
        if deadline > 0 && now > deadline && voiced == 0 { deadline = 0; clear() }
        let command = deadline > 0
        let level = chunk.withUnsafeBytes { AudioLevel.rms(Array($0.bindMemory(to: Int16.self))) }
        levels.append(level)
        if levels.count > 100 { levels.removeFirst() }
        let floor = levels.count < 25 ? 0.001 : levels.sorted()[levels.count / 6]
        if level > max(0.00145, floor * 2.1) { voiced += 1; quiet = 0 }
        else { quiet += 1 }
        audio.append(chunk)
        if voiced == 0 {
            if audio.count > 11520 { audio.removeFirst(audio.count - 11520) }
            return
        }
        if audio.count > 48000 * (command ? 16 : 3) { deadline = 0; clear(); return }
        guard quiet >= (command ? 14 : 6) else { return }
        defer { clear() }
        guard voiced >= (command ? 3 : 2) else { return }
        deadline = 0
        if command { onAudio(audio); return }

        var size = UInt32(audio.count).littleEndian
        let packet = withUnsafeBytes(of: &size) { Data($0) } + audio
        let writer = input.fileHandleForWriting, reader = output.fileHandleForReading
        busy = true
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            do {
                try writer.write(contentsOf: packet)
                guard let answer = try reader.read(upToCount: 1), !answer.isEmpty else {
                    throw CocoaError(.fileReadUnknown)
                }
                DispatchQueue.main.async {
                    guard let self else { return }
                    self.busy = false
                    guard self.mic.running, !self.blocked(), answer.first == 49 else { return }
                    self.deadline = ProcessInfo.processInfo.systemUptime + 9
                    self.onWake()
                }
            } catch { DispatchQueue.main.async { self?.onFailure() } }
        }
    }
}
