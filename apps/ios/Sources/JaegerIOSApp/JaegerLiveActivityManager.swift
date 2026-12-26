import Foundation
import JaegerIOSShellCore
#if canImport(ActivityKit)
import ActivityKit
#endif
#if canImport(WidgetKit)
import WidgetKit
#endif

/// Manages Dynamic Island / Lock Screen Live Activities for active Jaeger agent tasks
/// and keeps Home Screen widgets synced via `JaegerSharedStore`.
@MainActor
final class JaegerLiveActivityManager {
    private var activities: [String: Activity<JaegerActivityAttributes>] = [:]

    func handle(
        action: String,
        sessionId: String,
        title: String,
        step: String,
        progress: Double?,
        needsApproval: Bool
    ) {
        let normalized = action.lowercased()
        let status = normalized == "end" ? "done" : (needsApproval ? "waiting_approval" : "running")

        // Keep Home Screen & Lock Screen widgets synced even if Live Activities are disabled.
        var snap = JaegerSharedStore.loadSnapshot()
        snap.gatewayOnline = true
        snap.activeAgents = normalized == "end" ? max(0, activities.count - 1) : max(1, activities.count)
        snap.pendingApprovals = needsApproval ? 1 : 0
        snap.currentTask = normalized == "end" ? "Ready" : step
        snap.updatedAt = Date()
        JaegerSharedStore.saveSnapshot(snap)
        #if canImport(WidgetKit)
        WidgetCenter.shared.reloadAllTimelines()
        #endif

        #if canImport(ActivityKit)
        guard ActivityAuthorizationInfo().areActivitiesEnabled else { return }
        let state = JaegerActivityAttributes.ContentState(
            step: step,
            progress: progress,
            needsApproval: needsApproval,
            status: status
        )
        let content = ActivityContent(state: state, staleDate: Date().addingTimeInterval(300))

        switch normalized {
        case "end", "stop":
            if let existing = activities.removeValue(forKey: sessionId) {
                Task { await existing.end(content, dismissalPolicy: .default) }
            }
        default:
            if let existing = activities[sessionId] {
                Task { await existing.update(content) }
            } else {
                let attrs = JaegerActivityAttributes(sessionId: sessionId, agentName: "Jaeger", taskTitle: title)
                if let created = try? Activity.request(attributes: attrs, content: content, pushType: nil) {
                    activities[sessionId] = created
                }
            }
        }
        #endif
    }
}
