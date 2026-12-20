import Foundation
import Security

struct LiveActivitySnapshot: Decodable, Equatable {
    let activeBots: Int
    let queuedTasks: Int
    let waitingTasks: Int
    let updatedAt: Double

    enum CodingKeys: String, CodingKey {
        case activeBots = "active_bots"
        case queuedTasks = "queued_tasks"
        case waitingTasks = "waiting_tasks"
        case updatedAt = "updated_at"
    }
}

struct PairedDeviceInfo: Decodable {
    let deviceId: String
    let name: String
    let platform: String
    let pairToken: String

    enum CodingKeys: String, CodingKey {
        case deviceId = "device_id"
        case name
        case platform
        case pairToken = "pair_token"
    }
}

private struct LiveActivityEnvelope: Decodable {
    let ok: Bool
    let snapshot: LiveActivitySnapshot?
}

private struct PairEnvelope: Decodable {
    let ok: Bool
    let device: PairedDeviceInfo?
}

final class MobileBridgeClient {
    static let shared = MobileBridgeClient()

    private let tokenKey = "com.jenkinsrobotics.jaeger-mobile.pair-token"
    private let deviceIdKey = "com.jenkinsrobotics.jaeger-mobile.device-id"

    var savedDeviceId: String {
        get { UserDefaults.standard.string(forKey: deviceIdKey) ?? "" }
        set { UserDefaults.standard.set(newValue, forKey: deviceIdKey) }
    }

    var savedPairToken: String {
        get { readKeychain(account: tokenKey) ?? "" }
        set { saveKeychain(account: tokenKey, value: newValue) }
    }

    func fetchLiveActivity(baseURL: URL) async -> LiveActivitySnapshot? {
        let url = baseURL.appendingPathComponent("v1/mobile/live-activity")
        var req = URLRequest(url: url)
        req.timeoutInterval = 5
        do {
            let (data, resp) = try await URLSession.shared.data(for: req)
            guard (resp as? HTTPURLResponse)?.statusCode == 200 else { return nil }
            let env = try JSONDecoder().decode(LiveActivityEnvelope.self, from: data)
            return env.ok ? env.snapshot : nil
        } catch {
            return nil
        }
    }

    func pairDevice(baseURL: URL, name: String, platform: String = "ios") async throws -> PairedDeviceInfo {
        let url = baseURL.appendingPathComponent("v1/mobile/pair")
        var req = URLRequest(url: url)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let payload: [String: Any] = [
            "name": name,
            "platform": platform,
            "capabilities": ["push", "live_activity", "voice"],
            "device_id": savedDeviceId,
        ]
        req.httpBody = try JSONSerialization.data(withJSONObject: payload)
        let (data, resp) = try await URLSession.shared.data(for: req)
        guard let http = resp as? HTTPURLResponse, http.statusCode == 200 else {
            throw URLError(.badServerResponse)
        }
        let env = try JSONDecoder().decode(PairEnvelope.self, from: data)
        guard env.ok, let dev = env.device else {
            throw URLError(.cannotParseResponse)
        }
        savedDeviceId = dev.deviceId
        savedPairToken = dev.pairToken
        return dev
    }

    private func saveKeychain(account: String, value: String) {
        let data = Data(value.utf8)
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrAccount as String: account,
        ]
        SecItemDelete(query as CFDictionary)
        var attrs = query
        attrs[kSecValueData as String] = data
        SecItemAdd(attrs as CFDictionary, nil)
    }

    private func readKeychain(account: String) -> String? {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var result: AnyObject?
        guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess,
              let data = result as? Data
        else { return nil }
        return String(data: data, encoding: .utf8)
    }
}
