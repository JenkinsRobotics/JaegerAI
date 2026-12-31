import AppKit
import Carbon

/// Registers a configurable global hotkey (default Option+Space) that opens the shared Jaeger voice session.
final class VoiceHotkey {
    static let defaultsKeyCodeKey = "jaeger.voice.hotkey.keyCode"
    static let defaultsModifiersKey = "jaeger.voice.hotkey.modifiers"
    static let defaultKeyCode: UInt32 = UInt32(kVK_Space)
    static let defaultModifiers: UInt32 = UInt32(optionKey)

    private var hotKeyRef: EventHotKeyRef?
    private var handlerRef: EventHandlerRef?
    private let onTrigger: () -> Void
    private static weak var activeInstance: VoiceHotkey?

    init(onTrigger: @escaping () -> Void) {
        self.onTrigger = onTrigger
    }

    func register() {
        unregister()
        let defaults = UserDefaults.standard
        let keyCode = defaults.object(forKey: Self.defaultsKeyCodeKey) as? UInt32 ?? Self.defaultKeyCode
        let modifiers = defaults.object(forKey: Self.defaultsModifiersKey) as? UInt32 ?? Self.defaultModifiers

        var eventSpec = EventTypeSpec(
            eventClass: OSType(kEventClassKeyboard),
            eventKind: UInt32(kEventHotKeyPressed)
        )
        Self.activeInstance = self
        let status = InstallEventHandler(
            GetApplicationEventTarget(),
            { _, _, _ in
                DispatchQueue.main.async {
                    VoiceHotkey.activeInstance?.onTrigger()
                }
                return noErr
            },
            1,
            &eventSpec,
            nil,
            &handlerRef
        )
        guard status == noErr else { return }

        let hotKeyID = EventHotKeyID(signature: OSType(0x4A475643), id: 1) // 'JGVC'
        RegisterEventHotKey(keyCode, modifiers, hotKeyID, GetApplicationEventTarget(), 0, &hotKeyRef)
    }

    func unregister() {
        if let ref = hotKeyRef {
            UnregisterEventHotKey(ref)
            hotKeyRef = nil
        }
        if let href = handlerRef {
            RemoveEventHandler(href)
            handlerRef = nil
        }
    }

    deinit {
        unregister()
    }
}
