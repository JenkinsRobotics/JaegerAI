import ActivityKit
import JaegerIOSShellCore
import SwiftUI
import WidgetKit

// MARK: - Home & Lock Screen Status Widget

struct JaegerStatusEntry: TimelineEntry {
    let date: Date
    let snapshot: JaegerSharedStore.WidgetSnapshot
}

struct JaegerStatusProvider: TimelineProvider {
    func placeholder(in context: Context) -> JaegerStatusEntry {
        JaegerStatusEntry(
            date: Date(),
            snapshot: JaegerSharedStore.WidgetSnapshot(
                gatewayOnline: true,
                activeAgents: 1,
                pendingApprovals: 0,
                currentTask: "Ready"
            )
        )
    }

    func getSnapshot(in context: Context, completion: @escaping (JaegerStatusEntry) -> Void) {
        completion(JaegerStatusEntry(date: Date(), snapshot: JaegerSharedStore.loadSnapshot()))
    }

    func getTimeline(in context: Context, completion: @escaping (Timeline<JaegerStatusEntry>) -> Void) {
        let entry = JaegerStatusEntry(date: Date(), snapshot: JaegerSharedStore.loadSnapshot())
        let next = Calendar.current.date(byAdding: .minute, value: 15, to: Date()) ?? Date().addingTimeInterval(900)
        completion(Timeline(entries: [entry], policy: .after(next)))
    }
}

struct JaegerStatusWidgetView: View {
    @Environment(\.widgetFamily) private var family
    let entry: JaegerStatusEntry

    private var accentColor: Color { Color(red: 0.23, green: 0.30, blue: 1.0) }
    private var statusColor: Color {
        if entry.snapshot.pendingApprovals > 0 { return .orange }
        return entry.snapshot.gatewayOnline ? .green : .secondary
    }

    var body: some View {
        switch family {
        case .accessoryRectangular:
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 4) {
                    Image(systemName: "sparkles")
                    Text("Jaeger")
                        .font(.headline)
                }
                Text(entry.snapshot.currentTask)
                    .font(.caption)
                    .lineLimit(1)
            }
            .widgetURL(URL(string: "jaeger://ask"))
        case .systemMedium:
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    HStack(spacing: 6) {
                        Circle().fill(statusColor).frame(width: 8, height: 8)
                        Text("Jaeger AI")
                            .font(.headline.weight(.semibold))
                    }
                    Spacer()
                    if entry.snapshot.pendingApprovals > 0 {
                        Text("\(entry.snapshot.pendingApprovals) Approval")
                            .font(.caption2.weight(.semibold))
                            .padding(.horizontal, 8)
                            .padding(.vertical, 3)
                            .background(Color.orange.opacity(0.2), in: Capsule())
                            .foregroundStyle(.orange)
                    } else {
                        Text(entry.snapshot.gatewayOnline ? "Connected" : "Idle")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                    }
                }
                Text(entry.snapshot.currentTask)
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
                Spacer(minLength: 0)
                HStack(spacing: 8) {
                    Link(destination: URL(string: "jaeger://voice")!) {
                        Label("Voice", systemImage: "waveform")
                            .font(.caption.weight(.semibold))
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 7)
                            .background(accentColor.opacity(0.18), in: RoundedRectangle(cornerRadius: 10))
                            .foregroundStyle(accentColor)
                    }
                    Link(destination: URL(string: "jaeger://new")!) {
                        Label("New Chat", systemImage: "plus.message")
                            .font(.caption.weight(.semibold))
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 7)
                            .background(Color.secondary.opacity(0.14), in: RoundedRectangle(cornerRadius: 10))
                    }
                    Link(destination: URL(string: "jaeger://work")!) {
                        Label("Work", systemImage: "briefcase")
                            .font(.caption.weight(.semibold))
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 7)
                            .background(Color.secondary.opacity(0.14), in: RoundedRectangle(cornerRadius: 10))
                    }
                }
            }
            .containerBackground(for: .widget) { Color(.systemBackground) }
        default:
            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    Circle().fill(statusColor).frame(width: 8, height: 8)
                    Text("Jaeger")
                        .font(.headline.weight(.semibold))
                    Spacer()
                }
                Spacer(minLength: 0)
                Text(entry.snapshot.currentTask)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
                if entry.snapshot.activeAgents > 0 {
                    Text("\(entry.snapshot.activeAgents) active")
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(accentColor)
                }
            }
            .widgetURL(URL(string: "jaeger://ask"))
            .containerBackground(for: .widget) { Color(.systemBackground) }
        }
    }
}

