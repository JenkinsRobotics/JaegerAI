import AppKit

@main
@MainActor
struct SceneViewsTest {
    static func main() throws {
        NSApplication.shared.setActivationPolicy(.prohibited)
        let root = NSMenu()
        let views = SceneViews()
        views.install(root)
        var changes: [[String: Bool]] = []
        var opened = 0
        views.onChange = { changes.append($0) }
        views.onDashboard = { opened += 1 }
        let menu = root.item(withTitle: "Views")!.submenu!
        let mini = menu.item(withTitle: "Miniature Scene")!
        let desktop = menu.item(withTitle: "Floating Companion")!
        let settings = try JSONDecoder().decode(SceneSettings.self, from: Data("""
        {"menu":true,"desktop":false,"motion":true,"menu_size":60,"desktop_size":140,
         "menu_opacity":40,"desktop_opacity":70,"workspace_size":90,"workspace_opacity":10}
        """.utf8))
        views.update(settings)
        menu.update()
        precondition(mini.state == .on && desktop.state == .off)
        precondition(settings.menuSize == NSSize(width: 144, height: 96))
        precondition(settings.desktopSize == NSSize(width: 294, height: 196))
        precondition(settings.menuAlpha == 0.4 && settings.desktopAlpha == 0.7)
        for title in ["Miniature Scene", "Floating Companion", "Activity Dashboard…"] {
            menu.performActionForItem(at: menu.indexOfItem(withTitle: title))
        }
        precondition(changes == [["menu": false], ["desktop": true]] && opened == 1)
        views.update(nil)
        menu.update()
        precondition(mini.action == nil && desktop.action == nil)
        let original = try JSONDecoder().decode(SceneSettings.self, from: Data("""
        {"menu":false,"desktop":true,"motion":false}
        """.utf8))
        views.update(original)
        menu.update()
        precondition(mini.state == .off && desktop.state == .on)
        precondition(original.menuSize.width == 240 && original.desktopSize.height == 140)
        print("Three AppKit views, separate scale and opacity, disconnect and legacy settings passed.")
    }
}
