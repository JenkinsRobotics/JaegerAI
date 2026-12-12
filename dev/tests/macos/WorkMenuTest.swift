import AppKit

// Exercise real AppKit menu selectors without opening a window or attaching a status item.
@main
@MainActor
struct WorkMenuTest {
    static func main() throws {
        let app = NSApplication.shared
        app.setActivationPolicy(.prohibited)
        let menu = NSMenu()
        var opened: [String] = []
        var stops: [MenuAssignment] = []
        let work = WorkMenu { opened.append($0 ?? "new") }
        work.stopRun = { stops.append($0) }
        work.install(menu)
        let fixture = """
        [
          {"session_id":"s1","updated_at":123.0,"state":"waiting","execution_generation":3,"request_id":"r1"},
          {"session_id":"s2","updated_at":124.0,"state":"working","execution_generation":4,"request_id":"r2"},
          {"session_id":"s3","updated_at":125.0,"state":"failed","served_model":"example"},
          {"session_id":"s4","updated_at":126.0,"state":"queued"}
        ]
        """
        let rows = try JSONDecoder().decode([MenuAssignment].self, from: Data(fixture.utf8))
        work.render(rows)
        menu.update()
        let assignments = menu.item(withTitle: "Assignments")!.submenu!
        let reviews = menu.item(withTitle: "Review Requests")!.submenu!
        let running = menu.item(withTitle: "Stop Run")!.submenu!
        precondition(assignments.numberOfItems == 4 && running.numberOfItems == 2 && reviews.numberOfItems == 1)
        precondition(menu.items.contains { $0.title.contains("Failed") && $0.title.contains("example") })
        menu.performActionForItem(at: menu.indexOfItem(withTitle: "New Chat"))
        assignments.performActionForItem(at: 1)
        reviews.performActionForItem(at: 0)
        running.performActionForItem(at: 1)
        precondition(opened == ["new", "s2", "s1"])
        precondition(stops == [rows[1]])
        work.render(nil)
        menu.update()
        precondition(menu.item(withTitle: "Stop Run")!.isHidden)
        precondition(menu.item(withTitle: "Review Requests")!.isHidden)
        precondition(menu.item(withTitle: "New Chat")!.action == nil)
        work.render(rows)
        menu.update()
        precondition(!menu.item(withTitle: "Review Requests")!.isHidden)
        print("AppKit selected the exact session and run, cleared offline controls and restored them on reconnect.")
    }
}
