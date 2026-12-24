import AppKit

struct CompanionSnapshot: Decodable {
    let revision: Int
    let state, observed: String
    let first_wake: Double?
    let lifetime_s: Double
    let running, queued, approvals: Int
    let settings: SceneSettings
    let model, pause_reason: String?
    let assignments: [MenuAssignment]
}

// A lightweight scene consumes only elapsed time and display cues. The Gateway
// owns lifetime and settings, even when all of the windows are closed.
struct SceneInput {
    let lifetime: Double
    let received = ProcessInfo.processInfo.systemUptime
    let busy, motion: Bool
    var lowPower = false
    var age: Double { lifetime + max(0, ProcessInfo.processInfo.systemUptime - received) }

    func framesPerSecond(visible: Bool, reduceMotion: Bool, systemLowPower: Bool) -> Int {
        guard visible, motion, !reduceMotion else { return 0 }
        if lowPower || systemLowPower { return 4 }
        return busy ? 15 : 8
    }
}

@MainActor
final class SandsView: NSView {
    private var timer: Timer?
    private var input: SceneInput?
    private var presented = false

    func display(_ input: SceneInput?, visible: Bool) {
        self.input = input
        presented = visible
        update()
    }

    override func viewDidMoveToWindow() {
        NotificationCenter.default.removeObserver(self)
        NSWorkspace.shared.notificationCenter.removeObserver(self)
        if let window {
            NotificationCenter.default.addObserver(self, selector: #selector(update),
                name: .NSProcessInfoPowerStateDidChange, object: nil)
            NotificationCenter.default.addObserver(self, selector: #selector(update),
                name: NSWindow.didChangeOcclusionStateNotification, object: window)
            NSWorkspace.shared.notificationCenter.addObserver(self, selector: #selector(update),
                name: NSWorkspace.accessibilityDisplayOptionsDidChangeNotification, object: nil)
        }
        update()
    }

    @objc private func update() {
        let visible = presented && !isHiddenOrHasHiddenAncestor && window?.occlusionState.contains(.visible) == true
        let fps = input?.framesPerSecond(
            visible: visible,
            reduceMotion: NSWorkspace.shared.accessibilityDisplayShouldReduceMotion,
            systemLowPower: ProcessInfo.processInfo.isLowPowerModeEnabled
        ) ?? 0
        if visible { needsDisplay = true }
        if fps > 0, timer?.timeInterval == 1 / Double(fps) { return }
        timer?.invalidate()
        timer = nil
        guard fps > 0 else { return }
        let ticker = Timer(timeInterval: 1 / Double(fps), repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.needsDisplay = true }
        }
        ticker.tolerance = 0.012
        RunLoop.main.add(ticker, forMode: .common)
        timer = ticker
    }

    override func viewDidHide() { super.viewDidHide(); update() }
    override func viewDidUnhide() { super.viewDidUnhide(); update() }

    override var isFlipped: Bool { true }

    override func draw(_ dirtyRect: NSRect) {
        guard let input else { return }
        drawScene(input, phase: timer == nil ? 0 : ProcessInfo.processInfo.systemUptime)
    }

    func drawScene(_ input: SceneInput, phase: Double) {
        guard let ctx = NSGraphicsContext.current?.cgContext else { return }
        ctx.saveGState()
        defer { ctx.restoreGState() }
        ctx.scaleBy(x: bounds.width / 240, y: bounds.height / 160)
        let gold = input.busy ? NSColor(calibratedRed: 0.65, green: 0.92, blue: 1, alpha: 1)
                               : NSColor(calibratedRed: 1, green: 0.82, blue: 0.55, alpha: 1)
        NSColor(calibratedRed: 0.052, green: 0.084, blue: 0.137, alpha: 0.94).setFill()
        NSBezierPath(roundedRect: CGRect(x: 0, y: 0, width: 240, height: 160), xRadius: 14, yRadius: 14).fill()
        ctx.setLineWidth(0.7)
        ctx.setStrokeColor(NSColor(calibratedRed: 0.64, green: 0.77, blue: 0.91, alpha: 1).cgColor)
        ctx.setAlpha(0.29)
        ctx.strokeEllipse(in: CGRect(x: 20, y: 89, width: 200, height: 56))
        let apex = CGPoint(x: 120, y: 16)
        let corners = [CGPoint(x: 37, y: 113), CGPoint(x: 140, y: 93),
                       CGPoint(x: 203, y: 120), CGPoint(x: 100, y: 144)]
        func mix(_ a: CGPoint, _ b: CGPoint, _ f: CGFloat) -> CGPoint {
            CGPoint(x: a.x + f * (b.x - a.x), y: a.y + f * (b.y - a.y))
        }
        for i in corners.indices {
            let a = corners[i], b = corners[(i + 1) % 4]
            for j in 1...9 {
                let f = CGFloat(j) / 9
                ctx.setAlpha(j == 9 ? 0.94 : 0.23)
                ctx.move(to: mix(apex, a, f))
                ctx.addLine(to: mix(apex, b, f))
                ctx.move(to: apex)
                ctx.addLine(to: mix(a, b, f))
                ctx.strokePath()
            }
        }
        let year = 365.25 * 86400
        let height = 1 - cbrt(year / (year + input.age))
        ctx.setFillColor(gold.cgColor)
        ctx.setAlpha(0.47)
        ctx.addLines(between: corners.map { mix($0, apex, height) })
        ctx.closePath()
        ctx.fillPath()
        for i in 0..<50 {
            let t = (Double(i) * 0.618 + phase * (0.37 + Double(i % 5) * 0.024)).truncatingRemainder(dividingBy: 1)
            let x = 120 + sin(Double(i) * 2.3 + t * 4) * (1 + 5 * t)
            ctx.setAlpha(1 - t * 0.57)
            ctx.fill(CGRect(x: x, y: 16 + t * t * (1 - height) * 101, width: 1.25, height: 1.8))
        }
    }
}

