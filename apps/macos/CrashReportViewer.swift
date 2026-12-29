import AppKit
import OSLog

/// Native viewer window for local crash reports under ~/Library/Logs/JaegerAI/.
final class CrashReportViewer: NSObject, NSTableViewDataSource, NSTableViewDelegate {
    private static let log = Logger(subsystem: "com.jenkinsrobotics.jaeger.app", category: "crash-viewer")
    private let reporter: CrashReporter
    private var reports: [URL] = []
    private var window: NSWindow?
    private var tableView: NSTableView?
    private var textView: NSTextView?

    init(reporter: CrashReporter) {
        self.reporter = reporter
    }

    func show() {
        if window == nil {
            buildWindow()
        }
        reload()
        NSApp.activate(ignoringOtherApps: true)
        window?.makeKeyAndOrderFront(nil)
    }

    private func buildWindow() {
        let win = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 820, height: 520),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        win.title = "Jaeger AI — Local Crash Reports"
        win.isReleasedWhenClosed = false
        win.center()

        let root = NSView(frame: win.contentView?.bounds ?? .zero)
        root.autoresizingMask = [.width, .height]

        let toolbar = NSStackView()
        toolbar.orientation = .horizontal
        toolbar.spacing = 8
        toolbar.edgeInsets = NSEdgeInsets(top: 8, left: 12, bottom: 8, right: 12)
        toolbar.translatesAutoresizingMaskIntoConstraints = false

        let note = NSTextField(labelWithString: "Stored locally in ~/Library/Logs/JaegerAI (never uploaded)")
        note.textColor = .secondaryLabelColor
        note.font = .systemFont(ofSize: 11)

        let spacer = NSView()
        spacer.setContentHuggingPriority(.defaultLow, for: .horizontal)

        let refreshBtn = NSButton(title: "Refresh", target: self, action: #selector(refreshClicked))
        let revealBtn = NSButton(title: "Reveal in Finder", target: self, action: #selector(revealClicked))

        toolbar.addArrangedSubview(note)
        toolbar.addArrangedSubview(spacer)
        toolbar.addArrangedSubview(refreshBtn)
        toolbar.addArrangedSubview(revealBtn)

        let split = NSSplitView()
        split.isVertical = true
        split.dividerStyle = .thin
        split.translatesAutoresizingMaskIntoConstraints = false

        let tableScroll = NSScrollView()
        tableScroll.hasVerticalScroller = true
        tableScroll.borderType = .bezelBorder
        let table = NSTableView()
        let col = NSTableColumn(identifier: NSUserInterfaceItemIdentifier("report"))
        col.title = "Crash Reports"
        col.width = 240
        table.addTableColumn(col)
        table.dataSource = self
        table.delegate = self
        table.usesAlternatingRowBackgroundColors = true
        tableScroll.documentView = table

        let textScroll = NSScrollView()
        textScroll.hasVerticalScroller = true
        textScroll.hasHorizontalScroller = true
        textScroll.borderType = .bezelBorder
        let text = NSTextView()
        text.isEditable = false
        text.isSelectable = true
        text.font = .monospacedSystemFont(ofSize: 11, weight: .regular)
        text.autoresizingMask = [.width]
        textScroll.documentView = text

        split.addArrangedSubview(tableScroll)
        split.addArrangedSubview(textScroll)

        root.addSubview(toolbar)
        root.addSubview(split)
        NSLayoutConstraint.activate([
            toolbar.topAnchor.constraint(equalTo: root.topAnchor),
            toolbar.leadingAnchor.constraint(equalTo: root.leadingAnchor),
            toolbar.trailingAnchor.constraint(equalTo: root.trailingAnchor),
            split.topAnchor.constraint(equalTo: toolbar.bottomAnchor),
            split.leadingAnchor.constraint(equalTo: root.leadingAnchor, constant: 12),
            split.trailingAnchor.constraint(equalTo: root.trailingAnchor, constant: -12),
            split.bottomAnchor.constraint(equalTo: root.bottomAnchor, constant: -12),
        ])

        win.contentView = root
        self.window = win
        self.tableView = table
        self.textView = text
    }

    private func reload() {
        reports = reporter.listReports()
        tableView?.reloadData()
        if reports.isEmpty {
            textView?.string = reporter.isEnabled
                ? "No local crash reports recorded yet."
                : "Local crash reporting is currently off. Enable 'Save Crash Reports (Local Only)' in the Jaeger AI menu to record local reports."
        } else {
            tableView?.selectRowIndexes(IndexSet(integer: 0), byExtendingSelection: false)
            displayReport(at: 0)
        }
    }

    private func displayReport(at row: Int) {
        guard row >= 0 && row < reports.count else { return }
        do {
            textView?.string = try reporter.readReport(at: reports[row])
        } catch {
            Self.log.error("Failed to read crash report: \(error.localizedDescription, privacy: .public)")
            textView?.string = "Could not read report: \(error.localizedDescription)"
        }
    }

    @objc private func refreshClicked() {
        reload()
    }

    @objc private func revealClicked() {
        if let row = tableView?.selectedRow, row >= 0 && row < reports.count {
            NSWorkspace.shared.activateFileViewerSelecting([reports[row]])
        } else {
            NSWorkspace.shared.open(reporter.logsDirectory)
        }
    }

    func numberOfRows(in tableView: NSTableView) -> Int {
        reports.count
    }

    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
        let id = NSUserInterfaceItemIdentifier("CrashRow")
        let cell = (tableView.makeView(withIdentifier: id, owner: self) as? NSTextField)
            ?? NSTextField(labelWithString: "")
        cell.identifier = id
        cell.lineBreakMode = .byTruncatingMiddle
        cell.stringValue = reports[row].lastPathComponent
        return cell
    }

    func tableViewSelectionDidChange(_ notification: Notification) {
        guard let row = tableView?.selectedRow else { return }
        displayReport(at: row)
    }
}
