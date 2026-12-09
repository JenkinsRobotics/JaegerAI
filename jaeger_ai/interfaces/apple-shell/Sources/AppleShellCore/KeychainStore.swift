import Foundation
import Security

public enum KeychainStoreError: Error, Equatable, Sendable {
    case invalidInput
    case encodingFailed
    case osStatus(OSStatus)
}

public protocol TokenStoring: Sendable {
    func saveToken(_ token: String, for account: String) throws
    func loadToken(for account: String) throws -> String?
    func deleteToken(for account: String) throws
}

/// Thread-safe in-memory store for deterministic unit testing without host Keychain entitlements.
public final class InMemoryKeychainStore: TokenStoring, @unchecked Sendable {
    private let lock = NSLock()
    private var storage: [String: String] = [:]

    public init() {}

    public func saveToken(_ token: String, for account: String) throws {
        let trimmedAccount = account.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedAccount.isEmpty, !token.isEmpty else {
            throw KeychainStoreError.invalidInput
        }
        lock.lock()
        defer { lock.unlock() }
        storage[trimmedAccount] = token
    }

    public func loadToken(for account: String) throws -> String? {
        let trimmedAccount = account.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedAccount.isEmpty else { throw KeychainStoreError.invalidInput }
        lock.lock()
        defer { lock.unlock() }
        return storage[trimmedAccount]
    }

    public func deleteToken(for account: String) throws {
        let trimmedAccount = account.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedAccount.isEmpty else { throw KeychainStoreError.invalidInput }
        lock.lock()
        defer { lock.unlock() }
        storage.removeValue(forKey: trimmedAccount)
    }
}

/// Security.framework Keychain Services backing for Gateway bearer tokens.
public final class SecurityKeychainStore: TokenStoring, Sendable {
    public let service: String

    public init(service: String = "com.jenkinsrobotics.jaeger.gateway") {
        self.service = service
    }

    public func saveToken(_ token: String, for account: String) throws {
        let trimmedAccount = account.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedAccount.isEmpty, !token.isEmpty else {
            throw KeychainStoreError.invalidInput
        }
        guard let data = token.data(using: .utf8) else {
            throw KeychainStoreError.encodingFailed
        }

        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: trimmedAccount,
        ]
        let attributes: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
        ]

        let updateStatus = SecItemUpdate(query as CFDictionary, attributes as CFDictionary)
        if updateStatus == errSecSuccess {
            return
        }
        if updateStatus != errSecItemNotFound {
            throw KeychainStoreError.osStatus(updateStatus)
        }

        var addQuery = query
        for (k, v) in attributes { addQuery[k] = v }
        let addStatus = SecItemAdd(addQuery as CFDictionary, nil)
        guard addStatus == errSecSuccess else {
            throw KeychainStoreError.osStatus(addStatus)
        }
    }

    public func loadToken(for account: String) throws -> String? {
        let trimmedAccount = account.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedAccount.isEmpty else {
            throw KeychainStoreError.invalidInput
        }

        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: trimmedAccount,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]

        var result: AnyObject?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        if status == errSecItemNotFound {
            return nil
        }
        guard status == errSecSuccess else {
            throw KeychainStoreError.osStatus(status)
        }
        guard let data = result as? Data, let token = String(data: data, encoding: .utf8) else {
            throw KeychainStoreError.encodingFailed
        }
        return token
    }

    public func deleteToken(for account: String) throws {
        let trimmedAccount = account.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedAccount.isEmpty else {
            throw KeychainStoreError.invalidInput
        }
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: trimmedAccount,
        ]
        let status = SecItemDelete(query as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else {
            throw KeychainStoreError.osStatus(status)
        }
    }
}
