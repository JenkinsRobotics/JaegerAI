import Foundation
import UserNotifications

/// Consume only fixed Jump Watch events. The monitor retains its fallback until acknowledged.
final class JumpAlerts: NSObject, UNUserNotificationCenterDelegate {
    static let shared = JumpAlerts()
    private let folder = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Library/Application Support/AlphaJumpWatch")
    private var busy = false

    func start() {
        guard FileManager.default.fileExists(atPath: folder.appendingPathComponent("check.sh").path) else { return }
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        center.requestAuthorization(options: [.alert, .sound]) { allowed, _ in
            guard allowed else { return }
            DispatchQueue.main.async {
                let timer = Timer.scheduledTimer(withTimeInterval: 3, repeats: true) { _ in self.poll() }
                timer.tolerance = 0.5
                self.poll()
            }
        }
    }

    static func message(_ event: String) -> String? {
        switch event {
        case "down": return "No Jump Desktop heartbeat for eight minutes. Check remote access."
        case "up": return "Jump Desktop’s heartbeat has returned."
        case "test": return "Jump Desktop notification test."
        default: return nil
        }
    }

    private func poll() {
        let pending = folder.appendingPathComponent("pending")
        guard !busy, let event = try? String(contentsOf: pending, encoding: .utf8),
              let body = Self.message(event) else { return }
        busy = true
        let content = UNMutableNotificationContent()
        content.title = "Remote Access"
        content.body = body
        content.sound = .default
        let request = UNNotificationRequest(identifier: "jump-watch-" + event, content: content, trigger: nil)
        UNUserNotificationCenter.current().add(request) { error in
            DispatchQueue.main.async {
                defer { self.busy = false }
                if error == nil, (try? String(contentsOf: pending, encoding: .utf8)) == event {
                    try? FileManager.default.removeItem(at: pending)
                }
            }
        }
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler([.banner, .sound])
    }
}
