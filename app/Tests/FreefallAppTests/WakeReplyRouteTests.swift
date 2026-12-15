import Testing
@testable import FreefallApp

struct WakeReplyRouteTests {
    private func route(_ reply: String, armed: Bool = false,
                       wasAllowed: Bool = true, isAllowed: Bool = true) -> WakeReplyRoute {
        WakeReplyRoute.decide(reply, armed: armed, driveWasAllowed: wasAllowed, driveIsAllowed: isAllowed)
    }

    @Test func testStandbyIntentDiscardsTheTranscript() {
        #expect(route("intent:フリー フリーフォール フリーホール") == .listen)
        #expect(route("intent:画面の右の青いボタンを押して") == .listen)
        #expect(route("intent:GitHubのタブに戻って") == .listen)
        #expect(route("画面の右の青いボタンを押して") == .ignore)
        #expect(route("intent: \n") == .ignore)
    }

    @Test func testOnlyAllowedKnownLaunchMayReachTheCommandCallback() {
        #expect(route("launch:カレンダーを開いて") == .launch("カレンダーを開いて"))
        #expect(route("launch:カレンダーを開いて", wasAllowed: false) == .driveRequired)
        #expect(route("launch:カレンダーを開いて", isAllowed: false) == .driveRequired)
        #expect(route("intent:画面を見て", isAllowed: false) == .driveRequired)
    }

    @Test func testArmedModeRequiresANewUtteranceAndIgnoresControlReplies() {
        #expect(route("wake") == .listen)
        #expect(route("画面を説明して", armed: true) == .command("画面を説明して"))
        for control in ["wake", "intent:画面を説明して", "launch:カレンダーを開いて",
                        "sample:テスト", "trial:テスト", "", "  "] {
            #expect(route(control, armed: true) == .ignore)
        }
    }
}
