import AppKit
import AVFoundation
import Combine
import FreefallClient
import FreefallCore
import Security

/// One executed line and its six clocks (ms), for the popover and History.
struct Step: Identifiable, Codable, Equatable {
    enum Status: String, Codable { case done, active, waiting, todo, failed }
    var id: String  // cmd_id
    var line: String
    var text: String  // plain words: "Typed \"Jev\""
    var status: Status
    var ok = true
    var via = ""
    var see: Double?, send: Double?, think: Double?, act: Double?, app: Double?, check: Double?
    var waitedMs: Double?  // confirmation wait inside Act
    var totalMs: Double { [see, send, think, act, app, check].compactMap { $0 }.reduce(0, +) }
}

struct TaskRecord: Identifiable, Codable, Equatable {
    var id: String
    var title: String
    var state: String  // active | queued | done | stopped
    var started: Date
    var ended: Date?
    var mode: String
    var notes: [String] = []
    var steps: [Step] = []
    var duration: Double { (ended ?? Date()).timeIntervalSince(started) }
    var landed: Bool { state == "done" }
}

enum ConnectionStatus: Equatable { case off, connecting, connected, unreachable(String) }

/// App-wide state. Settings persist in UserDefaults, history in Application
/// Support. The lab build does not use cloud API keys.
final class AppState: ObservableObject {
    static let shared = AppState()

    @Published var mode: InputMode
    @Published var brainURL: String { didSet { defaults.set(brainURL, forKey: "brainURL") } }
    @Published var provider: String { didSet { defaults.set(provider, forKey: "provider") } }
    @Published var model: String { didSet { defaults.set(model, forKey: "model") } }
    @Published var driveConsent: Bool {
        didSet { defaults.set(driveConsent, forKey: "driveConsent") }
    }
    @Published var confirmRisky: Bool { didSet { defaults.set(confirmRisky, forKey: "confirmRisky") } }
    @Published var countdown: Int { didSet { defaults.set(countdown, forKey: "countdown") } }
    @Published var showBuddy: Bool { didSet { defaults.set(showBuddy, forKey: "showBuddy"); overlay.model.visible = showBuddy } }
    @Published var followCursor: Bool { didSet { defaults.set(followCursor, forKey: "followCursor"); overlay.model.followPointer = followCursor } }
    @Published var speed: Double { didSet { defaults.set(speed, forKey: "speed") } }
    @Published var letModelSeeFreefall: Bool { didSet { defaults.set(letModelSeeFreefall, forKey: "seeFreefall") } }
    @Published var onboarded: Bool { didSet { defaults.set(onboarded, forKey: "onboarded") } }

    @Published var autoStartBrain: Bool { didSet { defaults.set(autoStartBrain, forKey: "autoStartBrain") } }

    @Published var status: ConnectionStatus = .off
    @Published private var captureState: ScreenCaptureState = .disabled
    @Published var label: BuddyState = .idle
    @Published var tasks: [TaskRecord] = []
    @Published var draft = ""
    @Published var listening = false
    @Published var speakReplies = UserDefaults.standard.bool(forKey: "speakReplies") {
        didSet {
            defaults.set(speakReplies, forKey: "speakReplies")
            if !speakReplies { speech.stopSpeaking(at: .immediate) }
        }
    }
    private let speech = AVSpeechSynthesizer()
    /// One line about the brain: who runs it, or what went wrong, in plain words.
    @Published var brainNote: String?
    /// The first-run dry run: nil = not run, else what happened.
    @Published var demo: DemoState = .idle

    enum DemoState: Equatable { case idle, running, done(planned: Int, said: String), failed(String) }

    let defaults = UserDefaults.standard
    let overlay = OverlayController()
    let brain = BrainProcess()
    var pendingText: [(text: String, standbyLaunch: Bool)] = []
    var forcedMode: InputMode?
    var session: ClientSession?
    let mic = MicStreamer()
    var audioSeq: UInt32 = 0
    var confirmStarted: [String: Date] = [:]

