import AppKit
import WebKit

/// Local folder chooser only. It never creates a grant or takes a path from JavaScript.
@MainActor
final class ProjectPicker: NSObject, WKScriptMessageHandlerWithReply {
    private struct Health: Decodable {
        let service: String
        let workspace: String
    }

    private let gateway: URL
    private let stateDirectory: URL?
    private var presenting = false
    private var gesture: TimeInterval = -.infinity
    private var monitor: Any?

    init(gateway: URL, stateDirectory: URL? = nil) {
        self.stateDirectory = stateDirectory
        self.gateway = gateway
    }

    func install(in view: WKWebView) {
        guard ["127.0.0.1", "localhost", "::1", "[::1]"].contains(gateway.host ?? "") else { return }
        view.configuration.userContentController.addScriptMessageHandler(self, contentWorld: .page, name: "jaegerProject")
        monitor = NSEvent.addLocalMonitorForEvents(matching: [.leftMouseUp, .keyDown]) { [weak self, weak view] event in
            if let window = view?.window, event.window === window && window.isKeyWindow {
                self?.gesture = event.timestamp
            }
            return event
        }
    }

    deinit {
        if let monitor { NSEvent.removeMonitor(monitor) }
    }

    private static let restrictedNames: Set<String> = [
        ".ssh", ".aws", ".gnupg", ".kube", ".jaeger", ".git",
    ]

    static func accepts(_ folder: URL, root: URL) -> Bool {
        let path = folder.path
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        guard folder.isFileURL,
              path != "/",
              path != home,
              folder.resolvingSymlinksInPath().path == path else { return false }
        let components = folder.pathComponents.map { $0.lowercased() }
        if components.contains(where: { restrictedNames.contains($0) }) { return false }
        var directory: ObjCBool = false
        return FileManager.default.fileExists(atPath: path, isDirectory: &directory) && directory.boolValue
    }

    private func projectRoot() async throws -> URL {
        var request = URLRequest(url: gateway.appendingPathComponent("health"),
                                 cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 5)
        LocalServices.authorize(&request, stateDirectory: stateDirectory)
        let (data, response) = try await URLSession.shared.data(for: request)
        guard (response as? HTTPURLResponse)?.statusCode == 200, response.url == request.url else {
            throw URLError(.badServerResponse)
        }
        let health = try JSONDecoder().decode(Health.self, from: data)
        let root = URL(fileURLWithPath: health.workspace, isDirectory: true)
        guard health.service == "jaeger-gateway", health.workspace.hasPrefix("/"), Self.accepts(root, root: root) else {
            throw URLError(.fileDoesNotExist)
        }
        return root
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage,
                               replyHandler: @escaping @MainActor (Any?, String?) -> Void) {
        let origin = message.frameInfo.securityOrigin
        guard !presenting, message.frameInfo.isMainFrame, let view = message.webView,
              let window = view.window, window.isKeyWindow, window.attachedSheet == nil,
              origin.protocol == gateway.scheme, origin.host == gateway.host, origin.port == gateway.port,
              ProcessInfo.processInfo.systemUptime - gesture < 3,
              let options = message.body as? [String: Bool], options.count == 1,
              let multiple = options["multiple"] else {
            replyHandler(nil, "Choose a project from the active local workbench.")
            return
        }
        gesture = -.infinity
        presenting = true
        Task { @MainActor in
            defer { presenting = false }
            guard let root = try? await projectRoot(), window.isKeyWindow, window.attachedSheet == nil,
                  view.url?.host == gateway.host, view.url?.scheme == gateway.scheme, view.url?.port == gateway.port else {
                replyHandler(nil, "The workspace is unavailable. Check the Gateway and retry.")
                return
            }
            let panel = NSOpenPanel()
            panel.directoryURL = root
            panel.canChooseFiles = false
            panel.canChooseDirectories = true
            panel.canCreateDirectories = false
            panel.allowsMultipleSelection = multiple
            panel.resolvesAliases = false
            panel.prompt = "Choose"
            panel.message = "Choose a project folder on this Mac."
            guard await panel.beginSheetModal(for: window) == .OK else {
                replyHandler([], nil)
                return
            }
            guard panel.urls.allSatisfy({ Self.accepts($0, root: root) }) else {
                replyHandler(nil, "Choose a project folder (not your home directory, root, or restricted credential folders).")
                return
            }
            replyHandler(panel.urls.map(\.path), nil)
        }
    }
}
