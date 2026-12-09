import AppleShellCore
import Foundation
import Network

@MainActor
final class BonjourBrowserAdapter: ObservableObject {
    @Published private(set) var discoveredEndpoints: [GatewayEndpoint] = []
    var onEndpointsChanged: (([GatewayEndpoint]) -> Void)?

    private var browser: NWBrowser?
    private var activeResolutions: [String: NWConnection] = [:]
    private var resolvedByKey: [String: GatewayEndpoint] = [:]

    func start() {
        guard browser == nil else { return }
        let params = NWParameters.tcp
        params.includePeerToPeer = true
        let descriptor = NWBrowser.Descriptor.bonjour(type: GatewayURLPolicy.bonjourServiceType, domain: "local.")
        let nwBrowser = NWBrowser(for: descriptor, using: params)
        nwBrowser.browseResultsChangedHandler = { [weak self] results, _ in
            Task { @MainActor in
                self?.handleResults(results)
            }
        }
        nwBrowser.start(queue: .main)
        browser = nwBrowser
    }

    func stop() {
        browser?.cancel()
        browser = nil
        for (_, connection) in activeResolutions {
            connection.cancel()
        }
        activeResolutions.removeAll()
    }

    private func handleResults(_ results: Set<NWBrowser.Result>) {
        var currentKeys = Set<String>()
        for result in results {
            guard case .service(let name, let type, let domain, _) = result.endpoint else { continue }
            let key = "\(name)|\(type)|\(domain)"
            currentKeys.insert(key)

            var txt: [String: String] = [:]
            if case .bonjour(let txtRecord) = result.metadata {
                txt = txtRecord.dictionary
            }

            if activeResolutions[key] == nil && resolvedByKey[key] == nil {
                resolveService(key: key, name: name, endpoint: result.endpoint, txt: txt)
            }
        }

        for staleKey in Set(resolvedByKey.keys).subtracting(currentKeys) {
            resolvedByKey.removeValue(forKey: staleKey)
            activeResolutions[staleKey]?.cancel()
            activeResolutions.removeValue(forKey: staleKey)
        }
        publishSorted()
    }

    private func resolveService(key: String, name: String, endpoint: NWEndpoint, txt: [String: String]) {
        let params = NWParameters.tcp
        params.includePeerToPeer = true
        let connection = NWConnection(to: endpoint, using: params)
        activeResolutions[key] = connection
        connection.stateUpdateHandler = { [weak self] state in
            switch state {
            case .ready:
                let remote = connection.currentPath?.remoteEndpoint
                Task { @MainActor [weak self] in
                    guard let self else { return }
                    if case .hostPort(let host, let port) = remote,
                       let hostString = Self.extractHostString(host),
                       let resolved = GatewayURLPolicy.resolveFromBonjour(
                           name: name,
                           host: hostString,
                           port: Int(port.rawValue),
                           txt: txt
                       ) {
                        self.resolvedByKey[key] = resolved
                        self.publishSorted()
                    }
                    self.activeResolutions[key]?.cancel()
                    self.activeResolutions.removeValue(forKey: key)
                }
            case .failed, .cancelled:
                Task { @MainActor [weak self] in
                    self?.activeResolutions.removeValue(forKey: key)
                }
            default:
                break
            }
        }
        connection.start(queue: .main)
    }

    private func publishSorted() {
        var registry = GatewayRegistry()
        for endpoint in resolvedByKey.values {
            registry.upsert(endpoint)
        }
        discoveredEndpoints = registry.endpoints
        onEndpointsChanged?(discoveredEndpoints)
    }

    nonisolated private static func extractHostString(_ host: NWEndpoint.Host) -> String? {
        switch host {
        case .name(let hostname, _):
            return hostname
        case .ipv4(let address):
            return address.debugDescription.split(separator: "%").first.map(String.init)
        case .ipv6(let address):
            let clean = address.debugDescription.split(separator: "%").first.map(String.init) ?? ""
            return clean.isEmpty ? nil : "[\(clean)]"
        @unknown default:
            return nil
        }
    }
}
