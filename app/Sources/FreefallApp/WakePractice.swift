import AVFoundation
import FreefallClient
import SwiftUI

private struct WakeResult: Decodable {
    let count: Int
    let kind: String?
    let offset: Int?
}

private final class PracticeRecorder: ObservableObject {
    @Published var count = 0
    @Published var recording = false
    @Published var working = false
    @Published var note = ""
    @Published var preview = Data()
    private let mic = MicStreamer()
    private var recordingID = UUID()
    private var audio = Data()
    private var mode = ""
    private var player: AVAudioPlayer?

    func begin(_ action: String, device: UInt32?) {
        guard !working, !recording else { return }
        player?.stop()
        preview = Data()
        mode = action
        audio = Data()
        recordingID = UUID()
        let id = recordingID
        let limit = action == "word" ? 50 : 175
        mic.deviceID = device
        mic.onChunk = { [weak self] chunk in
            DispatchQueue.main.async {
                guard let self, self.recordingID == id, self.recording else { return }
                self.audio.append(chunk)
                if self.audio.count >= limit * 1920 { self.finish() }
            }
        }
        do {
            try mic.start()
            recording = true
            note = action == "word" ? "「フリー」と一度だけ話してください。" : "呼びかけから指示まで続けて話してください。"
        } catch { note = "マイクの許可と入力先を確認してください。" }
    }

    func finish() {
        guard recording else { return }
        recording = false
        mic.onChunk = nil
        mic.stop()
        run(mode, pcm: audio)
        audio.removeAll()
    }

    func close() {
        recordingID = UUID()
        recording = false
        mic.onChunk = nil
        mic.stop()
        player?.stop()
        audio = Data()
        preview = Data()
    }

    func listen() {
        var wav = Data("RIFF".utf8)
        func add<T: FixedWidthInteger>(_ value: T) {
            var little = value.littleEndian
            withUnsafeBytes(of: &little) { wav.append(contentsOf: $0) }
        }
        add(UInt32(36 + preview.count))
        wav.append(Data("WAVEfmt ".utf8))
        add(UInt32(16)); add(UInt16(1)); add(UInt16(1))
        add(UInt32(24000)); add(UInt32(48000)); add(UInt16(2)); add(UInt16(16))
        wav.append(Data("data".utf8))
        add(UInt32(preview.count))
        wav.append(preview)
        player = try? AVAudioPlayer(data: wav)
        if player?.play() != true { note = "再生できませんでした。" }
    }

    func run(_ action: String, pcm: Data = Data()) {
        guard !working else { return }
        working = true
        preview = Data()
        let id = recordingID
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let result = try? Self.process(action, pcm)
            DispatchQueue.main.async {
                guard let self, self.recordingID == id else { return }
                self.working = false
                guard let result else { self.note = "音声の見本と設定を確認してください。"; return }
                self.count = result.count
                if let start = result.offset, start >= 0, start < pcm.count {
                    self.preview = Data(pcm.dropFirst(start))
                }
                switch result.kind {
                case "solo": self.note = "「フリー」を検出しました。操作するときは続けて指示を話してください。"
                case "command": self.note = "呼びかけと指示を検出しました。指示の出だしを確認できます。"
                case "none": self.note = "呼びかけを検出できませんでした。"
                case "full": self.note = "登録上限です。不要な見本を削除してください。"
                case "retry": self.note = "「フリー」の範囲が不明瞭なため保存しませんでした。もう一度お試しください。"
                case "saved": self.note = self.count == 0 ? "標準の見本だけに戻しました。" : "登録した見本を更新しました。"
                default: self.note = ""
                }
            }
        }
    }

    private static func process(_ action: String, _ data: Data) throws -> WakeResult {
        let input = Pipe(), output = Pipe()
        let p = try WakeProcess.make(action, input: input, output: output)
        try p.run()
        defer { if p.isRunning { p.terminate() } }
        try input.fileHandleForWriting.write(contentsOf: data)
        try input.fileHandleForWriting.close()
        let reply = output.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        return try JSONDecoder().decode(WakeResult.self, from: reply)
    }
}

struct WakePractice: View {
    @ObservedObject var state: AppState
    @StateObject private var recorder = PracticeRecorder()
    @ViewState private var confirmClear = false
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("「フリー」の登録と練習").font(.title2.bold())
            Text("練習中は画面共有と操作を休止します。Macに残るのは声の特徴だけです。")
            GroupBox {
                VStack(alignment: .leading, spacing: 10) {
                    Text("普段の声、短め、小声など、言い方を変えて追加できます。")
                    Button("「フリー」だけを追加") { record("word") }
                    Divider()
                    Text("例文（任意）").font(.headline)
                    Text("「フリー次のタブを開いて」\n「フリー少し下にスクロールして」")
                    Text("間を空けずに読みます。登録するのは呼びかけ部分だけです。")
                    HStack {
                        Button("例文から追加") { record("phrase") }
                        Button("保存せずに試す") { record("test") }
                    }
                }.frame(maxWidth: .infinity, alignment: .leading).padding(6)
            }.disabled(recorder.recording || recorder.working)
            if recorder.recording { Button("録音を終える") { recorder.finish() }.keyboardShortcut(.defaultAction) }
            if recorder.working { ProgressView().controlSize(.small) }
            Text(recorder.note).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if !recorder.preview.isEmpty { Button("指示だけ聞く") { recorder.listen() } }
            HStack {
                Text("自分の見本  \(recorder.count) / 32")
                Spacer()
                Menu("個別に削除") {
                    ForEach(0..<recorder.count, id: \.self) { i in
                        Button("見本 \(i + 1)") { recorder.run("remove-\(i)") }
                    }
                }
                .fixedSize()
                Button("すべて削除", role: .destructive) { confirmClear = true }
            }.disabled(recorder.count == 0 || recorder.working || recorder.recording)
            HStack { Spacer(); Button("閉じる") { dismiss() }.disabled(recorder.working) }
        }
        .padding(22).frame(width: 500)
        .confirmationDialog("自分の見本をすべて削除しますか？", isPresented: $confirmClear) {
            Button("削除", role: .destructive) { recorder.run("clear") }
        }
        .onAppear { recorder.run("list") }
        .onDisappear { recorder.close() }
    }

    private func record(_ action: String) {
        guard MicStreamer.permission == .authorized else {
            AVCaptureDevice.requestAccess(for: .audio) { ok in
                DispatchQueue.main.async { recorder.note = ok ? "許可されました。もう一度ボタンを押してください。" : "システム設定でマイクを許可してください。" }
            }
            return
        }
        recorder.begin(action, device: state.practiceMicrophone)
    }
}
