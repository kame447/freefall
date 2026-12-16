import Foundation
import FreefallClient

enum WakeProcess {
    static func make(_ mode: String, input: Pipe, output: Pipe) throws -> Process {
        guard let install = BrainProcess.readInstall(), let python = install.python, let root = install.root else {
            throw CocoaError(.fileNoSuchFile)
        }
        let worker = Process()
        worker.executableURL = URL(fileURLWithPath: python)
        worker.currentDirectoryURL = URL(fileURLWithPath: root)
        worker.arguments = ["-I", "-u", "-m", "freefall.audio.wake_stream", mode]
        worker.environment = ProcessInfo.processInfo.environment.filter { ["HOME","PATH","TMPDIR","LANG"].contains($0.key) }
        worker.standardInput = input
        worker.standardOutput = output
        worker.standardError = FileHandle.nullDevice
        return worker
    }
}

final class WakeListener {
    private let mic = MicStreamer()
    private var worker: Process?
    private let input = Pipe(), output = Pipe()
    private let queue = DispatchQueue(label: "freefall.wake.stream", qos: .userInitiated)
    private var generation = 0
    private var paused = false
    private var pending = 0
    var blocked: () -> Bool = { true }
    var greeting: () -> Bool = { false }
    var onWake: () -> Void = {}
    var onAudio: (Data) -> Void = { _ in }
    var onFailure: () -> Void = {}

    func start(deviceID: UInt32?) throws {
        let p = try WakeProcess.make("stream", input: input, output: output)
        worker = p
        p.terminationHandler = { [weak self] _ in DispatchQueue.main.async { self?.onFailure() } }
        try p.run()
        mic.onChunk = { [weak self] chunk in DispatchQueue.main.async { self?.consume(chunk) } }
        mic.deviceID = deviceID
        try mic.start()
    }

    func stop() {
        generation += 1
        mic.onChunk = nil
        mic.stop()
        worker?.terminationHandler = nil
        if worker?.isRunning == true { worker?.terminate() }
        worker = nil
    }

    func followUp() { control(70) }
    func cancelFollowUp() { control(82) }

    private func control(_ byte: UInt8) {
        generation += 1
        let writer = input.fileHandleForWriting
        queue.async { try? writer.write(contentsOf: Data([byte])) }
    }

    private func consume(_ chunk: Data) {
        guard mic.running, chunk.count == 1920 else { return }
        if blocked() || pending >= 30 {
            if !paused { cancelFollowUp(); paused = true }
            return
        }
        if greeting() { return }
        paused = false
        let token = generation
        let writer = input.fileHandleForWriting, reader = output.fileHandleForReading
        pending += 1
        queue.async { [weak self] in
            do {
                try writer.write(contentsOf: Data([65]) + chunk)
                let header = try Self.readExact(4, from: reader)
                let n = header.withUnsafeBytes { Int(UInt32(littleEndian: $0.loadUnaligned(as: UInt32.self))) }
                guard n <= 16 * 48000 else { throw CocoaError(.fileReadCorruptFile) }
                let data = n > 1 ? try Self.readExact(n, from: reader) : Data()
                DispatchQueue.main.async {
                    guard let self else { return }
                    self.pending -= 1
                    guard self.mic.running, self.generation == token, !self.blocked() else { return }
                    if n == 1 { self.onWake() }
                    if n > 1 { self.onAudio(data) }
                }
            } catch {
                DispatchQueue.main.async { self?.onFailure() }
            }
        }
    }

    private static func readExact(_ count: Int, from handle: FileHandle) throws -> Data {
        var buffer = Data()
        while buffer.count < count {
            guard let part = try handle.read(upToCount: count - buffer.count), !part.isEmpty else {
                throw CocoaError(.fileReadUnknown)
            }
            buffer.append(part)
        }
        return buffer
    }
}
