import UIKit
import JaegerIOSShellCore

@main
final class JaegerAppDelegate: UIResponder, UIApplicationDelegate {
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

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession,
               options connectionOptions: UIScene.ConnectionOptions) {
        guard let windowScene = scene as? UIWindowScene else { return }
        let raw = Bundle.main.object(forInfoDictionaryKey: "JaegerGatewayURL") as? String
        let config = GatewayConfig.withICloudSync(defaultRaw: raw)
        let gateway: URL
        do {
            gateway = try config.activeGatewayURL()
        } catch {
            fatalError("Jaeger iOS needs a valid Gateway URL (http on loopback, https elsewhere).")
        }
        let window = UIWindow(windowScene: windowScene)
        window.backgroundColor = JaegerShellChrome.background
        let controller = JaegerWebViewController(gateway: gateway, config: config)
        window.rootViewController = controller
        window.makeKeyAndVisible()
        self.window = window
        if let url = connectionOptions.urlContexts.first?.url {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) {
                controller.handleDeepLink(url)
            }
        }
    }

    func scene(_ scene: UIScene, openURLContexts URLContexts: Set<UIOpenURLContext>) {
        guard let url = URLContexts.first?.url,
              let controller = window?.rootViewController as? JaegerWebViewController else { return }
        controller.handleDeepLink(url)
    }
}
