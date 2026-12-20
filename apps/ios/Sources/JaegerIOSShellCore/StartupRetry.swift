import Foundation

/// Startup retry policy, mirroring `apps/macos/main.swift`: after launch, a
/// `cannotConnectToHost` failure reloads the gateway every 0.5 s until 30 s
/// have passed or the page finishes loading.
public struct StartupRetry: Equatable, Sendable {
    public static let window: TimeInterval = 30
    public static let delay: TimeInterval = 0.5

    public private(set) var deadline: Date?

    public init() {}

    public mutating func begin(at now: Date) {
        deadline = now.addingTimeInterval(Self.window)
    }

    public mutating func finish() {
        deadline = nil
    }

    /// Whether a failed provisional navigation should be retried.
    public func shouldRetry(isCannotConnectToHost: Bool, isLoading: Bool, at now: Date) -> Bool {
        guard isCannotConnectToHost, !isLoading, let deadline else { return false }
        return now < deadline
    }
}
