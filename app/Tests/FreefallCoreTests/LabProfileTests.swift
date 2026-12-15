import FreefallCore
import Testing

@Test func labPlannerIsKeyless() {
    #expect(BrainLaunch.provider(named: "private_ssh").keyAccount == nil)
    #expect(BrainLaunch.spec(provider: "private_ssh", model: "") == "private_ssh:configured")
    #expect(BrainLaunch.brainKeyAccounts(provider: "private_ssh", liveProvider: "gemini-live:x").isEmpty)
    #expect(BrainLaunch.effectiveMode(requested: .dryRun, provider: "private_ssh", driveConsent: false) == .dryRun)
}