    init() {
        let d = UserDefaults.standard
        mode = .drive
        brainURL = Freefall.defaultBrainURL
        provider = "private_ssh"
        model = BrainLaunch.provider(named: "private_ssh").defaultModel
        driveConsent = d.bool(forKey: "driveConsent")
        confirmRisky = d.object(forKey: "confirmRisky") as? Bool ?? true
        countdown = d.object(forKey: "countdown") as? Int ?? 3
        showBuddy = d.object(forKey: "showBuddy") as? Bool ?? true
        followCursor = d.object(forKey: "followCursor") as? Bool ?? true
        speed = d.object(forKey: "speed") as? Double ?? 0.5
        letModelSeeFreefall = d.bool(forKey: "seeFreefall")
        onboarded = d.bool(forKey: "onboarded")
        autoStartBrain = true
        tasks = HistoryStore.load()
    }

    var providerSpec: String { BrainLaunch.spec(provider: provider, model: model) }

    /// The onboarding preview always uses dry run.
    var effectiveMode: InputMode {
        guard onboarded && driveConsent else { return .dryRun }
        return forcedMode ?? mode
    }

    var current: TaskRecord? { tasks.first { $0.state == "active" } }
    var recent: [TaskRecord] { Array(tasks.filter { $0.state != "active" }.prefix(3)) }

    // MARK: - Session

    private var connectionAttempt = UUID()

    /// Start the local brain if needed (and allowed), then open the session.
    func connect() {
        guard running else { return }
        let attempt = UUID()
        connectionAttempt = attempt
        session?.close()
        session = nil
        guard let url = BrainLaunch.sessionURL(brainURL) else {
            let why = "Enter a valid ws:// or wss:// address in Settings > Brain."
            status = .unreachable(why)
            brainNote = why
            failPending(why)
            return
        }
        status = .connecting
        guard autoStartBrain, url.absoluteString == Freefall.defaultBrainURL,
              providerSpec == "private_ssh:configured" else {
            let why = "このビルドでは private_ssh 専用の接続を使用します。"
            brainNote = why
            status = .unreachable(why)
            failPending(why)
            return
        }
        brainNote = brain.running ? nil : "Mac で Freefall を起動しています"
        brain.ensure(brainURL: url.absoluteString, providerSpec: providerSpec, keys: { [:] }) { [weak self] outcome in
            // A newer connect() owns the session now; this completion is stale.
            guard let self, self.connectionAttempt == attempt else { return }
            switch outcome {
            case .started:
                self.brainNote = nil
                self.openSession(at: url)
            case .alreadyRunning:
                let why = "別のプロセスが Freefall のポートを使用しています。接続を中止しました。"
                self.brainNote = why
                self.status = .unreachable(why)
                self.failPending(why)
            case .failed(let why):
                self.brainNote = why
                self.status = .unreachable(why)
                self.failPending(why)
            }
        }
    }

    func failPending(_ why: String) {
        cancelVoice()
        pendingText.removeAll()
        if demo == .running {
            demo = .failed(why)
            forcedMode = nil  // the next session uses the mode the user picked
        }
    }

    func openSession(at url: URL) {
        session?.close()
        var cfg = SessionConfig()
        cfg.brainURL = url
        cfg.capture.maxEdge = 1920
        cfg.mode = effectiveMode
        cfg.driveConsent = driveConsent
        captureState = screenEnabled ? .starting : .disabled
        cfg.captureEnabled = screenEnabled
        cfg.capture.includeOwnWindows = letModelSeeFreefall
        overlay.setVisibleToCapture(letModelSeeFreefall)
        cfg.speakLive = false
        let s = ClientSession(config: cfg, overlay: overlay)
        s.events.connected = { [weak self, weak s] info in
            guard let self, let s, self.session === s else { return }
            guard info.provider == self.providerSpec, info.decider == "local" else {
                s.close()
                let why = "接続先が private_ssh の設定と一致しません。"
                self.status = .unreachable(why)
                self.brainNote = why
                self.failPending(why)
                return
            }
            self.status = .connected
            let queued = self.pendingText
            self.pendingText.removeAll()
            queued.forEach { self.session?.sendText($0.text, standbyLaunch: $0.standbyLaunch) }
            self.flushVoice()
        }
        s.events.disconnected = { [weak self, weak s] why in
            // A session we closed on purpose (reconnect, demo) reports late; ignore it.
            guard let self, let s, self.session === s else { return }
            self.status = .unreachable(why)
            self.brainNote = why
            self.failPending(why)
        }
        s.events.say = { [weak self] text in
            guard let self else { return }
            self.demoSaid = text
            if self.speakReplies, !self.listening, let voice = AVSpeechSynthesisVoice(language: "ja-JP") {
                let message = AVSpeechUtterance(string: String(text.prefix(300)))
                message.voice = voice
                self.speech.speak(message)
            }
        }
        s.events.label = { [weak self] l in self?.label = BuddyState(label: l.label) }
        s.events.task = { [weak self] t in self?.taskUpdated(t) }
        s.events.commandDone = { [weak self] c, out in self?.commandDone(c, out) }
        s.events.clock = { [weak self] c in self?.clock(c) }
        s.events.capture = { [weak self, weak s] state in
            guard let self, let s, self.session === s, self.captureState != state else { return }
            self.captureState = state
        }
        s.events.log = { NSLog("Freefall: %@", $0) }
        status = .connecting
        session = s
        s.start()
    }

