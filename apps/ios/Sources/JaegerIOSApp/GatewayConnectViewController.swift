import UIKit
import JaegerIOSShellCore

/// Minimal native modal for connecting the iOS/iPadOS thin shell to a self-hosted
/// Jaeger Gateway and switching the home-screen App Icon live.
final class GatewayConnectViewController: UIViewController, UITextFieldDelegate {
    private struct IconChoice {
        let title: String
        let iconName: String? // nil = primary AppIcon (Jenkins Shield White)
    }

    private static let iconChoices: [IconChoice] = [
        IconChoice(title: "Jenkins Shield (White)", iconName: nil),
        IconChoice(title: "Jenkins Shield (Dark)", iconName: "AppIconDark"),
        IconChoice(title: "Jenkins Shield (Blue)", iconName: "AppIconBlue"),
        IconChoice(title: "Ares Spartan (Desert)", iconName: "AppIconAresDesert"),
        IconChoice(title: "Ares Spartan (Crest)", iconName: "AppIconAresCrest"),
    ]

    private let config: GatewayConfig
    private let onConnect: (URL) -> Void

    private let urlField = UITextField()
    private let statusLabel = UILabel()
    private let connectButton = UIButton(type: .system)
    private let cancelButton = UIButton(type: .system)
    private var iconButtons: [(choice: IconChoice, button: UIButton)] = []

    init(config: GatewayConfig, onConnect: @escaping (URL) -> Void) {
        self.config = config
        self.onConnect = onConnect
        super.init(nibName: nil, bundle: nil)
        modalPresentationStyle = .formSheet
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) is not supported") }

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = JaegerShellChrome.background

        let titleLabel = UILabel()
        titleLabel.text = "Gateway & App Icon"
        titleLabel.font = .preferredFont(forTextStyle: .title2)
        titleLabel.adjustsFontForContentSizeCategory = true
        titleLabel.numberOfLines = 0

        let subtitleLabel = UILabel()
        subtitleLabel.text = "Enter your Jaeger Gateway Tailscale HTTPS URL (for example, https://your-mac.tailnet.ts.net:8445)."
        subtitleLabel.font = .preferredFont(forTextStyle: .subheadline)
        subtitleLabel.textColor = .secondaryLabel
        subtitleLabel.adjustsFontForContentSizeCategory = true
        subtitleLabel.numberOfLines = 0

        urlField.borderStyle = .roundedRect
        urlField.keyboardType = .URL
        urlField.autocapitalizationType = .none
        urlField.autocorrectionType = .no
        urlField.returnKeyType = .go
        urlField.clearButtonMode = .whileEditing
        urlField.placeholder = "https://your-mac.tailnet.ts.net:8445"
        urlField.text = config.editableGatewayString()
        urlField.delegate = self

        statusLabel.font = .preferredFont(forTextStyle: .footnote)
        statusLabel.textColor = .systemRed
        statusLabel.numberOfLines = 0
        statusLabel.isHidden = true

