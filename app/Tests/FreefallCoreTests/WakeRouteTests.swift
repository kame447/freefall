import Testing
@testable import FreefallCore

struct WakeRouteTests {
    @Test func sshIsOptionalAndDisclosed() throws {
        let p = BrainLaunch.spec(provider: "Qwen (SSH)", model: "test")
        #expect(p == "openai-ssh:test")
        #expect(Disclosure.recipients(provider: "Qwen (SSH)", liveProvider: nil, openAIKey: false) == ["Qwen (SSH)"])
        for spec in [p, "openai:test", "ollama:test", "fake:demo"] {
            let cmd = try BrainLaunch.command(install: nil, bundlePath: "/a/app/build/Freefall.app",
                                              uvCandidates: [], host: "127.0.0.1", port: 8765,
                                              providerSpec: spec, exists: { _ in true })
            #expect(cmd.arguments.contains("qwen-asr:ja") == (spec == p))
            #expect(cmd.arguments.contains(spec))
        }
    }
}
