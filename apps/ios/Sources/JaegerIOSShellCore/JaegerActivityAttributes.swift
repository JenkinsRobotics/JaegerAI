import Foundation
#if canImport(ActivityKit) && os(iOS)
import ActivityKit

/// Shared `ActivityKit` contract between the Jaeger iOS app and `JaegerWidgetExtension`
/// for Dynamic Island & Lock Screen agent progress and approval controls.
public struct JaegerActivityAttributes: ActivityAttributes, Sendable {
    public struct ContentState: Codable, Hashable, Sendable {
        public var step: String
        public var progress: Double?
        public var needsApproval: Bool
        public var status: String

        public init(step: String, progress: Double? = nil, needsApproval: Bool = false, status: String = "running") {
            self.step = step
            self.progress = progress
            self.needsApproval = needsApproval
            self.status = status
        }
    }

    public var sessionId: String
    public var agentName: String
    public var taskTitle: String

    public init(sessionId: String, agentName: String = "Jaeger", taskTitle: String) {
        self.sessionId = sessionId
        self.agentName = agentName
        self.taskTitle = taskTitle
    }
}
#endif
