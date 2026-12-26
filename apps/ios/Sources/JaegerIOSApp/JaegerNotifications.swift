import Foundation
import UserNotifications

/// Lightweight local notification helper for agent approval requests and
/// completed background runs when Jaeger is not in the foreground.
enum JaegerNotifications {
    static func requestAuthorizationIfNeeded() {
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge]) { _, _ in }
    }

    static func post(title: String, body: String) {
        let content = UNMutableNotificationContent()
        content.title = title.isEmpty ? "Jaeger" : title
        content.body = body
        content.sound = .default
        let request = UNNotificationRequest(
            identifier: "jaeger-\(UUID().uuidString)",
            content: content,
            trigger: nil
        )
        UNUserNotificationCenter.current().add(request, withCompletionHandler: nil)
    }
}
