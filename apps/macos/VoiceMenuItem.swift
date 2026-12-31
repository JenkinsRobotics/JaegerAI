import AppKit

/// Builds the menu-bar voice entry item ("Talk to Jaeger") for JaegerAI's status menu.
enum VoiceMenuItem {
    static func make(target: AnyObject, action: Selector) -> NSMenuItem {
        let item = NSMenuItem(title: "Talk to Jaeger", action: action, keyEquivalent: "")
        item.target = target
        item.image = NSImage(systemSymbolName: "waveform.circle", accessibilityDescription: "Talk to Jaeger")
        item.toolTip = "Open or join the shared Jaeger voice session (Option+Space)"
        return item
    }
}
