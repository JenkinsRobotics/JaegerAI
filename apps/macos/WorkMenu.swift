import AppKit

struct MenuAssignment: Decodable, Equatable {
    let session_id, state: String
    let request_id, served_model: String?
    let execution_generation: Int?
    let updated_at: Double

    var canStop: Bool {
        (state == "working" || state == "waiting") && request_id != nil && (execution_generation ?? 0) > 0
    }

    var label: String {
        // Chat titles can be auto-generated from the owner's first message.
        let date = Date(timeIntervalSince1970: updated_at)
        let time = DateFormatter.localizedString(from: date, dateStyle: .short, timeStyle: .short)
        return "\(state.capitalized) · \(time) · #\(session_id.suffix(8))"
    }
}

// Each item keeps the identity of the assignment the owner actually clicked.
// Opening a request navigates to the normal approval card and never decides it.
@MainActor
final class WorkMenu: NSObject {
    private let newChat = NSMenuItem(title: "New Chat", action: nil, keyEquivalent: "n")
    private let assignments = NSMenuItem(title: "Assignments", action: nil, keyEquivalent: "")
    private let waiting = NSMenuItem(title: "Review Requests", action: nil, keyEquivalent: "")
    private let stop = NSMenuItem(title: "Stop Run", action: nil, keyEquivalent: "")
    private let outcome = NSMenuItem()
    private let notice = NSMenuItem()
    private var displayed: [MenuAssignment] = []
    private let navigate: (String?) -> Void
    var stopRun: ((MenuAssignment) -> Void)?

    init(navigate: @escaping (String?) -> Void) {
        self.navigate = navigate
        super.init()
        newChat.target = self
        notice.isHidden = true
    }

    func install(_ menu: NSMenu) {
        for item in [outcome, notice, newChat, assignments, waiting, stop] {
            menu.addItem(item)
        }
        render(nil)
    }

    func feedback(_ message: String?) {
        notice.title = message ?? ""
        notice.isHidden = message == nil
    }

    func render(_ rows: [MenuAssignment]?) {
        newChat.action = rows == nil ? nil : #selector(startChat)
        let items = rows ?? []
        if let last = items.first(where: { !["working", "waiting", "queued"].contains($0.state) }) {
            let served = last.served_model.map { " · Served by \($0.prefix(46))" } ?? ""
            outcome.title = "Last run · \(last.state.capitalized)" + served
            outcome.isHidden = false
        } else {
            outcome.isHidden = true
        }
        if items != displayed || assignments.submenu == nil {
            displayed = items
            populate(assignments, items, #selector(openAssignment(_:)))
            populate(waiting, items.filter { $0.state == "waiting" }, #selector(openAssignment(_:)))
            populate(stop, items.filter(\.canStop), #selector(requestStop(_:)))
        }
        if rows == nil { feedback(nil) }
    }

    private func populate(_ parent: NSMenuItem, _ rows: [MenuAssignment], _ action: Selector) {
        let menu = NSMenu(title: parent.title)
        for row in rows {
            let item = menu.addItem(withTitle: row.label, action: action, keyEquivalent: "")
            item.target = self
            item.representedObject = row
        }
        parent.submenu = menu
        parent.isHidden = rows.isEmpty
    }

    @objc private func startChat() { navigate(nil) }

    @objc private func openAssignment(_ sender: NSMenuItem) {
        guard let row = sender.representedObject as? MenuAssignment else { return }
        navigate(row.session_id)
    }

    @objc private func requestStop(_ sender: NSMenuItem) {
        guard let row = sender.representedObject as? MenuAssignment, row.canStop else { return }
        stopRun?(row)
    }
}
