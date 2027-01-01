import UserNotifications
import UIKit
import JaegerIOSShellCore

@main
final class JaegerAppDelegate: UIResponder, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions options: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
        UNUserNotificationCenter.current().delegate = self
        return true
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler completion: @escaping () -> Void) {
        defer { completion() }
        if let sid = response.notification.request.content.userInfo["review"] as? String,
           let link = JaegerActivityAttributes.reviewURL(sid) { UIApplication.shared.open(link) }
    }

    func application(_ application: UIApplication,
                     configurationForConnecting connectingSceneSession: UISceneSession,
                     options: UIScene.ConnectionOptions) -> UISceneConfiguration {
        let configuration = UISceneConfiguration(name: "Jaeger", sessionRole: connectingSceneSession.role)
        configuration.delegateClass = JaegerSceneDelegate.self
        return configuration
    }
}

final class JaegerSceneDelegate: UIResponder, UIWindowSceneDelegate {
    var window: UIWindow?
    private let lock = SceneLock()
    private var pending: URL?

    func sceneWillResignActive(_ scene: UIScene) {
        if let scene = scene as? UIWindowScene { lock.shield(scene) }
    }

    func sceneDidEnterBackground(_ scene: UIScene) { lock.background() }
    func sceneDidBecomeActive(_ scene: UIScene) { lock.activate() }

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession,
               options connectionOptions: UIScene.ConnectionOptions) {
        guard let windowScene = scene as? UIWindowScene else { return }
        let raw = Bundle.main.object(forInfoDictionaryKey: "JaegerGatewayURL") as? String
        let config = GatewayConfig(defaultRaw: raw)
        let gateway: URL
        do {
            gateway = try config.activeGatewayURL()
        } catch {
            fatalError("Jaeger iOS needs a valid Gateway URL (http on loopback, https elsewhere).")
        }
        let window = UIWindow(windowScene: windowScene)
        window.backgroundColor = JaegerShellChrome.background
        let controller = JaegerWebViewController(gateway: gateway, config: config)
        self.window = window
        pending = connectionOptions.urlContexts.first?.url
        lock.setup(scene: windowScene) { [weak self, weak window] in
            guard let self, let window else { return }
            if window.rootViewController == nil { window.rootViewController = controller }
            window.makeKeyAndVisible()
            ShortcutInbox.drain(controller)
            if let url = self.pending {
                self.pending = nil
                controller.handleDeepLink(url)
            }
        }
    }

    func scene(_ scene: UIScene, openURLContexts contexts: Set<UIOpenURLContext>) {
        guard let url = contexts.first?.url else { return }
        if lock.covered { pending = url; return }
        (window?.rootViewController as? JaegerWebViewController)?.handleDeepLink(url)
    }
}
