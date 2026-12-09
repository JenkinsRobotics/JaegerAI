import XCTest
@testable import JaegerShellCore

final class AccessibilityBridgeTests: XCTestCase {
    func testEffectiveLiquidGlassRespectsReduceTransparency() {
        let normal = AccessibilityDisplayState(
            reduceTransparency: false,
            reduceMotion: false,
            highContrast: false,
            liquidGlassAvailable: true
        )
        XCTAssertTrue(normal.effectiveLiquidGlass)
        XCTAssertEqual(normal.materialMode, .liquidGlass)

        let reduced = AccessibilityDisplayState(
            reduceTransparency: true,
            reduceMotion: true,
            highContrast: true,
            liquidGlassAvailable: true
        )
        XCTAssertFalse(reduced.effectiveLiquidGlass)
        XCTAssertEqual(reduced.materialMode, .solid)

        let sequoia = AccessibilityDisplayState(
            reduceTransparency: false,
            reduceMotion: false,
            highContrast: false,
            liquidGlassAvailable: false
        )
        XCTAssertFalse(sequoia.effectiveLiquidGlass)
        XCTAssertEqual(sequoia.materialMode, .vibrancy)
    }

    func testValuesMapAttributesAndCSSCustomProperties() {
        let state = AccessibilityDisplayState(
            reduceTransparency: true,
            reduceMotion: false,
            highContrast: true,
            liquidGlassAvailable: true
        )
        let values = AccessibilityBridge.values(state)
        XCTAssertEqual(values[AccessibilityBridge.reducedTransparencyAttribute], "true")
        XCTAssertEqual(values[AccessibilityBridge.reducedMotionAttribute], "false")
        XCTAssertEqual(values[AccessibilityBridge.highContrastAttribute], "true")
        XCTAssertEqual(values[AccessibilityBridge.liquidGlassAttribute], "false")
        XCTAssertEqual(values[AccessibilityBridge.reducedTransparencyVar], "1")
        XCTAssertEqual(values[AccessibilityBridge.reducedMotionVar], "0")
        XCTAssertEqual(values[AccessibilityBridge.highContrastVar], "1")
        XCTAssertEqual(values[AccessibilityBridge.liquidGlassVar], "0")
    }

    func testScriptIncludesAttributesCSSVarsAndCustomEvent() {
        let state = AccessibilityDisplayState(
            reduceTransparency: false,
            reduceMotion: true,
            highContrast: false,
            liquidGlassAvailable: true
        )
        let js = AccessibilityBridge.script(state)
        XCTAssertTrue(js.contains("setAttribute('data-reduced-transparency', 'false')"))
        XCTAssertTrue(js.contains("setAttribute('data-reduced-motion', 'true')"))
        XCTAssertTrue(js.contains("setAttribute('data-high-contrast', 'false')"))
        XCTAssertTrue(js.contains("setAttribute('data-liquid-glass', 'true')"))
        XCTAssertTrue(js.contains("'--jaeger-reduced-motion', '1'"))
        XCTAssertTrue(js.contains("'--jaeger-liquid-glass', '1'"))
        XCTAssertTrue(js.contains("CustomEvent('jaeger:accessibility'"))
    }

    func testBridgeDetailSerializesForNativeEvent() {
        let state = AccessibilityDisplayState(
            reduceTransparency: false,
            reduceMotion: false,
            highContrast: true,
            liquidGlassAvailable: true
        )
        let detail = AccessibilityBridge.bridgeDetail(state)
        XCTAssertEqual(detail["type"] as? String, "accessibility.changed")
        XCTAssertEqual(detail["reducedTransparency"] as? Bool, false)
        XCTAssertEqual(detail["reducedMotion"] as? Bool, false)
        XCTAssertEqual(detail["highContrast"] as? Bool, true)
        XCTAssertEqual(detail["liquidGlass"] as? Bool, true)
        XCTAssertEqual(detail["material"] as? String, "liquid-glass")
    }

    func testNativeChromeMaterialFallback() {
        XCTAssertEqual(NativeChromeContract.effectiveMaterial(macOS26OrNewer: true, reduceTransparency: false), .liquidGlass)
        XCTAssertEqual(NativeChromeContract.effectiveMaterial(macOS26OrNewer: false, reduceTransparency: false), .vibrancy)
        XCTAssertEqual(NativeChromeContract.effectiveMaterial(macOS26OrNewer: true, reduceTransparency: true), .solid)
        XCTAssertEqual(NativeChromeContract.materialAttributeValue(.liquidGlass), "liquid-glass")
        XCTAssertEqual(NativeChromeContract.materialAttributeValue(.vibrancy), "vibrancy")
        XCTAssertEqual(NativeChromeContract.materialAttributeValue(.solid), "none")
    }
}