        var connectConfig = UIButton.Configuration.filled()
        connectConfig.title = "Connect"
        connectButton.configuration = connectConfig
        connectButton.addTarget(self, action: #selector(handleConnect), for: .touchUpInside)

        var cancelConfig = UIButton.Configuration.plain()
        cancelConfig.title = "Close"
        cancelButton.configuration = cancelConfig
        cancelButton.addTarget(self, action: #selector(handleCancel), for: .touchUpInside)

        let buttons = UIStackView(arrangedSubviews: [cancelButton, connectButton])
        buttons.axis = .horizontal
        buttons.spacing = 12
        buttons.distribution = .fillEqually

        let iconHeader = UILabel()
        iconHeader.text = "App Icon"
        iconHeader.font = .preferredFont(forTextStyle: .headline)
        iconHeader.adjustsFontForContentSizeCategory = true

        let iconStack = UIStackView()
        iconStack.axis = .vertical
        iconStack.spacing = 8

        for (idx, choice) in Self.iconChoices.enumerated() {
            let btn = UIButton(type: .system)
            btn.tag = idx
            btn.contentHorizontalAlignment = .leading
            btn.addTarget(self, action: #selector(handleSelectIcon(_:)), for: .touchUpInside)
            iconButtons.append((choice, btn))
            iconStack.addArrangedSubview(btn)
        }
        refreshIconButtons()

        let stack = UIStackView(arrangedSubviews: [
            titleLabel, subtitleLabel, urlField, statusLabel, buttons, DeviceAccess.controls(self), iconHeader, iconStack,
        ])
        stack.axis = .vertical
        stack.spacing = 14
        stack.setCustomSpacing(24, after: buttons)
        stack.translatesAutoresizingMaskIntoConstraints = false

        let scroll = UIScrollView()
        scroll.translatesAutoresizingMaskIntoConstraints = false
        scroll.addSubview(stack)
        view.addSubview(scroll)

        NSLayoutConstraint.activate([
            scroll.topAnchor.constraint(equalTo: view.safeAreaLayoutGuide.topAnchor),
            scroll.bottomAnchor.constraint(equalTo: view.safeAreaLayoutGuide.bottomAnchor),
            scroll.leadingAnchor.constraint(equalTo: view.safeAreaLayoutGuide.leadingAnchor),
            scroll.trailingAnchor.constraint(equalTo: view.safeAreaLayoutGuide.trailingAnchor),

            stack.topAnchor.constraint(equalTo: scroll.contentLayoutGuide.topAnchor, constant: 24),
            stack.bottomAnchor.constraint(equalTo: scroll.contentLayoutGuide.bottomAnchor, constant: -24),
            stack.leadingAnchor.constraint(equalTo: scroll.frameLayoutGuide.leadingAnchor, constant: 24),
            stack.trailingAnchor.constraint(equalTo: scroll.frameLayoutGuide.trailingAnchor, constant: -24),
        ])
    }

    private func refreshIconButtons() {
        let current = UIApplication.shared.alternateIconName
        for (choice, btn) in iconButtons {
            let active = (choice.iconName == current)
            var cfg = active ? UIButton.Configuration.tinted() : UIButton.Configuration.gray()
            cfg.title = active ? "✓  \(choice.title)" : choice.title
            cfg.cornerStyle = .medium
            btn.configuration = cfg
        }
    }

    @objc private func handleSelectIcon(_ sender: UIButton) {
        guard sender.tag >= 0, sender.tag < Self.iconChoices.count else { return }
        let choice = Self.iconChoices[sender.tag]
        guard UIApplication.shared.supportsAlternateIcons else { return }
        UIApplication.shared.setAlternateIconName(choice.iconName) { [weak self] error in
            DispatchQueue.main.async {
                if let error {
                    self?.statusLabel.isHidden = false
                    self?.statusLabel.text = "Could not switch icon: \(error.localizedDescription)"
                } else {
                    self?.statusLabel.isHidden = true
                    self?.refreshIconButtons()
                }
            }
        }
    }

    func textFieldShouldReturn(_ textField: UITextField) -> Bool {
        handleConnect()
        return true
    }

    @objc private func handleConnect() {
        let raw = urlField.text ?? ""
        do {
            let resolved = try config.saveGateway(raw)
            statusLabel.isHidden = true
            dismiss(animated: true) { [onConnect] in
                onConnect(resolved)
            }
        } catch let error as GatewayURL.ValidationError {
            statusLabel.isHidden = false
            switch error {
            case .loopbackOnRemoteClient:
                statusLabel.text = "This address points to this device. Use your Mac’s HTTPS Gateway address."
            case .insecureRemoteHost:
                statusLabel.text = "Remote Gateways must use https:// (for example, over Tailscale Serve)."
            case .embeddedCredentials:
                statusLabel.text = "Do not include a username or password in the URL."
            default:
                statusLabel.text = "Enter a valid Gateway URL (https://your-mac.tailnet.ts.net:8445)."
            }
        } catch {
            statusLabel.isHidden = false
            statusLabel.text = error.localizedDescription
        }
    }

    @objc private func handleCancel() {
        dismiss(animated: true)
    }
}
