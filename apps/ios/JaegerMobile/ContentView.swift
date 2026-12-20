import AVFoundation
import SwiftUI
import WebKit

struct ContentView: View {
    @AppStorage("jaegerServerURL") private var serverURLString: String = ""
    @State private var isLoading: Bool = false
    @State private var loadError: String? = nil
    @State private var reloadTrigger: UUID = UUID()
    @State private var showSettings: Bool = false
    @State private var liveSnapshot: LiveActivitySnapshot? = nil

    var body: some View {
        ZStack(alignment: .topTrailing) {
            if let url = try? GatewayURL.configuredServer(serverURLString) {
                NexusWebView(
                    url: url,
                    reloadTrigger: reloadTrigger,
                    isLoading: $isLoading,
                    loadError: $loadError
                )
                .ignoresSafeArea(.container, edges: .bottom)
            } else {
                VStack(spacing: 12) {
                    Image(systemName: "network")
                        .font(.largeTitle)
                    Text("Connect to your Jaeger server")
                        .font(.headline)
                    Button("Configure Server") { showSettings = true }
                        .buttonStyle(.borderedProminent)
                }
                .padding()
            }

            if let err = loadError {
                VStack(spacing: 14) {
                    Image(systemName: "wifi.slash")
                        .font(.system(size: 36))
                        .foregroundStyle(.secondary)
                    Text("Cannot reach Jaeger")
                        .font(.headline)
                    Text(err)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .multilineTextAlignment(.center)
                        .padding(.horizontal)
                    HStack(spacing: 12) {
                        Button("Retry") {
                            loadError = nil
                            reloadTrigger = UUID()
                        }
                        .buttonStyle(.borderedProminent)
                        Button("Settings") { showSettings = true }
                            .buttonStyle(.bordered)
                    }
                }
                .padding(24)
                .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 16))
                .padding()
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            }

            HStack(spacing: 8) {
                if let snap = liveSnapshot, (snap.activeBots > 0 || snap.queuedTasks > 0) {
                    Text("\(snap.activeBots) active · \(snap.queuedTasks) queued")
                        .font(.caption2.monospacedDigit())
                        .padding(.horizontal, 8)
                        .padding(.vertical, 5)
                        .background(.ultraThinMaterial, in: Capsule())
                }
                if isLoading {
                    ProgressView()
                        .controlSize(.small)
                }
                Button {
                    loadError = nil
                    reloadTrigger = UUID()
                } label: {
                    Image(systemName: "arrow.clockwise")
                        .font(.system(size: 14, weight: .semibold))
                        .padding(8)
                        .background(.ultraThinMaterial, in: Circle())
                }
                .accessibilityLabel("Reload Jaeger")

                Button {
                    showSettings = true
                } label: {
                    Image(systemName: "gearshape")
                        .font(.system(size: 14, weight: .semibold))
                        .padding(8)
                        .background(.ultraThinMaterial, in: Circle())
                }
                .accessibilityLabel("Server Settings")
            }
            .padding(.top, 8)
            .padding(.trailing, 12)
        }
        .sheet(isPresented: $showSettings) {
            ServerSettingsSheet(serverURLString: $serverURLString) {
                loadError = nil
                liveSnapshot = nil
                isLoading = true
                reloadTrigger = UUID()
                refreshLiveActivity()
            }
        }
        .onAppear {
            guard (try? GatewayURL.configuredServer(serverURLString)) != nil else {
                showSettings = true
                return
            }
            isLoading = true
            refreshLiveActivity()
        }
    }

    private func refreshLiveActivity() {
        guard let url = try? GatewayURL.configuredServer(serverURLString) else { return }
        configureAudioSession()
        Task {
            liveSnapshot = await MobileBridgeClient.shared.fetchLiveActivity(baseURL: url)
        }
    }

    private func configureAudioSession() {
        #if os(iOS)
        let session = AVAudioSession.sharedInstance()
        try? session.setCategory(
            .playAndRecord,
            mode: .voiceChat,
            options: [.defaultToSpeaker, .allowBluetoothHFP]
        )
        #endif
    }
}

