import AppleShellCore
import SwiftUI

@main
struct AppleShellApp: App {
    @StateObject private var coordinator = ShellAppCoordinator()

    var body: some Scene {
        WindowGroup {
            AppleShellRootView(coordinator: coordinator)
                .task {
                    coordinator.startDiscovery()
                }
        }
        #if os(macOS)
        .defaultSize(width: 1120, height: 780)
        #endif
    }
}

struct AppleShellRootView: View {
    @ObservedObject var coordinator: ShellAppCoordinator

    var body: some View {
        ZStack(alignment: .top) {
            Color(red: 11.0 / 255.0, green: 14.0 / 255.0, blue: 20.0 / 255.0)
                .ignoresSafeArea()

            if let endpoint = coordinator.activeEndpoint {
                WebViewHost(
                    url: endpoint.url,
                    reloadToken: coordinator.reloadToken,
                    coordinator: coordinator
                )
                .ignoresSafeArea(.container, edges: .all)

                if let errorMessage = coordinator.navigationError {
                    GatewayErrorBanner(
                        endpoint: endpoint,
                        errorMessage: errorMessage,
                        onRetry: { coordinator.retryNavigation() },
                        onSwitchGateway: { coordinator.clearActiveEndpoint() }
                    )
                    .padding(.top, 12)
                    .padding(.horizontal, 16)
                }
            } else {
                GatewayPairingView(coordinator: coordinator)
            }
        }
        .preferredColorScheme(.dark)
    }
}

private struct GatewayErrorBanner: View {
    let endpoint: GatewayEndpoint
    let errorMessage: String
    let onRetry: () -> Void
    let onSwitchGateway: () -> Void

    var body: some View {
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text("Unable to reach \(endpoint.name)")
                    .font(.subheadline.weight(.semibold))
                Text(errorMessage)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
            }
            Spacer(minLength: 8)
            Button("Retry", action: onRetry)
                .buttonStyle(.borderedProminent)
                .controlSize(.small)
            Button("Switch", action: onSwitchGateway)
                .buttonStyle(.bordered)
                .controlSize(.small)
        }
        .padding(12)
        .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .strokeBorder(Color.white.opacity(0.14), lineWidth: 1)
        )
    }
}

private struct GatewayPairingView: View {
    @ObservedObject var coordinator: ShellAppCoordinator
    @State private var manualURL = ""
    @State private var validationError: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            VStack(alignment: .leading, spacing: 6) {
                Text("Connect to Jaeger")
                    .font(.title2.weight(.semibold))
                Text("Select a discovered local Gateway on your network or enter your Tailscale / HTTPS address.")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            }

            HStack(spacing: 8) {
                TextField("https://studio.tailnet.ts.net or http://192.168.1.x:8790", text: $manualURL)
                    .textFieldStyle(.roundedBorder)
                    #if os(iOS)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .keyboardType(.URL)
                    #endif
                Button("Connect") {
                    if coordinator.selectEndpoint(manualURL) {
                        validationError = nil
                    } else {
                        validationError = "Enter a valid local, Tailscale, or HTTPS URL."
                    }
                }
                .buttonStyle(.borderedProminent)
            }

            if let validationError {
                Text(validationError)
                    .font(.caption)
                    .foregroundStyle(.red)
            }

            Divider()

            HStack {
                Text("Discovered Gateways")
                    .font(.headline)
                Spacer()
                Button("Refresh") {
                    coordinator.bonjour.stop()
                    coordinator.bonjour.start()
                }
                .controlSize(.small)
            }

            if coordinator.discoveredEndpoints.isEmpty {
                HStack(spacing: 10) {
                    ProgressView()
                    Text("Listening for _jaeger-gw._tcp via Bonjour…")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
                .padding(.vertical, 8)
            } else {
                ForEach(coordinator.discoveredEndpoints, id: \.id) { endpoint in
                    Button {
                        _ = coordinator.selectEndpoint(endpoint.url.absoluteString, name: endpoint.name)
                    } label: {
                        HStack {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(endpoint.name).font(.body.weight(.medium))
                                Text(endpoint.url.absoluteString)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                            Spacer()
                            Text(endpoint.kind.rawValue)
                                .font(.caption2)
                                .padding(.horizontal, 8)
                                .padding(.vertical, 4)
                                .background(Color.white.opacity(0.08), in: Capsule())
                        }
                        .padding(10)
                        .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                    }
                    .buttonStyle(.plain)
                }
            }

            Spacer()
        }
        .padding(24)
        .frame(maxWidth: 520)
    }
}
