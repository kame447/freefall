import Foundation
import FreefallClient

// MicStreamer emits 40 ms PCM chunks. Only completed utterances reach local Qwen3-ASR.
final class WakeListener {
    private let mic = MicStreamer()
    private let worker = Process()
    private let input = Pipe(), output = Pipe()
    private var audio = Data()
    private var voiced = 0, quiet = 0
    private var busy = false, overflow = false
    private var deadline: TimeInterval = 0
    var blocked: () -> Bool = { false }
    var onStatus: (String) -> Void = { _ in }
    private var levels: [Double] = []
    var driveAllowed: () -> Bool = { false }
    var onWake: () -> Void = {}
    var onCommand: (String) -> Void = { _ in }
    var onStandbyLaunch: (String) -> Void = { _ in }
    var onFailure: () -> Void = {}

    var trainingMode: UInt8 = 0
    var trainingWords: [String] = []
    var onSample: (String) -> Void = { _ in }

    func start() throws {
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
        worker.terminationHandler = { [weak self] _ in
            DispatchQueue.main.async { self?.onFailure() }
        }
        try worker.run()
        mic.onChunk = { [weak self] chunk in
            DispatchQueue.main.async { self?.consume(chunk) }
        }
        try mic.start()
    }

    func stop() {
        mic.onChunk = nil
        mic.stop()
        worker.terminationHandler = nil
        if worker.isRunning { worker.terminate() }
        deadline = 0
        clear()
    }

    private func clear() {
        audio.removeAll()
        voiced = 0
        quiet = 0
        overflow = false
    }

    private func consume(_ chunk: Data) {
        guard mic.running, !busy, !blocked() else { clear(); return }
        let now = ProcessInfo.processInfo.systemUptime
        if deadline > 0 && now > deadline && voiced == 0 { deadline = 0; clear() }
        let command = deadline > 0
        let level = chunk.withUnsafeBytes { AudioLevel.rms(Array($0.bindMemory(to: Int16.self))) }
        // Estimate the room floor even when the whole room is above the old threshold.
        levels.append(level)
        if levels.count > 100 { levels.removeFirst() }
        let floor = levels.count < 25 ? 0.001 : levels.sorted()[levels.count / 6]
        if level > max(0.00145, floor * 2.1) {
            if voiced == 0 { onStatus("音声を検出") }
            voiced += 1
            quiet = 0
        } else {
            quiet += 1
        }
        if !overflow { audio.append(chunk) }
        if voiced == 0 {
            if audio.count > 11520 { audio.removeFirst(audio.count - 11520) }
            return
        }
        if audio.count > 48000 * (command ? 16 : 4) { overflow = true }
        if overflow {
            deadline = 0
            clear()
            onStatus("音が続いています。少し間を空けてください")
            return
        }
        guard quiet >= (command ? 13 : 6) else { return }
        defer { clear() }
        guard voiced >= (command ? 3 : 2) else {
            onStatus("待ち受け中")
            return
        }
        deadline = 0
        onStatus("認識中…")
        busy = true
        let allowOpen = driveAllowed()
        var packet = Data([trainingMode != 0 ? trainingMode : (command ? 1 : 0)])
        var payload = audio
        if trainingMode == 3, let data = try? JSONEncoder().encode(trainingWords), data.count <= 4096 {
            var length = UInt16(data.count).littleEndian
            payload = withUnsafeBytes(of: &length) { Data($0) } + data + audio
        }
        var size = UInt32(payload.count).littleEndian
        withUnsafeBytes(of: &size) { packet.append(contentsOf: $0) }
        packet.append(payload)
        let message = packet
        let writer = input.fileHandleForWriting, reader = output.fileHandleForReading
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            do {
                try writer.write(contentsOf: message)
                var bytes = Data()
                while bytes.count < 8192 {
                    guard let next = try reader.read(upToCount: 1), !next.isEmpty else { throw CocoaError(.fileReadUnknown) }
                    if next[0] == 10 { break }
                    bytes.append(next)
                }
                let reply = try JSONDecoder().decode(String.self, from: bytes)
                DispatchQueue.main.async {
                    guard let self else { return }
                    self.busy = false
                    guard self.mic.running, !self.blocked() else { return }
                    if self.trainingMode != 0 {
                        self.onSample(reply)
                        return
                    }
                    self.onStatus("待ち受け中")
                    switch WakeReplyRoute.decide(reply, armed: command, driveWasAllowed: allowOpen,
                                                      driveIsAllowed: self.driveAllowed()) {
                    case .ignore:
                        break
                    case .driveRequired:
                        self.onStatus("初期設定を完了してください")
                    case .launch(let text):
                        self.onStandbyLaunch(text)
                    case .command(let text):
                        self.onCommand(text)
                    case .listen:
                        self.deadline = ProcessInfo.processInfo.systemUptime + 9
                        self.onStatus("指示をどうぞ")
                        self.onWake()
                    }
                }
            } catch { DispatchQueue.main.async { self?.onFailure() } }
        }
    }
}