    func ask(_ text: String) { queueRequest(text, standbyLaunch: false) }

    private func queueRequest(_ text: String, standbyLaunch: Bool) {
        guard running, !training else { return }
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return }
        if let session, status == .connected {
            session.sendText(t, standbyLaunch: standbyLaunch)  // also resumes input after a stop
        } else {
            // Sent once the session is up (the brain may take a few seconds to start).
            pendingText.append((t, standbyLaunch))
            if status != .connecting { connect() }
        }
        draft = ""
    }

    // MARK: - First-run dry run

    var demoSaid = ""
    var demoTaskID: String?

    /// First-run preview. No clicks or keyboard events.
    func runDemo() {
        if CGPreflightScreenCaptureAccess() { screenEnabled = true }
        demo = .running
        demoSaid = ""
        demoTaskID = nil
        forcedMode = .dryRun
        pendingText = [("画面の文字からボタンを一つ選び、何をするものかを日本語で say で説明して done で終了してください。操作はしないでください。", false)]
        connect()
    }

    /// Called from task updates; finishes the demo and returns to the chosen mode.
    func demoProgress(_ t: TaskUpdated) {
        guard demo == .running else { return }
        if demoTaskID == nil { demoTaskID = t.task_id }
        guard t.task_id == demoTaskID, t.state == "done" || t.state == "stopped" else { return }
        let planned = tasks.first { $0.id == t.task_id }?.steps.count ?? 0
        demo = t.state == "done" ? .done(planned: planned, said: demoSaid)
            : .failed(t.notes?.last ?? "The dry run stopped before it finished.")
        forcedMode = nil
        connect()
    }

    private func cancelVoice() {
        speech.stopSpeaking(at: .immediate)
        if listening { listening = false; mic.stop() }
        discardVoice()
    }

    @Published private(set) var running = true
    @Published var preferMic = UserDefaults.standard.object(forKey: "preferMic") as? Bool ?? true {
        didSet {
            defaults.set(preferMic, forKey: "preferMic")
            resumeWake = false
            if running { wakeEnabled = preferMic }
        }
    }
    @Published var preferScreen = UserDefaults.standard.object(forKey: "preferScreen") as? Bool ?? true {
        didSet {
            defaults.set(preferScreen, forKey: "preferScreen")
            if running { screenEnabled = preferScreen }
        }
    }
    var readiness: String {
        if screenEnabled {
            switch captureState {
            case .permissionRequired: return "画面収録の許可が必要です · 設定 → Privacy"
            case .unavailable: return "画面を取得できません · 設定 → Privacy"
            case .starting where status == .connected: return "最初の画面を待っています"
            default: break
            }
        }
        if preferMic && !wakeEnabled && !listening { return "待ち受け停止中 · 設定 → Voice" }
        if !AXIsProcessTrusted() { return "アクセシビリティの許可が必要です" }
        return wakeEnabled ? wakeNote : "テキスト入力 · Drive"
    }

    func setRunning(_ value: Bool) {
        guard value != running else { return }
        running = value
        if value { startReady(); return }
        permissionTimer?.invalidate()
        permissionTimer = nil
        connectionAttempt = UUID()
        stop()
        greeting?.stop()
        session?.close()
        session = nil
        captureState = .disabled
        screenEnabled = false
        brainNote = nil
        status = .off
        for i in tasks.indices where tasks[i].state == "active" { tasks[i].state = "stopped" }
    }

    @Published var screenEnabled = false {
        didSet {
            if screenEnabled != oldValue && session != nil { connect() }
        }
    }
    @Published var wakeNote = "待ち受け中"
    private var permissionTimer: Timer?
    private var resumeWake = false
    private var micRequestPending = false

    func startReady() {
        guard running, onboarded, driveConsent else { return }
        defaults.set("drive", forKey: "mode")
        screenEnabled = preferScreen
        if preferMic && !wakeEnabled { wakeEnabled = true }
        if session == nil || forcedMode != nil || status != .connected {
            forcedMode = nil
            connect()
        }
        permissionTimer?.invalidate()
        var screen = CGPreflightScreenCaptureAccess()
        var input = CGPreflightListenEventAccess()
        var microphone = MicStreamer.permission
        permissionTimer = Timer.scheduledTimer(withTimeInterval: 3, repeats: true) { [weak self] _ in
            guard let self else { return }
            let nextMic = MicStreamer.permission
            if self.running && self.preferMic && microphone != nextMic && nextMic == .authorized && !self.listening {
                self.wakeEnabled = true
            }
            microphone = nextMic
            let nextScreen = CGPreflightScreenCaptureAccess()
            let nextInput = CGPreflightListenEventAccess()
            if (nextScreen != screen && self.screenEnabled) || (nextInput && !input) {
                self.connect()
            }
            screen = nextScreen
            input = nextInput
        }
    }

    private var greeting: AVAudioPlayer?
    private var wake: WakeListener?
    @Published var training = false
    var trainer: WakeListener?
    func endTraining() {
        trainer?.stop()
        trainer = nil
        guard training else { return }
        training = false
        if running && preferMic && onboarded && driveConsent { wakeEnabled = true }
    }
    @Published var wakeEnabled = false {
        didSet {
            guard wakeEnabled != oldValue else { return }
            if wakeEnabled { beginWake() }
            else { wake?.stop(); wake = nil }
        }
    }

    private func beginWake() {
        guard !training else { wakeEnabled = false; return }
        guard MicStreamer.permission == .authorized else {
            wakeEnabled = false
            wakeNote = "マイクの許可が必要です。設定 → Privacy"
            if MicStreamer.permission == .notDetermined && !micRequestPending {
                micRequestPending = true
                AVCaptureDevice.requestAccess(for: .audio) { [weak self] granted in
                    DispatchQueue.main.async {
                        self?.micRequestPending = false
                        if granted && self?.running == true && self?.preferMic == true { self?.wakeEnabled = true }
                    }
                }
            }
            return
        }
        if greeting == nil, let url = Bundle.main.url(forResource: "Hai", withExtension: "aiff") {
            greeting = try? AVAudioPlayer(contentsOf: url)
            greeting?.prepareToPlay()
        }
        let listener = WakeListener()
        wake = listener
        wakeNote = "待ち受け中"
        listener.onStatus = { [weak self] in self?.wakeNote = $0 }
        listener.driveAllowed = { [weak self] in self?.effectiveMode == .drive && self?.driveConsent == true }
        listener.blocked = { [weak self] in
            guard let self else { return true }
            return self.listening || self.greeting?.isPlaying == true || self.speech.isSpeaking || self.current != nil
        }
        listener.onWake = { [weak self] in
            guard let self else { return }
            self.overlay.model.say("はい、どうぞ")
            if let greeting = self.greeting {
                greeting.currentTime = 0
                if greeting.play() { return }
            }
            let answer = AVSpeechUtterance(string: "はい")
            answer.voice = AVSpeechSynthesisVoice(language: "ja-JP")
            self.speech.speak(answer)
        }
        listener.onCommand = { [weak self] text in self?.wakeNote = String(text.prefix(38)); self?.ask(text) }
        listener.onStandbyLaunch = { [weak self] text in self?.queueRequest(text, standbyLaunch: true) }
        listener.onFailure = { [weak self, weak listener] in
            guard let self, let listener, self.wake === listener else { return }
            self.wakeEnabled = false
            self.overlay.model.showError("音声待ち受けを開始できません")
        }
        do { try listener.start() } catch { listener.onFailure() }
    }

    func stop() {
        trainer?.stop()
        trainer = nil
        training = false
        resumeWake = false
        wakeEnabled = false
        cancelVoice()
        pendingText.removeAll()  // a request still waiting for the brain is dropped too
        session?.userStop()
    }

    // MARK: - Local push to talk

    private var pendingVoice = Data()
    private var tooLong = false
    private var voiceReady = false

    private func discardVoice() {
        pendingVoice.removeAll()
        tooLong = false
        voiceReady = false
    }

    private func flushVoice() {
        guard let session, status == .connected, voiceReady else { return }
        session.resumeInput()
        audioSeq &+= 1
        session.sendAudio(pendingVoice, seq: audioSeq)
        session.endAudio()
        discardVoice()
    }

    func startListening() {
        guard running, !training else { return }
        guard !listening, !voiceReady else { return }
        guard MicStreamer.permission == .authorized else {
            PermissionsModel.open("Privacy_Microphone")
            return
        }
        resumeWake = wakeEnabled
        wakeEnabled = false
        speech.stopSpeaking(at: .immediate)
        if status != .connected && status != .connecting { connect() }
        discardVoice()
        mic.onLevel = { [weak self] lv in DispatchQueue.main.async { self?.overlay.model.setMicLevel(lv) } }
        mic.onChunk = { [weak self] chunk in
            DispatchQueue.main.async {
                guard let self, self.listening else { return }
                if self.pendingVoice.count + chunk.count <= 24000 * 2 * 120 {
                    self.pendingVoice.append(chunk)
                } else { self.tooLong = true }
            }
        }
        do {
            try mic.start()
            listening = true
            overlay.model.set(state: .listening)
        } catch {
            if resumeWake { wakeEnabled = true; resumeWake = false }
            overlay.model.showError("マイクが使えません")
        }
    }

    func stopListening() {
        guard listening else { return }
        mic.stop()
        // The final partial chunk was enqueued by stop(). Keep the utterance
        // on this Mac until the WebSocket handshake has finished.
        DispatchQueue.main.async { [weak self] in
            guard let self, self.listening else { return }
            self.listening = false
            if self.resumeWake { self.resumeWake = false; self.wakeEnabled = true }
            guard !self.tooLong, !self.pendingVoice.isEmpty,
                  self.status == .connecting || self.status == .connected else {
                self.discardVoice()
                self.overlay.model.showError("接続を確認し、2 分以内で話してください")
                return
            }
            self.voiceReady = true
            self.overlay.model.set(state: .thinking)
            self.flushVoice()
        }
    }

    // MARK: - Task bookkeeping

    func taskUpdated(_ t: TaskUpdated) {
        if let i = tasks.firstIndex(where: { $0.id == t.task_id }) {
            tasks[i].state = t.state
            tasks[i].title = t.title
            if let n = t.notes { tasks[i].notes = n }
            if t.state == "done" || t.state == "stopped" { tasks[i].ended = tasks[i].ended ?? Date() }
        } else {
            tasks.insert(TaskRecord(id: t.task_id, title: t.title, state: t.state, started: Date(), mode: effectiveMode.rawValue, notes: t.notes ?? []), at: 0)
        }
        HistoryStore.save(tasks)
        demoProgress(t)
    }

    func commandDone(_ c: WireCommand, _ out: ExecOutcome) {
        guard let i = tasks.firstIndex(where: { $0.state == "active" }) else { return }
        var s = Step(id: c.cmd_id, line: c.line, text: Step.words(for: c.line), status: out.ok ? .done : .failed, ok: out.ok, via: out.via)
        if let w = confirmStarted.removeValue(forKey: c.cmd_id) { s.waitedMs = Date().timeIntervalSince(w) * 1000 }
        if let j = tasks[i].steps.firstIndex(where: { $0.id == c.cmd_id }) { tasks[i].steps[j] = s } else { tasks[i].steps.append(s) }
    }

    func clock(_ c: ClockReport) {
        for i in tasks.indices {
            if let j = tasks[i].steps.firstIndex(where: { $0.id == c.cmd_id }) {
                tasks[i].steps[j].see = c.obs
                tasks[i].steps[j].send = c.net
                tasks[i].steps[j].think = c.inf
                tasks[i].steps[j].act = c.disp
                tasks[i].steps[j].app = c.app
                tasks[i].steps[j].check = c.fb
                HistoryStore.save(tasks)
                return
            }
        }
    }
}