private struct ServerSettingsSheet: View {
    @Binding var serverURLString: String
    var onSave: () -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var draftURL: String = ""
    @State private var pairStatus: String = ""
    @State private var pairing: Bool = false
    private var server: URL? { try? GatewayURL.configuredServer(draftURL) }

    var body: some View {
        NavigationStack {
            Form {
                Section("Jaeger Gateway (Tailscale HTTPS)") {
                    TextField("https://your-mac.example.ts.net", text: $draftURL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                    if !draftURL.isEmpty && server == nil {
                        Text("Enter an HTTPS address without a username or password.")
                            .font(.caption)
                    }
                }
                Section("Mobile Pairing") {
                    Button(pairing ? "Pairing…" : "Pair This Device with Jaeger") {
                        guard let url = server else { return }
                        pairing = true
                        pairStatus = ""
                        Task {
                            do {
                                let dev = try await MobileBridgeClient.shared.pairDevice(baseURL: url, name: UIDevice.current.name)
                                pairStatus = "Paired as \(dev.deviceId)"
                            } catch {
                                pairStatus = "Pairing failed: \(error.localizedDescription)"
                            }
                            pairing = false
                        }
                    }
                    .disabled(pairing || server == nil)
                    if !pairStatus.isEmpty {
                        Text(pairStatus).font(.caption).foregroundStyle(.secondary)
                    } else if !MobileBridgeClient.shared.savedDeviceId.isEmpty {
                        Text("Paired ID: \(MobileBridgeClient.shared.savedDeviceId)").font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
            .navigationTitle("Jaeger Connection")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") {
                        serverURLString = draftURL.trimmingCharacters(in: .whitespacesAndNewlines)
                        onSave()
                        dismiss()
                    }
                    .disabled(pairing || server == nil)
                }
            }
            .onAppear { draftURL = serverURLString }
        }
    }
}

struct NexusWebView: UIViewRepresentable {
    let url: URL
    let reloadTrigger: UUID
    @Binding var isLoading: Bool
    @Binding var loadError: String?

    func makeCoordinator() -> Coordinator {
        Coordinator(isLoading: $isLoading, loadError: $loadError)
    }

    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.allowsInlineMediaPlayback = true
        config.mediaTypesRequiringUserActionForPlayback = []
        config.defaultWebpagePreferences.allowsContentJavaScript = true

        let webView = WKWebView(frame: .zero, configuration: config)
        webView.navigationDelegate = context.coordinator
        webView.uiDelegate = context.coordinator
        webView.allowsBackForwardNavigationGestures = true
        webView.scrollView.bounces = true
        context.coordinator.lastReloadTrigger = reloadTrigger
        context.coordinator.lastLoadedURL = url
        webView.load(URLRequest(url: url))
        return webView
    }

    func updateUIView(_ webView: WKWebView, context: Context) {
        if context.coordinator.lastReloadTrigger != reloadTrigger || context.coordinator.lastLoadedURL != url {
            context.coordinator.lastReloadTrigger = reloadTrigger
            context.coordinator.lastLoadedURL = url
            webView.load(URLRequest(url: url))
        }
    }

    final class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate {
        @Binding var isLoading: Bool
        @Binding var loadError: String?
        var lastReloadTrigger: UUID = UUID()
        var lastLoadedURL: URL?

        init(isLoading: Binding<Bool>, loadError: Binding<String?>) {
            _isLoading = isLoading
            _loadError = loadError
        }

        func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
            isLoading = true
            loadError = nil
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            isLoading = false
        }

        func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
            isLoading = false
            if (error as NSError).code != NSURLErrorCancelled {
                loadError = error.localizedDescription
            }
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            isLoading = false
            if (error as NSError).code != NSURLErrorCancelled {
                loadError = error.localizedDescription
            }
        }

        func webView(
            _ webView: WKWebView,
            requestMediaCapturePermissionFor origin: WKSecurityOrigin,
            initiatedByFrame frame: WKFrameInfo,
            type: WKMediaCaptureType,
            decisionHandler: @escaping (WKPermissionDecision) -> Void
        ) {
            decisionHandler(.grant)
        }
    }
}
