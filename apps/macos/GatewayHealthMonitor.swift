import Foundation
import OSLog

/// Observable health state of the local Jaeger Gateway.
enum GatewayHealthState: Equatable {
    case starting
    case healthy
    case restarting(attempt: Int, maxAttempts: Int)
    case down(reason: String)

    var menuTitle: String {
        switch self {
        case .starting:
            return "Health: Starting…"
        case .healthy:
            return "Health: Healthy"
        case .restarting(let attempt, let maxAttempts):
            return "Health: Restarting (\(attempt)/\(maxAttempts))…"
        case .down(let reason):
            return "Health: Down (\(reason))"
        }
    }

    var symbolName: String {
        switch self {
        case .starting:
            return "ellipsis.circle"
        case .healthy:
            return "checkmark.circle.fill"
        case .restarting:
            return "arrow.triangle.2.circlepath.circle.fill"
        case .down:
            return "exclamationmark.triangle.fill"
        }
    }
}

/// Watches the local loopback Gateway /health endpoint and restarts the launchd job
/// with bounded exponential backoff and a circuit breaker when the gateway crashes.
final class GatewayHealthMonitor {
    private static let log = Logger(subsystem: "com.jenkinsrobotics.jaeger.app", category: "health")

    let healthURL: URL
    let pollInterval: TimeInterval
    let baseBackoff: TimeInterval
    let maxBackoff: TimeInterval
    let maxAttempts: Int
    let failureThreshold: Int

    private let checkHealth: (URL) -> Bool
    private let restartGateway: () -> Void
    private let onStateChange: (GatewayHealthState) -> Void
    private let queue = DispatchQueue(label: "com.jenkinsrobotics.jaeger.health-monitor")

    private var timer: DispatchSourceTimer?
    private var running = false
    private var state: GatewayHealthState = .starting
    private var consecutiveFailures = 0
    private var restartAttempts = 0
    private var nextAllowedRestart = Date.distantPast
    private var circuitOpen = false

    init(
        gateway: URL,
        pollInterval: TimeInterval = 10.0,
        baseBackoff: TimeInterval = 2.0,
        maxBackoff: TimeInterval = 30.0,
        maxAttempts: Int = 3,
        failureThreshold: Int = 2,
        checkHealth: ((URL) -> Bool)? = nil,
        restartGateway: @escaping () -> Void,
        onStateChange: @escaping (GatewayHealthState) -> Void
    ) {
        var components = URLComponents(url: gateway, resolvingAgainstBaseURL: false) ?? URLComponents()
        components.path = "/health"
        components.query = nil
        components.fragment = nil
        self.healthURL = components.url ?? gateway.appendingPathComponent("health")
        self.pollInterval = max(0.05, pollInterval)
        self.baseBackoff = max(0.05, baseBackoff)
        self.maxBackoff = max(self.baseBackoff, maxBackoff)
        self.maxAttempts = max(1, maxAttempts)
        self.failureThreshold = max(1, failureThreshold)
        self.checkHealth = checkHealth ?? Self.defaultHealthCheck
        self.restartGateway = restartGateway
        self.onStateChange = onStateChange
    }

    /// Perform a synchronous loopback HTTP GET /health check with a short timeout.
    static func defaultHealthCheck(_ url: URL) -> Bool {
        guard ["127.0.0.1", "localhost", "::1", "[::1]"].contains(url.host ?? "") else {
            return false
        }
        let semaphore = DispatchSemaphore(value: 0)
        var healthy = false
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 3.0)
        request.httpMethod = "GET"
        let task = URLSession.shared.dataTask(with: request) { _, response, error in
            if let error {
                Self.log.debug("Gateway /health probe error: \(error.localizedDescription, privacy: .public)")
            } else if let http = response as? HTTPURLResponse, http.statusCode == 200 {
                healthy = true
            }
            semaphore.signal()
        }
        task.resume()
        _ = semaphore.wait(timeout: .now() + 3.5)
        return healthy
    }

    /// Compute bounded exponential backoff delay for 1-based attempt number.
    func backoffDelay(forAttempt attempt: Int) -> TimeInterval {
        let exponent = Double(max(0, attempt - 1))
        return min(maxBackoff, baseBackoff * pow(2.0, exponent))
    }

    func start() {
        queue.async { [weak self] in
            guard let self, !self.running else { return }
            self.running = true
            self.transition(to: .starting)
            let source = DispatchSource.makeTimerSource(queue: self.queue)
            source.schedule(deadline: .now() + self.pollInterval, repeating: self.pollInterval)
            source.setEventHandler { [weak self] in
                self?.probeOnce(now: Date())
            }
            self.timer = source
            source.resume()
        }
    }

    func stop() {
        queue.sync {
            running = false
            timer?.cancel()
            timer = nil
        }
    }

    /// Trigger an immediate health check + recovery evaluation (also used by tests).
    func probeOnce(now: Date = Date()) {
        let ok = checkHealth(healthURL)
        if ok {
            consecutiveFailures = 0
            restartAttempts = 0
            circuitOpen = false
            nextAllowedRestart = Date.distantPast
            transition(to: .healthy)
            return
        }

        consecutiveFailures += 1
        if circuitOpen {
            transition(to: .down(reason: "circuit breaker open"))
            return
        }
        guard consecutiveFailures >= failureThreshold else {
            return
        }
        guard now >= nextAllowedRestart else {
            return
        }
        if restartAttempts >= maxAttempts {
            circuitOpen = true
            Self.log.error("Gateway circuit breaker opened after \(self.maxAttempts) failed restarts")
            transition(to: .down(reason: "circuit breaker open"))
            return
        }

        restartAttempts += 1
        let delay = backoffDelay(forAttempt: restartAttempts)
        nextAllowedRestart = now.addingTimeInterval(delay)
        transition(to: .restarting(attempt: restartAttempts, maxAttempts: maxAttempts))
        Self.log.notice("Restarting Jaeger Gateway (attempt \(self.restartAttempts)/\(self.maxAttempts), backoff \(delay, privacy: .public)s)")
        restartGateway()
    }

    /// Reset circuit breaker and manually restart the gateway.
    func manualRestart() {
        queue.async { [weak self] in
            guard let self else { return }
            self.consecutiveFailures = 0
            self.restartAttempts = 1
            self.circuitOpen = false
            self.nextAllowedRestart = Date().addingTimeInterval(self.backoffDelay(forAttempt: 1))
            self.transition(to: .restarting(attempt: 1, maxAttempts: self.maxAttempts))
            self.restartGateway()
        }
    }

    private func transition(to next: GatewayHealthState) {
        guard next != state else { return }
        state = next
        onStateChange(next)
    }
}