extension Step {
    /// Plain words for a command line ("click 712 116" -> "Clicked").
    static func words(for line: String) -> String {
        guard let c = CommandParser.parse(line)?.command else { return line }
        switch c {
        case .type(let t): return "Typed \"\(t)\""
        case .click: return "Clicked"
        case .double: return "Double-clicked"
        case .press(let k): return "Pressed \(k.joined(separator: "+"))"
        case .scroll: return "Scrolled"
        case .drag: return "Dragged"
        case .move: return "Moved"
        case .wait(let ms): return "Waited \(ms) ms"
        case .say(let t): return "Said \"\(t)\""
        case .done(let t): return t.isEmpty ? "Done" : t
        case .inspect: return "Looked closer"
        case .pressElement: return "Pressed"
        case .typeElement(_, let t): return "Typed \"\(t)\""
        case .focusElement: return "Focused"
        default: return line
        }
    }
}

enum HistoryStore {
    static var url: URL {
        let dir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("Freefall")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir.appendingPathComponent("history.json")
    }
    static func load() -> [TaskRecord] {
        guard let d = try? Data(contentsOf: url) else { return [] }
        return decode(d)
    }

    static func decode(_ data: Data, recoveredAt: Date = Date()) -> [TaskRecord] {
        let history = (try? JSONDecoder().decode([TaskRecord].self, from: data)) ?? []
        // History is a snapshot from the previous GUI process, not a live queue.
        // An interrupted record must never block the microphone or a new task.
        return history.map { old in
            guard old.state == "active" || old.state == "queued" else { return old }
            var interrupted = old
            interrupted.state = "stopped"
            interrupted.ended = old.ended ?? max(old.started, recoveredAt)
            return interrupted
        }
    }

