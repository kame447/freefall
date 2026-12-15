import Foundation

/// A standby worker's text is not permission to send a task to the brain.
/// Drop that text at this boundary; require a fresh post-wake utterance.
enum WakeReplyRoute: Equatable {
    case ignore
    case driveRequired
    case listen
    case launch(String)
    case command(String)

    static func decide(_ reply: String, armed: Bool, driveWasAllowed: Bool, driveIsAllowed: Bool) -> Self {
        let text = reply.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return .ignore }
        if armed {
            // Control replies are invalid while consuming the armed utterance.
            guard text != "wake", !["launch:", "intent:", "sample:", "trial:"].contains(where: text.hasPrefix)
            else { return .ignore }
            return .command(text)
        }
        if text == "wake" { return .listen }
        guard text.hasPrefix("launch:") || text.hasPrefix("intent:") else { return .ignore }
        let payload = text.dropFirst(7).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !payload.isEmpty else { return .ignore }
        guard driveWasAllowed && driveIsAllowed else { return .driveRequired }
        return text.hasPrefix("launch:") ? .launch(payload) : .listen
    }
}