@MainActor
final class CompanionMenu: NSObject, NSMenuDelegate {
    let views = SceneViews()
    private let endpoint: URL
    private let menuURL: URL
    private let stateDirectory: URL?
    private let actions: WorkMenu
    private var refreshing = false
    private let scene = SandsView(frame: NSRect(x: 0, y: 0, width: 240, height: 160))
    private let floating = SandsView(frame: NSRect(x: 0, y: 0, width: 210, height: 140))
    private var panel: NSPanel?
    private var timer: Timer?
    private var menuVisible = false
    private var latest: CompanionSnapshot?
    private var pending = false
    private var sequence = 0
    private weak var statusButton: NSStatusBarButton?
    private let sceneItem = NSMenuItem()
    private let status = NSMenuItem()
    private let model = NSMenuItem()
    private let work = NSMenuItem()
    private let wake = NSMenuItem()
    var onSetup: (() -> Void)?
    var needsSetup: Bool { latest != nil && latest?.first_wake == nil }

    init(gateway: URL, stateDirectory: URL? = nil, navigate: @escaping (String?) -> Void) {
        self.stateDirectory = stateDirectory
        endpoint = gateway.appendingPathComponent("v1/awake")
        menuURL = gateway.appendingPathComponent("v1/desktop/menu")
        actions = WorkMenu(navigate: navigate)
        super.init()
        actions.stopRun = { [weak self] row in self?.requestStop(row) }
        views.onChange = { [weak self] settings in self?.send(settings) }
    }

    func install(_ menu: NSMenu, button: NSStatusBarButton?) {
        statusButton = button
        menu.delegate = self
        sceneItem.view = scene
        menu.addItem(sceneItem)
        menu.addItem(status)
        menu.addItem(model)
        menu.addItem(work)
        actions.install(menu)
        menu.addItem(.separator())
        wake.target = self
        menu.addItem(wake)
        views.install(menu)
        menu.addItem(.separator())
        render(nil)
        refresh()
        NSWorkspace.shared.notificationCenter.addObserver(self, selector: #selector(reconnect),
            name: NSWorkspace.didWakeNotification, object: nil)
    }

    @objc private func reconnect() {
        sequence += 1
        render(nil)
        refresh()
    }

    private func scheduleRefresh() {
        timer?.invalidate()
        let busy = latest.map { $0.running + $0.queued + $0.approvals > 0 } ?? false
        let ticker = Timer(timeInterval: menuVisible || busy ? 1.5 : 8, repeats: false) { [weak self] _ in
            MainActor.assumeIsolated { self?.refresh() }
        }
        ticker.tolerance = 0.25
        RunLoop.main.add(ticker, forMode: .common)
        timer = ticker
    }

    func menuWillOpen(_ menu: NSMenu) {
        menuVisible = true
        render(latest)
        refresh()
    }

    func menuDidClose(_ menu: NSMenu) {
        menuVisible = false
        actions.feedback(nil)
        scene.display(nil, visible: false)
    }

    @objc private func changeState() {
        if needsSetup { onSetup?(); return }
        send(nil)
    }

    private func send(_ settings: [String: Bool]?) {
        guard let state = latest, !pending else { return }
        pending = true
        sequence += 1
        wake.action = nil
        views.update(nil)
        var request = URLRequest(url: endpoint, timeoutInterval: 5)
        LocalServices.authorize(&request, stateDirectory: stateDirectory)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        var body: [String: Any] = [
            "action": state.state == "awake" ? "sleep" : "wake",
            "operation_id": UUID().uuidString, "revision": state.revision
        ]
        if let settings {
            body["action"] = "configure"
            body["settings"] = settings
        }
        request.httpBody = try? JSONSerialization.data(withJSONObject: body)
        Task {
            do {
                let (_, response) = try await URLSession.shared.data(for: request)
                let status = (response as? HTTPURLResponse)?.statusCode
                if status == 409 {
                    actions.feedback("Awake changed elsewhere. Review the updated controls.")
                } else if status != 200 {
                    actions.feedback("Awake change declined. Check Settings.")
                }
            } catch { actions.feedback("Awake change unconfirmed. Check Settings.") }
            pending = false
            refresh()
        }
    }

