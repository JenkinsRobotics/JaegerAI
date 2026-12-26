import JaegerIOSShellCore
import UIKit
import UniformTypeIdentifiers

/// Lightweight iOS/iPadOS Share Extension that captures a shared URL or text snippet
/// from Safari or any other app into `JaegerSharedStore` so Jaeger can open it in chat.
final class ShareViewController: UIViewController {
    override func viewDidAppear(_ animated: Bool) {
        super.viewDidAppear(animated)
        extractAndSave()
    }

    private func extractAndSave() {
        guard let items = extensionContext?.inputItems as? [NSExtensionItem] else {
            finish()
            return
        }
        let providers = items.compactMap(\.attachments).flatMap { $0 }
        let group = DispatchGroup()
        var capturedURL: String?
        var capturedText: String?

        for provider in providers {
            if capturedURL == nil && provider.hasItemConformingToTypeIdentifier(UTType.url.identifier) {
                group.enter()
                provider.loadItem(forTypeIdentifier: UTType.url.identifier, options: nil) { item, _ in
                    if let url = item as? URL {
                        capturedURL = url.absoluteString
                    }
                    group.leave()
                }
            } else if capturedText == nil && provider.hasItemConformingToTypeIdentifier(UTType.plainText.identifier) {
                group.enter()
                provider.loadItem(forTypeIdentifier: UTType.plainText.identifier, options: nil) { item, _ in
                    if let text = item as? String {
                        capturedText = text
                    }
                    group.leave()
                }
            }
        }

        group.notify(queue: .main) { [weak self] in
            if capturedText != nil || capturedURL != nil {
                JaegerSharedStore.saveSharedCapture(
                    JaegerSharedStore.SharedCapture(text: capturedText, url: capturedURL)
                )
            }
            self?.finish()
        }
    }

    private func finish() {
        extensionContext?.completeRequest(returningItems: nil, completionHandler: nil)
    }
}
