import Foundation
import Security

/// Each client always names its group explicitly. No sync, backups or plaintext fallback.
public struct DeviceItem {
    public enum Scope: String { case share, widgets, host }
    private let scope: Scope
    private let key: String
    public init(_ scope: Scope, key: String) { self.scope = scope; self.key = key }

    private var query: [String: Any]? {
        guard let prefix = Bundle.main.object(forInfoDictionaryKey: "JaegerTeamPrefix") as? String,
              !prefix.isEmpty, let bundle = Bundle.main.bundleIdentifier else { return nil }
        let root = bundle.hasSuffix(".share") || bundle.hasSuffix(".widgets")
            ? bundle.split(separator: ".").dropLast().joined(separator: ".") : bundle
        let group = prefix + (scope == .host ? bundle : root + ".bridge." + scope.rawValue)
        return [kSecClass as String: kSecClassGenericPassword, kSecAttrAccessGroup as String: group,
                kSecAttrService as String: group, kSecAttrAccount as String: key,
                kSecAttrSynchronizable as String: false]
    }

    public func read() -> Data? {
        guard var q = query else { return nil }
        q[kSecReturnData as String] = true
        var value: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &value) == errSecSuccess else { return nil }
        return value as? Data
    }

    @discardableResult public func write(_ data: Data?) -> Bool {
        guard let q = query else { return false }
        guard let data else {
            let result = SecItemDelete(q as CFDictionary)
            return result == errSecSuccess || result == errSecItemNotFound
        }
        let attrs: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: scope == .widgets ?
                kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly : kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        ]
        let result = SecItemUpdate(q as CFDictionary, attrs as CFDictionary)
        if result == errSecItemNotFound {
            return SecItemAdd(q.merging(attrs) { _, new in new } as CFDictionary, nil) == errSecSuccess
        }
        return result == errSecSuccess
    }
}
