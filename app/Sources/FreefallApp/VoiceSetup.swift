import AVFoundation
import FreefallClient
import SwiftUI

struct VoiceSetup: View {
    @ObservedObject var state: AppState
    @Environment(\.dismiss) private var dismiss
    @ViewState private var testing = false
    @ViewState private var total = 0
    @ViewState private var hits = 0
    @ViewState private var words = ""
    @ViewState private var samples: [String] = []
    @ViewState private var trials: [String] = []
    @ViewState private var note = ""
    @ViewState private var expiration: Timer?
    @ViewState private var confirmDelete = false
    private var file: URL {
        BrainProcess.installURL.deletingLastPathComponent().appendingPathComponent("Private/voice.json")
    }
    private var hints: [String] {
        Array(words.components(separatedBy: CharacterSet(charactersIn: "、,\n"))
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty && $0.count < 40 }.prefix(8))
    }
    private var prompt: String {
        if samples.count < 5 { return "フリー" }
        if trials.isEmpty { return "フリー、\(hints.first ?? "メモ")を開いて" }
        return trials.count == 1 ? "フリー、この画面を閉じて" : "登録の準備ができました"
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 13) {
            HStack {
                Text("自分の声で「フリー」を登録").font(.title2.bold())
                Spacer()
                Button("閉じる") { finish(); dismiss() }
            }
            Text("音声の特徴と下の単語だけをこのMacに保存します。録音は残しません。本人認証には使えません。").font(.callout)
            TextField("よく使うアプリ名など、読点で区切って8語まで", text: $words)
                .textFieldStyle(.roundedBorder).disabled(state.training)
            if state.training && testing {
                Text("「フリー」といつもの声で呼んでください").font(.headline)
                Text("反応した回数　\(hits) / \(total) 発話").font(.title2)
                Text("画面が更新されてから次を話します。マイクが拾えなかった声は回数に含まれません。テスト中に操作は実行しません。").font(.callout)
                Button("テスト終了") { finish(); note = "テスト結果　\(hits) / \(total) 発話" }
            } else if state.training {
                ProgressView(value: Double(samples.count + trials.count), total: 7)
                Text(prompt).font(.title2.bold()).textSelection(.enabled)
                Text(samples.count < 5 ? "呼びかけ \(samples.count + 1) / 5　普段の声、短め、小さめなどで1回ずつ。表示が進んでから次を話してください。" : "例文は認識の確認用です。実際の操作は行いません。")
                if let text = trials.last { Text("聞き取り結果　\(text)").lineLimit(2) }
                HStack {
                    Button("やり直す") { finish(); begin() }

                    if samples.count == 5 {
                        Button("この内容で保存") { save() }.buttonStyle(.borderedProminent)
                    }
                }
            } else {
                Text("静かな場所で「フリー」を5回、そのあと例文を2つ読みます。例文は省略できます。開始後、モデルの準備に少し時間がかかります。")
                HStack {
                    Button("今の認識を試す") { begin(test: true) }
                        .disabled(!state.running || state.listening || state.current != nil)
                    Button("登録を始める") { begin() }.buttonStyle(.borderedProminent)
                        .disabled(!state.running || state.listening || state.current != nil)
                    if FileManager.default.fileExists(atPath: file.path) {
                        Button("声と単語の登録を削除", role: .destructive) { confirmDelete = true }
                    }
                }
            }
            Text(note).font(.callout).foregroundStyle(.secondary).lineLimit(3)
            if !state.training { StarterButton() }
            Spacer(minLength: 0)
        }
        .padding(24).frame(width: 510, height: 460)
        .onAppear {
            if let data = try? Data(contentsOf: file),
               let obj = try? JSONDecoder().decode([String:[String]].self, from: data) {
                words = obj["words", default: []].joined(separator: "、")
                note = "登録済みです。保存するまで以前の登録を使います。"
            }
        }
        .onDisappear { finish() }
        .confirmationDialog("登録した声の特徴と単語を削除しますか？", isPresented: $confirmDelete) {
            Button("削除", role: .destructive) {
                do {
                    try FileManager.default.removeItem(at: file)
                    words = ""
                    note = "登録を削除しました。"
                } catch { note = "削除できませんでした。" }
            }
        }
    }

    private func reset() {
        samples.removeAll()
        trials.removeAll()
        state.trainer?.trainingMode = 2
        note = "「フリー」と話してください"
    }
    private func begin(test: Bool = false) {
        testing = test
        total = 0
        hits = 0
        guard MicStreamer.permission == .authorized else {
            note = "システム設定でマイクを許可してから再度お試しください。"
            return
        }
        state.training = true
        state.wakeEnabled = false
        let listener = WakeListener()
        state.trainer = listener
        reset()
        listener.trainingWords = hints
        if test { listener.trainingMode = 4 }
        listener.onStatus = { [weak listener, weak state] value in
            guard let listener, let state, listener === state.trainer else { return }
            note = value == "待ち受け中" ? "もう一度お話しください" : value
        }
        listener.onFailure = { [weak listener, weak state] in
            guard let listener, let state, listener === state.trainer else { return }
            note = "登録用のマイクか認識処理を開始できませんでした。"
            finish()
        }
        listener.onSample = { [weak listener, weak state] result in
            guard let listener, let state, listener === state.trainer else { return }
            if testing {
                total += 1
                if result == "hit" { hits += 1 }
                note = result == "hit" ? "認識しました。次をどうぞ。" : "呼びかけに一致しませんでした。"
                return
            }
            if result.hasPrefix("sample:") && samples.count < 5 {
                samples.append(String(result.dropFirst(7)))
                if samples.count == 5 { listener.trainingMode = 3 }
                note = "受け取りました。次をどうぞ。"
            } else if result.hasPrefix("trial:") && samples.count == 5 && trials.count < 2 {
                trials.append(String(result.dropFirst(6)))
                note = trials.count == 2 ? "確認して保存してください。" : "次の例文をどうぞ。"
                if trials.count == 2 { listener.stop(); expiration?.invalidate() }
            } else { note = "うまく聞き取れませんでした。もう一度お願いします。" }
        }
        do { try listener.start() } catch { finish(); note = "マイクを開始できませんでした。"; return }
        expiration = Timer.scheduledTimer(withTimeInterval: 150, repeats: false) { _ in
            finish()
            note = "時間切れのため保存せずに終了しました。"
        }
    }
    private func finish() {
        expiration?.invalidate()
        expiration = nil
        state.trainer?.onSample = { _ in }
        state.trainer?.onStatus = { _ in }
        state.trainer?.onFailure = {}
        state.endTraining()
        samples.removeAll()
        trials.removeAll()
    }
    private func save() {
        guard samples.count == 5 else { return }
        do {
            try FileManager.default.createDirectory(at: file.deletingLastPathComponent(),
                withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            let data = try JSONEncoder().encode(["samples": samples, "words": hints])
            try data.write(to: file, options: .atomic)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
            finish()
            note = "このMacに登録しました。"
        } catch { note = "保存できませんでした。フォルダの権限を確認してください。" }
    }
}
