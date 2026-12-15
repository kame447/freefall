import FreefallClient
import FreefallCore
import SwiftUI

/// One page per permission, then pick a model, a dry run, and "音声入力を試す".
/// 540 x 470, hidden title bar.
struct OnboardingView: View {
    enum Page: Int, CaseIterable { case microphone, screen, accessibility, model, tryIt, sayHi }

    @ObservedObject var state: AppState
    @StateObject var perms = PermissionsModel()
    @ViewState var page: Page = .microphone
    @ViewState var replied = false
    @ViewState var personalize = false
    var finish: () -> Void = {}

    /// `page` and `replied` set the initial values of the matching @State, so the
    /// screenshot mode (`--shot onboarding*`) can open a specific onboarding page.
    init(state: AppState, page: Page = .microphone, replied: Bool = false, finish: @escaping () -> Void = {}) {
        self.state = state
        _page = State(initialValue: page)
        _replied = State(initialValue: replied)
        self.finish = finish
    }

    var body: some View {
        VStack(spacing: 0) {
            art.frame(height: page == .sayHi ? 192 : page == .model ? 160 : 200).clipped()
            VStack(alignment: .leading, spacing: 0) {
                progress.padding(.bottom, 14)
                content
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 32)
            .padding(.top, 18)
            .padding(.bottom, 22)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .frame(width: 540, height: 470)
        .background(P.surface)
        .ignoresSafeArea()
        .animation(Theme.Motion.soft, value: page)
        .sheet(isPresented: $personalize) { VoiceSetup(state: state) }
        .onAppear { perms.poll() }
        .onDisappear { perms.stopPolling() }
        .task(id: grantedPage) {
            guard let page = grantedPage else { return }
            let shouldAdvance = await PermissionAdvance.afterDelay(from: page, delay: {
                try await Task.sleep(for: .milliseconds(600))
            }, current: { grantedPage })
            if shouldAdvance { next() }
        }
    }

    var granted: Bool {
        switch page {
        case .microphone: return perms.microphone
        case .screen: return perms.screen
        case .accessibility: return perms.accessibility
        case .model, .tryIt, .sayHi: return false
        }
    }

    var grantedPage: Page? { granted ? page : nil }

    func next() {
        if let n = Page(rawValue: page.rawValue + 1) { page = n }
    }

    var progress: some View {
        HStack(spacing: 10) {
            HStack(spacing: 4) {
                ForEach(Page.allCases, id: \.self) { p in
                    Capsule()
                        .fill(p == page ? P.canopy : p.rawValue < page.rawValue ? P.canopy.opacity(0.5) : P.hairlineStrong)
                        .frame(width: 16, height: 3)
                }
            }
            Text("Step \(page.rawValue + 1) of \(Page.allCases.count)").font(T.caption).foregroundStyle(P.ink3)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Step \(page.rawValue + 1) of \(Page.allCases.count)")
    }

    struct Copy { let title, body, pane, waiting: String }
    var copy: Copy {
        switch page {
        case .microphone:
            return Copy(title: "声で指示する", body: "⌥⇧Space の長押しかマイクボタンで録音します。音声は Mac 上で文字に変換します。文字入力だけでも使えます。",
                        pane: "Privacy_Microphone", waiting: "マイクの許可待ち")
        case .screen:
            return Copy(title: "画面の文字を読み取る", body: "画面は Mac で読み取ります。指示を出すと、画面の文字と位置も設定した推論先 に送られます。機密情報は先に閉じてください。",
                        pane: "Privacy_ScreenCapture", waiting: "画面収録の許可待ち")
        case .accessibility:
            return Copy(title: "操作を許可する", body: "実際のクリックや入力に使います。最初は操作を実行しない Dry Run です。Esc を 2 回押すと停止します。",
                        pane: "Privacy_Accessibility", waiting: "アクセシビリティの許可待ち")
        case .model:
            return Copy(title: "推論サーバー に接続", body: "SSH で private_ssh に接続します。API キーは不要です。初回はモデルの起動に数十秒かかる場合があります。",
                        pane: "", waiting: "")
        case .tryIt:
            return Copy(title: "操作のプレビュー", body: "画面にあるボタンの説明をモデルに頼みます。実際のクリックは行いません。",
                        pane: "", waiting: "")
        case .sayHi:
            return Copy(title: "音声入力を試す", body: "開始後は毎回マイク待ち受け・画面読み取り・Driveが有効になり、実際に操作します。Escを2回で停止。", pane: "", waiting: "")
        }
    }

    @ViewBuilder var content: some View {
        let c = copy
        Text(c.title).font(T.display).tracking(-0.4).foregroundStyle(P.ink).padding(.bottom, 8)
        Text(c.body).font(T.body).foregroundStyle(P.ink2).lineLimit(2).fixedSize(horizontal: false, vertical: true)
            .padding(.bottom, page == .model ? 12 : 18)
        if page == .model {
            modelPicker
        } else if page == .tryIt {
            tryIt
        } else if page == .sayHi {
            HStack(spacing: 8) {
                keycap("option", "⌥", lit: state.listening)
                Text("+").font(T.body).foregroundStyle(P.ink3)
                keycap("shift", "⇧", lit: state.listening)
                Text("+").font(T.body).foregroundStyle(P.ink3)
                keycap(nil, "space", lit: state.listening, wide: true)
            }
            .padding(.bottom, 16)
            HStack(spacing: 10) {
                Button("声とよく使う言葉を登録") { personalize = true }
                    .buttonStyle(SecondaryButton())
                Button("Driveで使い始める") {
                    state.driveConsent = true
                    state.onboarded = true
                    finish()
                }
                .buttonStyle(PrimaryButton())

            }
        } else {
            HStack(spacing: 10) {
                Button("システム設定を開く") { PermissionsModel.open(c.pane) }.buttonStyle(PrimaryButton())
                Button("あとで") { next() }.buttonStyle(SecondaryButton())
            }
            .padding(.bottom, 14)
            HStack(spacing: 6) {
                if granted {
                    Image(systemName: "checkmark.circle.fill").foregroundStyle(P.landed).font(.system(size: 12))
                    Text("Done").font(T.callout).foregroundStyle(P.ink2)
                } else {
                    ProgressView().controlSize(.mini)
                    Text(c.waiting).font(T.callout).foregroundStyle(P.ink2)
                }
            }
        }
    }

    // MARK: - 推論サーバー に接続

    @ViewBuilder var modelPicker: some View {
        Text("Mac  ·  Vision / Qwen3-ASR     →     private_ssh  ·  configured")
            .font(T.callout).foregroundStyle(P.ink2).padding(.bottom, 16)
        Button("続ける") { next() }.buttonStyle(PrimaryButton())
    }

    @ViewBuilder var tryIt: some View {
        HStack(spacing: 6) {
            switch state.demo {
            case .idle:
                Image(systemName: "eye").foregroundStyle(P.ink3).font(.system(size: 12))
                Text("Model: \(state.providerSpec)").font(T.callout).foregroundStyle(P.ink2).lineLimit(1)
            case .running:
                ProgressView().controlSize(.mini)
                Text(state.brainNote ?? (state.status == .connected ? "画面を確認しています" : "接続中"))
                    .font(T.callout).foregroundStyle(P.ink2).lineLimit(1)
            case .done(let n, let said):
                Image(systemName: "checkmark.circle.fill").foregroundStyle(P.landed).font(.system(size: 12))
                Text((said.isEmpty ? "" : "\u{201C}\(said)\u{201D}\n") + "\(n) ステップを計画しました。クリックや入力はしていません。")
                    .font(T.callout).foregroundStyle(P.ink2).lineLimit(3)
            case .failed(let why):
                Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(P.cutaway).font(.system(size: 12))
                Text(why).font(T.callout).foregroundStyle(P.ink2).lineLimit(2).textSelection(.enabled)
            }
        }
        .frame(minHeight: 34, alignment: .topLeading)
        .padding(.bottom, 12)
        HStack(spacing: 10) {
            if case .done = state.demo {
                Button("続ける") { next() }.buttonStyle(PrimaryButton())
                Button("再試行") { state.runDemo() }.buttonStyle(SecondaryButton())
            } else {
                Button("操作をプレビュー") { state.runDemo() }.buttonStyle(PrimaryButton())
                    .disabled(state.demo == .running)
                Button("スキップ") { next() }.buttonStyle(SecondaryButton())
            }
        }
    }

    func keycap(_ small: String?, _ main: String, lit: Bool, wide: Bool = false) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            if let small { Text(small).font(.system(size: 8)).foregroundStyle(P.ink3) }
            Text(main).font(.system(size: wide ? 13 : 15, weight: .medium)).foregroundStyle(P.ink)
        }
        .padding(.horizontal, 8)
        .frame(width: wide ? 96 : 50, height: 34, alignment: wide ? .leading : .center)
        .background(RoundedRectangle(cornerRadius: Theme.Radius.keycap).fill(P.surface))
        .overlay(RoundedRectangle(cornerRadius: Theme.Radius.keycap).stroke(lit ? P.canopy : P.hairlineStrong, lineWidth: lit ? 1.5 : 1))
    }

