// JaegerShellCore: pure Swift 6 contract bridging macOS display accessibility flags
// (Reduce Transparency, Reduce Motion, Increase Contrast) and Liquid Glass availability
// into WKWebView attributes, CSS custom properties, and `jaeger:native` events.
import Foundation

public struct AccessibilityDisplayState: Equatable, Sendable {
    public let reduceTransparency: Bool
    public let reduceMotion: Bool
    public let highContrast: Bool
    public let liquidGlassAvailable: Bool

    public init(
        reduceTransparency: Bool,
        reduceMotion: Bool,
        highContrast: Bool = false,
        liquidGlassAvailable: Bool = false
    ) {
        self.reduceTransparency = reduceTransparency
        self.reduceMotion = reduceMotion
        self.highContrast = highContrast
        self.liquidGlassAvailable = liquidGlassAvailable
    }

    public var effectiveLiquidGlass: Bool {
        liquidGlassAvailable && !reduceTransparency
    }

    public var materialMode: NativeChromeContract.ChromeMaterialMode {
        NativeChromeContract.effectiveMaterial(
            macOS26OrNewer: liquidGlassAvailable,
            reduceTransparency: reduceTransparency
        )
    }
}

public enum AccessibilityBridge {
    public static let reducedTransparencyAttribute = "data-reduced-transparency"
    public static let reducedMotionAttribute = "data-reduced-motion"
    public static let highContrastAttribute = "data-high-contrast"
    public static let liquidGlassAttribute = "data-liquid-glass"

    public static let reducedTransparencyVar = "--jaeger-reduced-transparency"
    public static let reducedMotionVar = "--jaeger-reduced-motion"
    public static let highContrastVar = "--jaeger-high-contrast"
    public static let liquidGlassVar = "--jaeger-liquid-glass"

    public static let accessibilityEventName = "jaeger:accessibility"
    public static let bridgeEventType = "accessibility.changed"

    public static func values(_ state: AccessibilityDisplayState) -> [String: String] {
        [
            reducedTransparencyAttribute: state.reduceTransparency ? "true" : "false",
            reducedMotionAttribute: state.reduceMotion ? "true" : "false",
            highContrastAttribute: state.highContrast ? "true" : "false",
            liquidGlassAttribute: state.effectiveLiquidGlass ? "true" : "false",
            reducedTransparencyVar: state.reduceTransparency ? "1" : "0",
            reducedMotionVar: state.reduceMotion ? "1" : "0",
            highContrastVar: state.highContrast ? "1" : "0",
            liquidGlassVar: state.effectiveLiquidGlass ? "1" : "0",
        ]
    }

    public static func bridgeDetail(_ state: AccessibilityDisplayState) -> [String: Any] {
        [
            "type": bridgeEventType,
            "reducedTransparency": state.reduceTransparency,
            "reducedMotion": state.reduceMotion,
            "highContrast": state.highContrast,
            "liquidGlass": state.effectiveLiquidGlass,
            "material": state.materialMode.rawValue,
        ]
    }

    /// Document-start and live-update script syncing macOS accessibility flags into `<html>` and CSS vars.
    public static func script(_ state: AccessibilityDisplayState) -> String {
        let rt = state.reduceTransparency ? "true" : "false"
        let rm = state.reduceMotion ? "true" : "false"
        let hc = state.highContrast ? "true" : "false"
        let lg = state.effectiveLiquidGlass ? "true" : "false"
        let rtNum = state.reduceTransparency ? "1" : "0"
        let rmNum = state.reduceMotion ? "1" : "0"
        let hcNum = state.highContrast ? "1" : "0"
        let lgNum = state.effectiveLiquidGlass ? "1" : "0"
        return """
        (() => {
          const d = document.documentElement;
          d.setAttribute('\(reducedTransparencyAttribute)', '\(rt)');
          d.setAttribute('\(reducedMotionAttribute)', '\(rm)');
          d.setAttribute('\(highContrastAttribute)', '\(hc)');
          d.setAttribute('\(liquidGlassAttribute)', '\(lg)');
          d.style.setProperty('\(reducedTransparencyVar)', '\(rtNum)');
          d.style.setProperty('\(reducedMotionVar)', '\(rmNum)');
          d.style.setProperty('\(highContrastVar)', '\(hcNum)');
          d.style.setProperty('\(liquidGlassVar)', '\(lgNum)');
          window.dispatchEvent(new CustomEvent('\(accessibilityEventName)', {
            detail: {
              reducedTransparency: \(rt),
              reducedMotion: \(rm),
              highContrast: \(hc),
              liquidGlass: \(lg),
              material: '\(state.materialMode.rawValue)'
            }
          }));
        })();
        """
    }
}
