import SwiftUI
import WidgetKit

struct JaegerTalkEntry: TimelineEntry {
    let date: Date
}

struct JaegerTalkProvider: TimelineProvider {
    func placeholder(in context: Context) -> JaegerTalkEntry {
        JaegerTalkEntry(date: Date())
    }

    func getSnapshot(in context: Context, completion: @escaping (JaegerTalkEntry) -> Void) {
        completion(JaegerTalkEntry(date: Date()))
    }

    func getTimeline(in context: Context, completion: @escaping (Timeline<JaegerTalkEntry>) -> Void) {
        let entry = JaegerTalkEntry(date: Date())
        let next = Calendar.current.date(byAdding: .hour, value: 1, to: Date()) ?? Date().addingTimeInterval(3600)
        completion(Timeline(entries: [entry], policy: .after(next)))
    }
}

struct JaegerTalkWidgetView: View {
    @Environment(\.widgetFamily) private var family

    var body: some View {
        switch family {
        case .accessoryRectangular:
            HStack(spacing: 6) {
                Image(systemName: "waveform.circle.fill")
                    .font(.title3)
                VStack(alignment: .leading, spacing: 1) {
                    Text("Talk to Jaeger")
                        .font(.headline)
                        .lineLimit(1)
                    Text("Shared voice session")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                }
            }
            .widgetURL(URL(string: "jaeger://voice?door=ios_lock_widget"))
        default:
            ZStack {
                AccessoryWidgetBackground()
                Image(systemName: "waveform")
                    .font(.title3.weight(.semibold))
            }
            .widgetURL(URL(string: "jaeger://voice?door=ios_lock_widget"))
        }
    }
}

struct JaegerTalkWidget: Widget {
    let kind = "JaegerTalkWidget"

    var body: some WidgetConfiguration {
        StaticConfiguration(kind: kind, provider: JaegerTalkProvider()) { _ in
            JaegerTalkWidgetView()
                .containerBackground(.fill.tertiary, for: .widget)
        }
        .configurationDisplayName("Talk to Jaeger")
        .description("Open the shared Jaeger voice session from your Lock Screen.")
        .supportedFamilies([.accessoryCircular, .accessoryRectangular])
    }
}
