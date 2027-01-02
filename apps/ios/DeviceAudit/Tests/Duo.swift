import XCTest

/// Tests the installed app in place. No application target, prompts or account changes.
final class Duo: XCTestCase {
    let app = XCUIApplication(bundleIdentifier: "com.jenkinsrobotics.jaeger.ios")

    override func setUpWithError() throws {
        continueAfterFailure = false
        // Never take the phone away from another app during a scheduled audit.
        XCTAssertEqual(app.state, .runningForeground, "Open Jaeger before testing")
        XCTAssertTrue(app.wait(for: .runningForeground, timeout: 10))
        XCTAssertTrue(app.webViews.firstMatch.waitForExistence(timeout: 15))
    }

    private func capture(_ name: String) {
        XCTAssertEqual(app.state, .runningForeground)
        let shot = XCTAttachment(screenshot: app.screenshot())
        shot.name = name
        shot.lifetime = .keepAlways
        add(shot)
        let frame = app.frame
        print("JAEGER_CHECK \(name) \(Int(frame.width))x\(Int(frame.height))")
    }

    private func button(_ label: String) -> XCUIElement { app.buttons[label].firstMatch }

    private func reach(_ element: XCUIElement) {
        XCTAssertTrue(element.waitForExistence(timeout: 5))
        XCTAssertTrue(element.wait(for: \.isHittable, toEqual: true, timeout: 5))
        XCTAssertTrue(element.isEnabled)
    }

    // One build, one temporary runner, one local evidence bundle.
    func testCover() {
        reach(button("Agents and Group chats"))
        testNavigation()
        testKeyboard()
        testModels()
    }

    func testScreen() {
        capture("Jaeger")
    }

    private func both(_ check: (String) -> Void) {
        let device = XCUIDevice.shared
        let original = device.orientation
        defer {
            if original.isPortrait || original.isLandscape { device.orientation = original }
        }
        for orientation in [UIDeviceOrientation.portrait, .landscapeRight] {
            device.orientation = orientation
            let wide = orientation.isLandscape
            let shape = NSPredicate { _, _ in
                let frame = self.app.frame
                return (frame.width > frame.height) == wide
            }
            let changed = XCTNSPredicateExpectation(predicate: shape, object: app)
            XCTAssertEqual(XCTWaiter.wait(for: [changed], timeout: 6), .completed)
            check(wide ? "Landscape" : "Portrait")
            XCTAssertEqual(app.frame.width > app.frame.height, wide, "Rotation changed during check")
        }
    }

    func testNavigation() {
        both { side in
            for name in ["Home", "Work", "Library", "Agents", "Automations", "Extensions", "Chats"] {
                let open = button("Open menu")
                let close = button("Close navigation")
                if !close.exists {
                    reach(open)
                    open.tap()
                }
                reach(close)
                let target = button(name)
                XCTAssertTrue(target.waitForExistence(timeout: 3))
                if !target.isHittable {
                    if target.frame.minY < 32 { close.swipeDown() } else { close.swipeUp() }
                }
                reach(target)
                target.tap()
                XCTAssertTrue(close.waitForNonExistence(timeout: 4))
                let expected: XCUIElement
                switch name {
                case "Home": expected = button("Personalities and Faces")
                case "Chats": expected = button("Agents and Group chats")
                default: expected = button("Open " + name.lowercased() + " navigation")
                }
                reach(expected)
                XCTAssertEqual(app.frame.width > app.frame.height, side == "Landscape")
                capture(side + name)
            }
        }
    }

    func testModels() {
        reach(button("Agents and Group chats"))
        let direct = button("Switch model")
        if direct.exists && direct.isHittable {
            direct.tap()
        } else {
            let plus = button("Add files or options")
            if plus.exists && plus.isHittable {
                plus.tap()
            } else {
                let field = app.textViews.firstMatch
                reach(field)
                XCTAssertGreaterThan(field.frame.minX, 48)
                field.coordinate(withNormalizedOffset: CGVector(dx: 0, dy: 0.5))
                    .withOffset(CGVector(dx: -24, dy: 0)).tap()
            }
            let model = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "Model ·")).firstMatch
            reach(model)
            model.tap()
        }
        reach(button("Refresh models"))
        capture("ModelChooser")
    }

    func testKeyboard() {
        var defects = [String]()
        both { side in
            let field = app.textViews.firstMatch
            reach(button("Agents and Group chats"))
            reach(field)
            field.tap()
            let keyboard = app.keyboards.firstMatch
            XCTAssertTrue(keyboard.waitForExistence(timeout: 4))
            let done = app.toolbars.buttons["Done"].firstMatch
            defer { if done.exists && done.isHittable { done.tap() } }
            let key = keyboard.keys.firstMatch
            reach(key)
            let visible = NSPredicate { _, _ in
                let area = self.app.frame
                let top = done.exists ? min(done.frame.minY, keyboard.frame.minY) : keyboard.frame.minY
                return area.contains(field.frame) && top <= area.maxY && field.frame.maxY <= top && field.isHittable
            }
            let focused = XCTNSPredicateExpectation(predicate: visible, object: field)
            let visibleNow = XCTWaiter.wait(for: [focused], timeout: 3) == .completed
            capture(side + "Keyboard")
            if !visibleNow || !visible.evaluate(with: field) { defects.append(side) }
        }
        XCTAssertTrue(defects.isEmpty, "Input hidden by software keyboard in \(defects)")
    }
}
