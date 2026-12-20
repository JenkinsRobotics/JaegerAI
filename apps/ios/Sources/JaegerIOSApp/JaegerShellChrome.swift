import UIKit
import JaegerIOSShellCore

/// Dynamic dark/light chrome colours from the Jaeger tokens (`#fcfcfc` / `#121212`).
enum JaegerShellChrome {
    static let background = UIColor { traits in
        color(for: traits.userInterfaceStyle == .dark ? .dark : .light)
    }

    static func color(for appearance: JaegerThemeTokens.Appearance) -> UIColor {
        let hex = JaegerThemeTokens.backgroundHex(for: appearance)
        guard let c = JaegerThemeTokens.rgb(hex) else { return .systemBackground }
        return UIColor(red: c.red, green: c.green, blue: c.blue, alpha: 1)
    }

    static func appearance(for traits: UITraitCollection) -> JaegerThemeTokens.Appearance {
        traits.userInterfaceStyle == .dark ? .dark : .light
    }
}
