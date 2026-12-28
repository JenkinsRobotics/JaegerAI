// Inserted into a private test build before app.run(). Only synthetic data is used.
extension JaegerApp {
    @MainActor
    func exerciseInstalledMenu() async throws {
        func failure(_ message: String) -> NSError { NSError(domain: message, code: 1) }
        func waitFor(_ name: String, seconds: Int = 16, _ ready: () async throws -> Bool) async throws {
            let end = ProcessInfo.processInfo.systemUptime + Double(seconds)
            while ProcessInfo.processInfo.systemUptime < end {
                if try await ready() { return }
                try await Task.sleep(nanoseconds: 150_000_000)
            }
            throw failure("Timed out waiting for " + name)
        }
        func perform(_ menu: NSMenu, _ title: String) throws {
            let index = menu.indexOfItem(withTitle: title)
            guard index >= 0, menu.item(at: index)?.action != nil else { throw failure("Missing " + title) }
            menu.performActionForItem(at: index)
        }
        func mark(_ name: String) throws {
            try Data().write(to: URL(fileURLWithPath: name), options: .withoutOverwriting)
        }
        try await waitFor("menu installation") { self.statusItem?.menu != nil && self.window != nil }
        guard let view = webView, let menu = statusItem?.menu, let window,
              let views = menu.item(withTitle: "Views")?.submenu else { throw failure("Missing host controls") }

        func js(_ script: String) async -> Bool {
            (try? await view.evaluateJavaScript(script) as? Bool) == true
        }
        func waitForAction(_ title: String) async throws {
            try await waitFor(title) { menu.item(withTitle: title)?.action != nil }
        }
        // Current Nexus Settings and Work are pages, not a retired awake dialog.
        // Finish Setup only opens the window. Settings dispatches jaeger:awake, which
        // Nexus handles by navigating to Settings. Views > Work dispatches
        // jaeger:activity, which navigates to the Work page.
        let nexusReady = "!!document.querySelector('textarea.nx-chat-input, section.nx-setup')"
        let settingsPage = "!!document.querySelector('main.ns [data-slot=\"settings-home-heading\"]')"
        let workPage = """
            Array.from(document.querySelectorAll('.jg-work-shell h1.jg-page-header-title')).some(heading =>
                heading.textContent.trim() === 'Work')
            """
        let chatComposer = "!!document.querySelector('textarea.nx-chat-input')"
        try await waitForAction("Finish Setup…")
        guard menu.item(withTitle: "Wake Up") == nil else { throw failure("Premature menu Wake Up") }
        window.close()
        guard !window.isVisible else { throw failure("Close did not hide setup") }
        try perform(menu, "Finish Setup…")
        try await waitFor("Nexus setup window", seconds: 35) {
            guard window.isVisible else { return false }
            return await js(nexusReady)
        }
        try perform(menu, "Settings…")
        try perform(views, "Work…")
        guard await js("!(\(settingsPage)) && !(\(workPage)) && (\(nexusReady))")
        else { throw failure("Menu bypassed first wake setup") }
        try mark("setup-visible")
        try await waitFor("Gateway confirmation before first Wake") {
            FileManager.default.fileExists(atPath: "setup-confirmed")
        }
        // Nexus has no web control that records first_wake. After setup-confirmed,
        // the driver POSTs /v1/awake {"action":"wake"} on the loopback Gateway.
        // The companion refresh can take up to about 8 seconds while the menu is closed.
        guard menu.item(withTitle: "Finish Setup…") != nil else { throw failure("Setup menu changed early") }
        try await waitFor("Sleep", seconds: 30) { menu.item(withTitle: "Sleep")?.action != nil }
        try await waitFor("fresh first chat") {
            await js("""
                \(chatComposer) && !(\(settingsPage)) && !(\(workPage)) &&
                !document.querySelector('.nx-chat-row-user, .nx-chat-row-assistant')
                """)
        }
        print("PASS Finish Setup opened Nexus and the first chat is ready")
        try perform(menu, "Settings…")
        try await waitFor("Nexus settings") {
            await js("\(settingsPage) && !(\(workPage))")
        }
        try perform(views, "Work…")
        try await waitFor("Nexus work") {
            await js("(\(workPage)) && !(\(settingsPage))")
        }
        try perform(menu, "New Chat")
        try await waitFor("chat after settings and work") {
            await js("\(chatComposer) && !(\(settingsPage)) && !(\(workPage))")
        }

        for title in ["Miniature Scene", "Floating Companion"] {
            let start = views.item(withTitle: title)?.state
            for _ in 0..<2 {
                guard let item = views.item(withTitle: title) else { throw failure(title) }
                let before = item.state
                try perform(views, title)
                try await waitFor(title) { item.state != before && item.action != nil }
                if title == "Floating Companion" && item.state == .on {
                    guard NSApp.windows.contains(where: {
                        $0.isVisible && $0 is NSPanel && $0.contentView is SandsView && $0.ignoresMouseEvents &&
                        $0.styleMask.contains(.nonactivatingPanel) && $0.collectionBehavior.contains(.canJoinAllSpaces)
                    }) else { throw failure("Missing non-activating, click-through overlay") }
                }
            }
            guard views.item(withTitle: title)?.state == start else { throw failure("Scene drift") }
        }
        print("PASS settings, dashboard, menu and floating scenes")
        _ = await js("window.testBeforeReload = true")
        try perform(menu, "Reload")
        try await waitFor("fresh WebKit document", seconds: 30) {
            await js("!window.testBeforeReload && \(nexusReady)")
        }
        window.close()
        guard !window.isVisible else { throw failure("Close did not hide window") }
        try perform(menu, "Open JaegerAI")
        try await waitFor("same WebKit window") {
            self.window === window && self.webView === view && window.isVisible
        }
        _ = await js("""
            window.addEventListener('jaeger:menu', e => {
                queueMicrotask(() => { if (e.defaultPrevented) window.testHandled = e.detail.action })
            }); true
            """)
        try perform(menu, "New Chat")
        try await waitFor("new chat acknowledgement") { await js("window.testHandled === 'new'") }
        print("PASS reload, reopen same WebKit instance and new chat")
        window.close()
        try mark("window-closed")
        companion.menuWillOpen(menu)
        try await waitFor("working assignment") {
            menu.item(withTitle: "Stop Run")?.submenu?.numberOfItems == 1
        }
        guard !window.isVisible, let assignments = menu.item(withTitle: "Assignments")?.submenu,
              let entry = assignments.items.first(where: { ($0.representedObject as? MenuAssignment)?.canStop == true }),
              let target = entry.representedObject as? MenuAssignment else { throw failure("No active assignment") }
        try perform(assignments, entry.title)
        try await waitFor("matching saved assignment") {
            guard window.isVisible else { return false }
            return await js("window.testHandled === 'open' && document.body.innerText.includes('Check the amber ledger')")
        }
        window.close()
        guard let stops = menu.item(withTitle: "Stop Run")?.submenu,
              let stop = stops.items.first(where: { ($0.representedObject as? MenuAssignment) == target }) else {
            throw failure("Stop target changed")
        }
        try perform(stops, stop.title)
        try await waitFor("stop accepted") { menu.item(withTitle: "Stop requested") != nil }
        try mark("stop-accepted")
        try await waitFor("stopped outcome") {
            menu.items.contains { $0.title.hasPrefix("Last run · Stopped") && !$0.isHidden }
        }
        companion.menuDidClose(menu)
        try perform(menu, "Sleep")
        try await waitForAction("Wake Up")
        guard !window.isVisible else { throw failure("Sleeping reopened workspace") }
        try perform(menu, "Wake Up")
        try await waitForAction("Sleep")
        guard !window.isVisible else { throw failure("Waking reopened workspace") }
        try perform(menu, "Sleep")
        try await waitForAction("Wake Up")
        print("PASS actual assignment, stop and sleep/wake with closed window")
    }
}

Task { @MainActor in
    do {
        try await delegate.exerciseInstalledMenu()
        exit(0)
    } catch {
        print("Native probe failed", error)
        exit(1)
    }
}
