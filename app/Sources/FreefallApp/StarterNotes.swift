import AppKit
import FreefallClient
import SwiftUI

struct StarterButton: View {
    @ViewState private var show = false
    var body: some View {
        Button("ChatGPTなどで初期メモを作る") { show = true }
            .sheet(isPresented: $show) { StarterNotes() }
    }
}

struct StarterNotes: View {
    @Environment(\.dismiss) private var dismiss
    @ViewState private var draft = ""
    @ViewState private var status = ""
    private let prompt = """
    Mac用の音声アシスタント Freefall の初期メモを一緒に作ってください。
    私がよく使うアプリ、繰り返す作業、普段の言い方を、まず具体例を添えて3問以内で聞いてください。
    例は文章の推敲、選択範囲の要約、翻訳、調べ物、コードレビュー、議事録整理。
    回答後、よく使う依頼文や操作手順を3〜8件に絞ってください。これは呼び名で手順を引く辞書で、自動実行されません。
    出力は1行ずつ「- 呼び名 → 手順や依頼文」のみ。見出し・コード枠は不要。呼び名は固有で短く、本文は140文字以内。
    例「- 要約の頼み方 → 次の文章を結論・根拠・次の行動の3点で要約してください。」
    実名、メールアドレス、認証情報、URL、コマンド、送信や削除の指示を含めないでください。
    """
    private var file: URL {
        BrainProcess.installURL.deletingLastPathComponent().appendingPathComponent("Memory/Starter.md")
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("よく使う依頼をメモにする").font(.title2.bold())
            Text("① 依頼文をコピーして好きなAIに貼り、質問に答えてください。コピーするのは定型文だけです。個人情報は入力しないでください。")
            Button("AIへの依頼文をコピー") {
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(prompt, forType: .string)
                status = "コピーしました。"
            }
            Text("② 返答を下に貼って確認します。直接編集もできます。")
            TextEditor(text: $draft).font(.body).frame(minHeight: 135)
                .overlay(RoundedRectangle(cornerRadius: 5).stroke(.secondary.opacity(0.4)))
            Text("③ 保存後、「フリー」の返事を待って「要約の頼み方を教えて」などと話します。内容を表示するだけで、操作を実行したり他のAIに送ったりしません。").font(.callout)
            Text(status).font(.caption)
            HStack {
                Button("閉じる") { dismiss() }
                Spacer()
                Button("初期メモを保存") { save() }.buttonStyle(.borderedProminent)
            }
        }
        .padding(24).frame(width: 540, height: 480)
        .onAppear {
            draft = (try? String(contentsOf: file, encoding: .utf8)) ??
                "- 要約の頼み方 → 結論と根拠を3行で要約してください。\n- 推敲の頼み方 → 意味と口調を保ち、短く読みやすくしてください。"
        }
    }
    private func save() {
        let lines = draft.split(whereSeparator: \.isNewline).map { String($0).trimmingCharacters(in: .whitespaces) }
        guard lines.count <= 30, draft.utf8.count <= 16000, lines.allSatisfy({ line in
            let parts = line.components(separatedBy: " → ")
            return line.hasPrefix("- ") && parts.count == 2 && (4...34).contains(parts[0].count)
                && (1...160).contains(parts[1].count)
        }) else { status = "「- 呼び名 → 本文」の形式で30行以内にしてください。"; return }
        do {
            try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            try lines.joined(separator: "\n").write(to: file, atomically: true, encoding: .utf8)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
            status = "このMacに \(lines.count) 件保存しました。"
        } catch { status = "保存できませんでした。" }
    }
}