struct JaegerStatusWidget: Widget {
    let kind: String = "JaegerStatusWidget"

    var body: some WidgetConfiguration {
        StaticConfiguration(kind: kind, provider: JaegerStatusProvider()) { entry in
            JaegerStatusWidgetView(entry: entry)
        }
        .configurationDisplayName("Jaeger Status")
        .description("Check active Jaeger agents, approvals, and jump straight into Voice or Chat.")
        .supportedFamilies([.systemSmall, .systemMedium, .accessoryRectangular])
    }
}

// MARK: - Dynamic Island & Lock Screen Live Activity

struct JaegerLiveActivityWidget: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: JaegerActivityAttributes.self) { context in
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Image(systemName: context.state.needsApproval ? "exclamationmark.circle.fill" : "sparkles")
                        .foregroundStyle(context.state.needsApproval ? .orange : .blue)
                    Text(context.attributes.taskTitle)
                        .font(.headline)
                        .lineLimit(1)
                    Spacer()
                    if let progress = context.state.progress {
                        Text("\(Int(progress * 100))%")
                            .font(.caption.monospacedDigit())
                            .foregroundStyle(.secondary)
                    }
                }
                Text(context.state.step)
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
                if let progress = context.state.progress {
                    ProgressView(value: min(max(progress, 0), 1))
                        .tint(context.state.needsApproval ? .orange : .blue)
                }
                if context.state.needsApproval {
                    HStack(spacing: 8) {
                        Link("Review", destination: JaegerActivityAttributes.reviewURL(context.attributes.sessionId) ?? URL(string: "jaeger://ask")!)
                            .font(.caption.weight(.semibold))
                            .padding(.horizontal, 12)
                            .padding(.vertical, 5)
                            .background(Color.blue, in: Capsule())
                            .foregroundStyle(.white)
                        Link("E-Stop all", destination: URL(string: "jaeger://estop")!)
                            .font(.caption.weight(.semibold))
                            .padding(.horizontal, 12)
                            .padding(.vertical, 5)
                            .background(Color.red.opacity(0.2), in: Capsule())
                            .foregroundStyle(.red)
                    }
                }
            }
            .padding()
        } dynamicIsland: { context in
            DynamicIsland {
                DynamicIslandExpandedRegion(.leading) {
                    Label(context.attributes.agentName, systemImage: "sparkles")
                        .font(.caption.weight(.semibold))
                }
                DynamicIslandExpandedRegion(.trailing) {
                    if let progress = context.state.progress {
                        Text("\(Int(progress * 100))%")
                            .font(.caption.monospacedDigit())
                    }
                }
                DynamicIslandExpandedRegion(.bottom) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(context.state.step)
                            .font(.caption)
                            .lineLimit(2)
                        if context.state.needsApproval {
                            HStack(spacing: 8) {
                                Link("Review", destination: JaegerActivityAttributes.reviewURL(context.attributes.sessionId) ?? URL(string: "jaeger://ask")!)
                                    .font(.caption2.weight(.semibold))
                                    .foregroundStyle(.blue)
                                Link("E-Stop all", destination: URL(string: "jaeger://estop")!)
                                    .font(.caption2.weight(.semibold))
                                    .foregroundStyle(.red)
                            }
                        }
                    }
                }
            } compactLeading: {
                Image(systemName: context.state.needsApproval ? "exclamationmark.circle.fill" : "sparkles")
                    .foregroundStyle(context.state.needsApproval ? .orange : .blue)
            } compactTrailing: {
                if let progress = context.state.progress {
                    Text("\(Int(progress * 100))%")
                        .font(.caption2.monospacedDigit())
                } else {
                    Text("Run")
                        .font(.caption2)
                }
            } minimal: {
                Image(systemName: "sparkles")
            }
        }
    }
}

@main
struct JaegerWidgetBundle: WidgetBundle {
    var body: some Widget {
        JaegerStatusWidget()
        JaegerLiveActivityWidget()
        JaegerTalkWidget()
    }
}