    private func requestStop(_ row: MenuAssignment) {
        guard !pending, let requestID = row.request_id, let generation = row.execution_generation,
              latest?.assignments.contains(where: {
                  $0.session_id == row.session_id && $0.request_id == requestID && $0.execution_generation == generation
              }) == true else {
            actions.feedback("Run changed. Select it again.")
            return
        }
        pending = true
        sequence += 1
        var request = URLRequest(url: menuURL.appendingPathComponent("stop"), timeoutInterval: 5)
        LocalServices.authorize(&request, stateDirectory: stateDirectory)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try? JSONSerialization.data(withJSONObject: [
            "session_id": row.session_id, "request_id": requestID, "execution_generation": generation
        ])
        Task {
            do {
                let (_, response) = try await URLSession.shared.data(for: request)
                let accepted = (response as? HTTPURLResponse)?.statusCode == 200
                actions.feedback(accepted ? "Stop requested" : "Stop declined. Check the current run.")
            } catch {
                actions.feedback("Stop unconfirmed. Check the current run.")
            }
            pending = false
            refresh()
        }
    }

    private func refresh() {
        guard !pending, !refreshing else { return }
        timer?.invalidate()
        refreshing = true
        sequence += 1
        let current = sequence
        Task {
            var request = URLRequest(url: menuURL, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 3)
            LocalServices.authorize(&request, stateDirectory: stateDirectory)
            var state: CompanionSnapshot?
            do {
                let (data, response) = try await URLSession.shared.data(for: request)
                if (response as? HTTPURLResponse)?.statusCode == 200 {
                    state = try JSONDecoder().decode(CompanionSnapshot.self, from: data)
                }
            } catch { state = nil }
            refreshing = false
            guard current == sequence else {
                refresh()
                return
            }
            render(state)
            scheduleRefresh()
        }
    }

    private func render(_ state: CompanionSnapshot?) {
        latest = state
        let awake = state?.state == "awake"
        status.title = state.map { "JaegerAI · " + ($0.first_wake == nil ? "Setup" : $0.state.capitalized) } ?? "Gateway disconnected"
        actions.render(state?.assignments)
        model.title = state?.model.map { "Selected · " + String($0.prefix(54)) } ?? "No model selected"
        model.isHidden = state == nil
        work.title = state.map { "\($0.running) working · \($0.queued) queued · \($0.approvals) waiting" } ?? ""
        work.isHidden = state == nil
        wake.title = state?.first_wake == nil ? "Finish Setup…" : (awake ? "Sleep" : "Wake Up")
        wake.action = state == nil || pending ? nil : #selector(changeState)
        views.update(pending ? nil : state?.settings)
        let icon: String
        if let state {
            if state.approvals > 0 { icon = "bell.badge" }
            else if state.running > 0 { icon = "circle.dotted" }
            else if state.queued > 0 { icon = "clock" }
            else { icon = awake ? "j.circle.fill" : "j.circle" }
        } else {
            icon = "exclamationmark.circle"
        }
        let image = NSImage(systemSymbolName: icon, accessibilityDescription: status.title)
        image?.isTemplate = true
        statusButton?.image = image
        statusButton?.toolTip = status.title + "  " + work.title
        let input = state.flatMap { s in
            s.first_wake.map { _ in SceneInput(lifetime: s.lifetime_s, busy: s.running > 0,
                motion: awake && s.settings.motion && s.pause_reason != "emergency_stop",
                lowPower: s.settings.low_power == true) }
        }
        sceneItem.isHidden = input == nil || state?.settings.menu != true
        if let settings = state?.settings {
            if scene.frame.size != settings.menuSize { scene.setFrameSize(settings.menuSize) }
            scene.alphaValue = settings.menuAlpha
        }
        scene.display(input, visible: menuVisible && !sceneItem.isHidden)
        guard input != nil, let settings = state?.settings, settings.desktop,
              let screen = panel?.screen ?? NSScreen.main else {
            floating.display(nil, visible: false)
            panel?.orderOut(nil)
            return
        }
        let frame = screen.visibleFrame
        let size = settings.desktopSize
        let origin = NSPoint(x: frame.maxX - size.width - 20, y: frame.minY + 20)
        let rect = NSRect(origin: origin, size: size)
        if panel == nil {
            let overlay = NSPanel(contentRect: rect, styleMask: [.borderless, .nonactivatingPanel],
                                  backing: .buffered, defer: false)
            overlay.backgroundColor = .clear
            overlay.isOpaque = false
            overlay.ignoresMouseEvents = true
            overlay.hidesOnDeactivate = false
            overlay.level = .floating
            overlay.collectionBehavior = [.canJoinAllSpaces, .ignoresCycle]
            overlay.contentView = floating
            panel = overlay
        }
        if panel?.frame != rect { panel?.setFrame(rect, display: true) }
        panel?.alphaValue = settings.desktopAlpha
        if panel?.isVisible != true { panel?.orderFrontRegardless() }
        floating.display(input, visible: true)
    }
}
