import UIKit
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
    private var ledger = ActivityLedger()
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
        let finished = normalized == "end" || normalized == "stop"
        let status = finished ? "done" : (needsApproval ? "waiting_approval" : "running")
        let snap = ledger.record(sessionId, action: normalized, approval: needsApproval)
        JaegerSharedStore.saveSnapshot(snap)
        if finished || !needsApproval { JaegerNotifications.clear(sessionId) }
        else if UIApplication.shared.applicationState != .active { JaegerNotifications.review(sessionId) }
        #if canImport(WidgetKit)
        WidgetCenter.shared.reloadAllTimelines()
        #endif

        #if canImport(ActivityKit)
        guard ActivityAuthorizationInfo().areActivitiesEnabled else { return }
        let state = JaegerActivityAttributes.ContentState(
            step: finished ? "Finished" : needsApproval ? "Review in Jaeger" : "Working…",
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
                let attrs = JaegerActivityAttributes(sessionId: sessionId, agentName: "Jaeger", taskTitle: "Agent activity")
                if let created = try? Activity.request(attributes: attrs, content: content, pushType: nil) {
                    activities[sessionId] = created
                }
            }
        }
        #endif
    }
}