    // MARK: - Art

    struct Chip { let name: String; let x: CGFloat; let y: CGFloat }
    static let chips = [Chip(name: "Vision", x: -102, y: -24), Chip(name: "Qwen3-ASR", x: 102, y: -24),
                        Chip(name: "private_ssh", x: 0, y: -24)]

    func providerChip(_ name: String, x: CGFloat, y: CGFloat) -> some View {
        let on = name == state.provider
        return Text(name).font(.system(size: 12, weight: .semibold)).foregroundStyle(Color.black.opacity(0.75))
            .padding(.horizontal, 12).frame(height: 28)
            .background(Capsule().fill(Color.white.opacity(on ? 1 : 0.7)))
            .overlay(Capsule().stroke(on ? P.canopy : Color.clear, lineWidth: 2))
            .offset(x: x, y: y)
    }

    @ViewBuilder var art: some View {
        ZStack {
            Theme.Gradient.altitude
            switch page {
            case .microphone:
                ZStack {
                    ForEach(0..<3) { i in
                        Circle().stroke(P.canopy.opacity(0.35 - Double(i) * 0.1), lineWidth: 2)
                            .frame(width: 70 + CGFloat(i) * 34, height: 70 + CGFloat(i) * 34)
                    }
                    BuddyView(state: .listening, micLevel: 0.5).scaleEffect(2.2)
                }
            case .screen:
                ZStack {
                    RoundedRectangle(cornerRadius: 8).fill(.white.opacity(0.85))
                        .frame(width: 180, height: 110)
                        .overlay(VStack(alignment: .leading, spacing: 7) {
                            ForEach(0..<4) { i in Capsule().fill(Color.black.opacity(0.12)).frame(width: CGFloat([120, 140, 90, 130][i]), height: 5) }
                        }.padding(.top, 14), alignment: .top)
                        .shadow(color: .black.opacity(0.15), radius: 10, y: 6)
                    CornerBrackets().stroke(P.canopy, lineWidth: 2).frame(width: 206, height: 136)
                    BuddyView(state: .idle).scaleEffect(1.6).offset(x: 94, y: 52)
                }
            case .accessibility:
                ZStack {
                    Text("Search").font(.system(size: 13, weight: .semibold)).foregroundStyle(.black.opacity(0.8))
                        .padding(.horizontal, 14).frame(height: 30)
                        .background(RoundedRectangle(cornerRadius: 8).fill(.white))
                        .shadow(color: .black.opacity(0.12), radius: 6, y: 3)
                    Circle().stroke(P.canopy, lineWidth: 2).frame(width: 40, height: 40).offset(x: 34, y: 14).opacity(0.6)
                    BuddyView(state: .working).scaleEffect(1.6).offset(x: 34 + 13 * 1.6 - 4, y: 14 + 13 * 1.6 - 4)
                }
            case .model:
                ZStack {
                    ForEach(Self.chips, id: \.name) { chip in providerChip(chip.name, x: chip.x, y: chip.y) }
                    BuddyView(state: .thinking).scaleEffect(1.8).offset(y: 50)
                }
            case .tryIt:
                ZStack {
                    RoundedRectangle(cornerRadius: 8).fill(.white.opacity(0.85))
                        .frame(width: 200, height: 120)
                        .shadow(color: .black.opacity(0.15), radius: 10, y: 6)
                    Circle().stroke(P.canopy, style: StrokeStyle(lineWidth: 2, dash: [4, 3])).frame(width: 40, height: 40)
                        .offset(x: 40, y: 10)
                    Text("DRY RUN").font(.system(size: 10, weight: .bold)).tracking(1).foregroundStyle(P.canopy)
                        .offset(x: -54, y: -42)
                    BuddyView(state: .working).scaleEffect(1.6).offset(x: 40 + 18, y: 10 + 18)
                }
            case .sayHi:
                ZStack {
                    ForEach(0..<2) { i in
                        Circle().stroke(P.canopy.opacity(0.3 - Double(i) * 0.12), lineWidth: 2)
                            .frame(width: 96 + CGFloat(i) * 40, height: 96 + CGFloat(i) * 40)
                    }
                    BuddyView(state: .listening, micLevel: 0.4).scaleEffect(2.4)
                    if replied {
                        Text("Hi. I'm here when you need me.")
                            .font(T.bubble).foregroundStyle(P.ink)
                            .padding(.vertical, 9).padding(.horizontal, 12)
                            .floatingSurface(Capsule(), material: .regularMaterial)
                            .fixedSize()
                            .offset(x: 150, y: -6)
                    }
                }
            }
        }
        .environment(\.colorScheme, .light)
        .accessibilityHidden(true)
    }
}

struct CornerBrackets: Shape {
    func path(in r: CGRect) -> Path {
        var p = Path()
        let l: CGFloat = 16
        for (c, dx, dy) in [(CGPoint(x: r.minX, y: r.minY), 1.0, 1.0), (CGPoint(x: r.maxX, y: r.minY), -1.0, 1.0),
                            (CGPoint(x: r.minX, y: r.maxY), 1.0, -1.0), (CGPoint(x: r.maxX, y: r.maxY), -1.0, -1.0)]
        {
            p.move(to: CGPoint(x: c.x + l * dx, y: c.y))
            p.addLine(to: c)
            p.addLine(to: CGPoint(x: c.x, y: c.y + l * dy))
        }
        return p
    }
}
