import AppKit

struct SceneSettings: Decodable {
    let menu, desktop, motion: Bool
    let low_power: Bool?
    let menu_size, menu_opacity, desktop_size, desktop_opacity: Int?

    // Pre-display-settings Gateways can still send the original three switches.
    private func size(_ width: CGFloat, _ percent: Int?) -> NSSize {
        let w = width * CGFloat(min(140, max(60, percent ?? 100))) / 100
        return NSSize(width: w, height: w * 2 / 3)
    }

    private func alpha(_ percent: Int) -> CGFloat {
        CGFloat(min(100, max(10, percent))) / 100
    }

    var menuSize: NSSize { size(240, menu_size) }
    var menuAlpha: CGFloat { alpha(menu_opacity ?? 100) }
    var desktopSize: NSSize { size(210, desktop_size) }
    var desktopAlpha: CGFloat { alpha(desktop_opacity ?? 90) }
}

@MainActor
final class SceneViews: NSObject {
    private let miniature = NSMenuItem()
    private let floating = NSMenuItem()
    private let dashboard = NSMenuItem()
    var onChange: (([String: Bool]) -> Void)?
    var onDashboard: (() -> Void)?

    func install(_ parent: NSMenu) {
        let item = parent.addItem(withTitle: "Views", action: nil, keyEquivalent: "")
        let views = NSMenu(title: item.title)
        item.submenu = views
        miniature.title = "Miniature Scene"
        floating.title = "Floating Companion"
        dashboard.title = "Activity Dashboard…"
        for choice in [miniature, floating, dashboard] {
            choice.target = self
            views.addItem(choice)
        }
        dashboard.action = #selector(openDashboard)
        update(nil)
    }

    func update(_ settings: SceneSettings?) {
        miniature.state = settings?.menu == true ? .on : .off
        floating.state = settings?.desktop == true ? .on : .off
        miniature.action = settings == nil ? nil : #selector(toggle(_:))
        floating.action = settings == nil ? nil : #selector(toggle(_:))
    }

    @objc private func toggle(_ item: NSMenuItem) {
        guard item === miniature || item === floating else { return }
        onChange?([item === miniature ? "menu" : "desktop": item.state != .on])
    }

    @objc private func openDashboard() { onDashboard?() }
}
