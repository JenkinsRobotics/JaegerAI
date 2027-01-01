import Foundation
import UserNotifications

/// Lightweight local notification helper for agent approval requests and
/// completed background runs when Jaeger is not in the foreground.
enum JaegerNotifications {
    static func requestAuthorizationIfNeeded() {
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge]) { _, _ in }
    }

    static func clear(_ session: String) {
        let key = ["jaeger-review-" + session]
        let center = UNUserNotificationCenter.current()
        center.removePendingNotificationRequests(withIdentifiers: key)
        center.removeDeliveredNotifications(withIdentifiers: key)
    }

    static func review(_ session: String) {
        let content = UNMutableNotificationContent()
        content.title = "Jaeger needs approval"
        content.body = "Open the conversation to review the request."
        content.userInfo = ["review": session]
        content.sound = .default
        UNUserNotificationCenter.current().add(UNNotificationRequest(
            identifier: "jaeger-review-" + session, content: content, trigger: nil))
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
