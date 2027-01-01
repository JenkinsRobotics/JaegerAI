#if DEBUG
import UIKit
import WebKit
import JaegerIOSShellCore

/// Opt-in device check. Never export page content, hostnames, tokens or account names.
@MainActor enum MobileCheck {
    static func record(_ web: WKWebView, gateway: URL) {
        guard ProcessInfo.processInfo.arguments.contains("--jaeger-device-check"),
              let page = web.url, GatewayURL.isSameOrigin(page, as: gateway) else { return }
        let source = """
        if (document.querySelector("input[type=password]")) return {authenticated:false,loginForm:true,https:location.protocol==="https:",rendered:true};
        const response = await fetch('/health', {credentials:'same-origin',cache:'no-store'});
        const data = await response.json();
        return {authenticated: !!data.account_name, loginForm: !!document.querySelector('input[type=password]'),
                https: location.protocol === 'https:', rendered: !!document.body.childElementCount};
        """
        web.callAsyncJavaScript(source, arguments: [:], in: nil, in: .defaultClient) { result in
            guard case .success(let values) = result, var flags = values as? [String:Bool],
                  web.url == page else { return }
            flags["persistent"] = web.configuration.websiteDataStore.isPersistent
            flags["bundledGateway"] = (Bundle.main.object(forInfoDictionaryKey: "JaegerGatewayURL") as? String)
                .flatMap(URL.init(string:)).map { GatewayURL.isSameOrigin($0, as: page) } ?? false
            flags["keychain"] = DeviceItem(.host, key: "device-code.v1").read() != nil
            guard let run = ProcessInfo.processInfo.arguments.compactMap(UUID.init(uuidString:)).first else { return }
            let receipt = URL.cachesDirectory.appending(path: "mobile-" + run.uuidString + ".json")
            try? JSONEncoder().encode(flags).write(to: receipt, options: [.atomic, .completeFileProtection])
        }
    }
}
#endif
