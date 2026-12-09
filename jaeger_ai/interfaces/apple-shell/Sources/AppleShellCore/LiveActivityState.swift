import Foundation

public enum AgentRunPhase: String, Codable, Sendable, Equatable {
    case idle
    case thinking
    case streaming
    case toolRunning
    case awaitingApproval
    case completed
    case failed
}

public struct LiveActivityState: Codable, Equatable, Sendable {
    public let sessionId: String
    public let sessionTitle: String
    public let phase: AgentRunPhase
    public let activeToolName: String?
    public let tokenCount: Int
    public let pendingApprovals: Int
    public let statusSummary: String
    public let updatedAt: Date

    public init(
        sessionId: String = "",
        sessionTitle: String = "Jaeger",
        phase: AgentRunPhase = .idle,
        activeToolName: String? = nil,
        tokenCount: Int = 0,
        pendingApprovals: Int = 0,
        statusSummary: String = "Ready",
        updatedAt: Date = Date()
    ) {
        self.sessionId = sessionId
        self.sessionTitle = sessionTitle
        self.phase = phase
        self.activeToolName = activeToolName
        self.tokenCount = tokenCount
        self.pendingApprovals = pendingApprovals
        self.statusSummary = statusSummary
        self.updatedAt = updatedAt
    }

    public var shouldShowDynamicIsland: Bool {
        switch phase {
        case .thinking, .streaming, .toolRunning, .awaitingApproval:
            return true
        case .idle, .completed, .failed:
            return pendingApprovals > 0
        }
    }

    public var compactBadgeLabel: String {
        switch phase {
        case .idle: return "Ready"
        case .thinking: return "Thinking"
        case .streaming: return "\(tokenCount) tok"
        case .toolRunning: return activeToolName ?? "Tool"
        case .awaitingApproval: return "Approve (\(max(1, pendingApprovals)))"
        case .completed: return "Done"
        case .failed: return "Error"
        }
    }
}

public enum LiveActivityEvent: Equatable, Sendable {
    case runStarted(sessionId: String, title: String)
    case thinkingDelta(sessionId: String)
    case textDelta(sessionId: String, tokenIncrement: Int)
    case toolStarted(sessionId: String, toolName: String)
    case toolCompleted(sessionId: String)
    case approvalRequested(sessionId: String, toolName: String)
    case approvalResolved(sessionId: String)
    case runCompleted(sessionId: String)
    case runFailed(sessionId: String, reason: String)
}

public enum LiveActivityReducer {
    public static func reduce(
        _ state: LiveActivityState,
        event: LiveActivityEvent,
        at now: Date = Date()
    ) -> LiveActivityState {
        switch event {
        case .runStarted(let sessionId, let title):
            return LiveActivityState(
                sessionId: sessionId,
                sessionTitle: title.isEmpty ? "Jaeger" : title,
                phase: .thinking,
                activeToolName: nil,
                tokenCount: 0,
                pendingApprovals: state.pendingApprovals,
                statusSummary: "Thinking…",
                updatedAt: now
            )
        case .thinkingDelta(let sessionId):
            return LiveActivityState(
                sessionId: sessionId,
                sessionTitle: state.sessionTitle,
                phase: .thinking,
                activeToolName: nil,
                tokenCount: state.tokenCount,
                pendingApprovals: state.pendingApprovals,
                statusSummary: "Reasoning…",
                updatedAt: now
            )
        case .textDelta(let sessionId, let tokenIncrement):
            let nextCount = max(0, state.tokenCount + max(0, tokenIncrement))
            return LiveActivityState(
                sessionId: sessionId,
                sessionTitle: state.sessionTitle,
                phase: .streaming,
                activeToolName: nil,
                tokenCount: nextCount,
                pendingApprovals: state.pendingApprovals,
                statusSummary: "Responding (\(nextCount) tokens)",
                updatedAt: now
            )
        case .toolStarted(let sessionId, let toolName):
            return LiveActivityState(
                sessionId: sessionId,
                sessionTitle: state.sessionTitle,
                phase: .toolRunning,
                activeToolName: toolName,
                tokenCount: state.tokenCount,
                pendingApprovals: state.pendingApprovals,
                statusSummary: "Running \(toolName)",
                updatedAt: now
            )
        case .toolCompleted(let sessionId):
            return LiveActivityState(
                sessionId: sessionId,
                sessionTitle: state.sessionTitle,
                phase: .streaming,
                activeToolName: nil,
                tokenCount: state.tokenCount,
                pendingApprovals: state.pendingApprovals,
                statusSummary: "Tool finished",
                updatedAt: now
            )
        case .approvalRequested(let sessionId, let toolName):
            let count = state.pendingApprovals + 1
            return LiveActivityState(
                sessionId: sessionId,
                sessionTitle: state.sessionTitle,
                phase: .awaitingApproval,
                activeToolName: toolName,
                tokenCount: state.tokenCount,
                pendingApprovals: count,
                statusSummary: "Approval needed: \(toolName)",
                updatedAt: now
            )
        case .approvalResolved(let sessionId):
            let remaining = max(0, state.pendingApprovals - 1)
            return LiveActivityState(
                sessionId: sessionId,
                sessionTitle: state.sessionTitle,
                phase: remaining > 0 ? .awaitingApproval : .streaming,
                activeToolName: remaining > 0 ? state.activeToolName : nil,
                tokenCount: state.tokenCount,
                pendingApprovals: remaining,
                statusSummary: remaining > 0 ? "Approvals remaining: \(remaining)" : "Resuming…",
                updatedAt: now
            )
        case .runCompleted(let sessionId):
            return LiveActivityState(
                sessionId: sessionId,
                sessionTitle: state.sessionTitle,
                phase: .completed,
                activeToolName: nil,
                tokenCount: state.tokenCount,
                pendingApprovals: 0,
                statusSummary: "Completed",
                updatedAt: now
            )
        case .runFailed(let sessionId, let reason):
            return LiveActivityState(
                sessionId: sessionId,
                sessionTitle: state.sessionTitle,
                phase: .failed,
                activeToolName: nil,
                tokenCount: state.tokenCount,
                pendingApprovals: 0,
                statusSummary: reason.isEmpty ? "Run failed" : reason,
                updatedAt: now
            )
        }
    }
}
