import Foundation

/// Counts observed sessions independently of Dynamic Island availability.
public struct ActivityLedger {
    private var pending: [String: Bool] = [:]
    public init() {}
    public mutating func record(_ session: String, action: String, approval: Bool) -> JaegerSharedStore.WidgetSnapshot {
        if action == "stop" || action == "end" { pending.removeValue(forKey: session) }
        else { pending[session] = approval }
        let waiting = pending.values.filter { $0 }.count
        return .init(gatewayOnline: true, activeAgents: pending.count, pendingApprovals: waiting,
                     currentTask: waiting > 0 ? "Review in Jaeger" : pending.isEmpty ? "Ready" : "Working…")
    }
}
