import Foundation

/// Jaeger design tokens v1.0.0 — shell chrome colours only.
///
/// `packages/jaeger-design-tokens` is not on `0.0.9-dev` yet. When it lands,
/// replace these constants with the generated `JaegerTokens.swift` / `JaegerTheme`
/// values (same hex values: light `#fcfcfc`, dark `#121212`). Nothing else in the
/// shell hard-codes a background colour.
public enum JaegerThemeTokens {
    public static let version = "1.0.0"

    /// Light splash / window / under-page background.
    public static let lightBackgroundHex = "#fcfcfc"
    /// Dark splash / window / under-page background.
    public static let darkBackgroundHex = "#121212"

    public enum Appearance: String, Sendable {
        case light, dark
    }

    public static func backgroundHex(for appearance: Appearance) -> String {
        appearance == .dark ? darkBackgroundHex : lightBackgroundHex
    }

    /// Parses `#rrggbb` into 0...1 sRGB components. Returns nil for malformed input.
    public static func rgb(_ hex: String) -> (red: Double, green: Double, blue: Double)? {
        var value = hex
        if value.hasPrefix("#") { value.removeFirst() }
        guard value.count == 6, let number = UInt32(value, radix: 16) else { return nil }
        return (
            Double((number >> 16) & 0xff) / 255.0,
            Double((number >> 8) & 0xff) / 255.0,
            Double(number & 0xff) / 255.0
        )
    }
}
