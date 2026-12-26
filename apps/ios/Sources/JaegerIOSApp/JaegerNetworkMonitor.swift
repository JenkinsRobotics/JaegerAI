import Foundation
import Network

/// Watches Wi-Fi / Cellular / Wired / Offline transitions via `NWPathMonitor`
/// so the WebUI and Gateway connection recover smoothly when switching networks
/// (e.g. leaving home Wi-Fi onto 5G + Tailscale).
final class JaegerNetworkMonitor {
    struct Snapshot: Equatable {
        let online: Bool
        let interface: String
        let constrained: Bool
        let expensive: Bool
    }

    private let monitor = NWPathMonitor()
    private let queue = DispatchQueue(label: "com.jenkinsrobotics.jaeger.ios.network", qos: .utility)
    private let onChange: (Snapshot) -> Void
    private var last: Snapshot?

    init(onChange: @escaping (Snapshot) -> Void) {
        self.onChange = onChange
        monitor.pathUpdateHandler = { [weak self] path in
            let snap = Self.snapshot(for: path)
            DispatchQueue.main.async {
                guard let self, self.last != snap else { return }
                self.last = snap
                self.onChange(snap)
            }
        }
        monitor.start(queue: queue)
    }

    deinit {
        monitor.cancel()
    }

    var current: Snapshot? { last }

    private static func snapshot(for path: NWPath) -> Snapshot {
        let online = path.status == .satisfied
        let iface: String
        if !online {
            iface = "offline"
        } else if path.usesInterfaceType(.wifi) {
            iface = "wifi"
        } else if path.usesInterfaceType(.cellular) {
            iface = "cellular"
        } else if path.usesInterfaceType(.wiredEthernet) {
            iface = "wired"
        } else {
            iface = "other"
        }
        return Snapshot(
            online: online,
            interface: iface,
            constrained: path.isConstrained,
            expensive: path.isExpensive
        )
    }
}