    static func save(_ t: [TaskRecord]) {
        if let d = try? JSONEncoder().encode(Array(t.prefix(200))) { try? d.write(to: url, options: .atomic) }
    }
}

/// Permission checks; none of these prompt.
final class PermissionsModel: ObservableObject {
    @Published var screen = CGPreflightScreenCaptureAccess()
    @Published var accessibility = AXIsProcessTrusted()
    @Published var microphone = AVCaptureDevice.authorizationStatus(for: .audio) == .authorized
    private var timer: Timer?

    func poll() {
        stopPolling()
        refresh()
        timer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in self?.refresh() }
    }
    func stopPolling() {
        timer?.invalidate()
        timer = nil
    }
    func refresh() {
        screen = CGPreflightScreenCaptureAccess()
        accessibility = AXIsProcessTrusted()
        microphone = AVCaptureDevice.authorizationStatus(for: .audio) == .authorized
    }
    static func open(_ pane: String) {
        // macOS lists an app under a privacy setting only after the app has asked for it.
        switch pane {
        case "Privacy_Microphone":
            if AVCaptureDevice.authorizationStatus(for: .audio) == .notDetermined {
                AVCaptureDevice.requestAccess(for: .audio) { _ in }
                return
            }
        case "Privacy_ScreenCapture":
            if !CGPreflightScreenCaptureAccess() { _ = CGRequestScreenCaptureAccess() }
        case "Privacy_ListenEvent":
            if !CGPreflightListenEventAccess() { _ = CGRequestListenEventAccess() }
        case "Privacy_Accessibility":
            if !AXIsProcessTrusted() {
                _ = AXIsProcessTrustedWithOptions(["AXTrustedCheckOptionPrompt": true] as CFDictionary)
            }
        default: break
        }
        if let u = URL(string: "x-apple.systempreferences:com.apple.preference.security?\(pane)") { NSWorkspace.shared.open(u) }
    }
}
