import Foundation
import UIKit

/// Advertises the active Jaeger session over Apple Handoff (`NSUserActivity`)
/// so the user can continue the same session seamlessly on their Mac.
@MainActor
final class JaegerHandoffManager {
    static let activityType = "com.jenkinsrobotics.jaeger.session"
    private var currentActivity: NSUserActivity?

    func update(sessionId: String, title: String, gateway: URL, responder: UIResponder) {
        let activity = NSUserActivity(activityType: Self.activityType)
        activity.title = title.isEmpty ? "Jaeger Session" : title
        activity.isEligibleForHandoff = true
        activity.isEligibleForSearch = true
        activity.userInfo = ["sessionId": sessionId]
        var comps = URLComponents(url: gateway, resolvingAgainstBaseURL: false)
        comps?.fragment = "/chat/\(sessionId)"
        activity.webpageURL = comps?.url ?? gateway
        responder.userActivity = activity
        activity.becomeCurrent()
        currentActivity = activity
    }
}
