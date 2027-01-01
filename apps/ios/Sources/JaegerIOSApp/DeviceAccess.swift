import UIKit
import LocalAuthentication
import JaegerIOSShellCore

/// The login stays in the default WebKit store. The only persisted identifier
/// here is a random local display code. It cannot be presented as a credential.
@MainActor enum DeviceAccess {
    static let label: String = {
        let key = DeviceItem(.host, key: "device-code.v1")
        let value = key.read().flatMap { String(data: $0, encoding: .utf8) }
        let code = value ?? String(UUID().uuidString.prefix(8))
        if value == nil { key.write(Data(code.utf8)) }
        return (UIDevice.current.userInterfaceIdiom == .pad ? "iPad-" : "iPhone-") + code
    }()
    static var required: Bool {
        get { UserDefaults.standard.bool(forKey: "requireDeviceUnlock") }
        set { UserDefaults.standard.set(newValue, forKey: "requireDeviceUnlock") }
    }

    static func controls(_ owner: UIViewController) -> UIView {
        let button = UIButton(type: .system)
        button.setTitle(required ? "Turn off app lock" : "Enable Face ID, Touch ID or passcode", for: .normal)
        button.addAction(UIAction { [weak button, weak owner] _ in
            let enabled = !required
            LAContext().evaluatePolicy(.deviceOwnerAuthentication, localizedReason: "Change Jaeger app lock") { ok, _ in
                DispatchQueue.main.async {
                    guard let button, let owner else { return }
                    if ok {
                        required = enabled
                        button.setTitle(enabled ? "Turn off app lock" : "Enable Face ID, Touch ID or passcode", for: .normal)
                    } else if owner.presentedViewController == nil {
                        let alert = UIAlertController(title: "App lock unchanged", message: "Authenticate on this device to change the lock.", preferredStyle: .alert)
                        alert.addAction(UIAlertAction(title: "OK", style: .default))
                        owner.present(alert, animated: true)
                    }
                }
            }
        }, for: .touchUpInside)
        let info = UILabel()
        info.text = "This device · " + label + "\nJaeger remembers your session until it expires or you sign out."
        info.font = .preferredFont(forTextStyle: .footnote)
        info.numberOfLines = 0
        let stack = UIStackView(arrangedSubviews: [info, button])
        stack.axis = .vertical
        return stack
    }
}

/// Cover the whole scene (including any presented sheets) before snapshots.
/// A cancelled authentication leaves a visible retry button.
@MainActor final class SceneLock {
    private var cover: UIWindow?
    private var context: LAContext?
    private var locked = true
    private var resume: (() -> Void)?

    func setup(scene: UIWindowScene, resume: @escaping () -> Void) {
        self.resume = resume
        if DeviceAccess.required { shield(scene) } else { reveal() }
    }

    func shield(_ scene: UIWindowScene) {
        guard DeviceAccess.required, cover == nil else { return }
        let window = UIWindow(windowScene: scene)
        let controller = UIViewController()
        let button = UIButton(type: .system)
        button.configuration = .filled()
        button.setTitle("Unlock Jaeger", for: .normal)
        button.addAction(UIAction { [weak self] _ in self?.activate() }, for: .touchUpInside)
        button.translatesAutoresizingMaskIntoConstraints = false
        controller.view.backgroundColor = .systemBackground
        controller.view.addSubview(button)
        NSLayoutConstraint.activate([button.centerXAnchor.constraint(equalTo: controller.view.centerXAnchor),
                                     button.centerYAnchor.constraint(equalTo: controller.view.centerYAnchor)])
        window.rootViewController = controller
        window.windowLevel = .alert + 1
        cover = window
        window.makeKeyAndVisible()
    }

    func background() {
        locked = true
        context?.invalidate()
        context = nil
    }

    func activate() {
        guard locked && DeviceAccess.required else { reveal(); return }
        guard context == nil else { return }
        let auth = LAContext()
        context = auth
        auth.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: "Unlock your Jaeger session") { [weak self] ok, _ in
            DispatchQueue.main.async {
                guard let self, self.context === auth else { return }
                self.context = nil
                if ok { self.reveal() }
            }
        }
    }

    var covered: Bool { cover != nil }
    private func reveal() {
        locked = false
        cover?.isHidden = true
        cover = nil
        resume?()
    }
}
