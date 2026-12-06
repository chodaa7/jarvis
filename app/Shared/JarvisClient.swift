//  JarvisClient.swift  (Shared: iPhone + Apple Watch)
//  Razgovor sa Jarvis serverom na PC-ju (http://zmaj.local:8765).

import Foundation

/// Status koji PC šalje aplikaciji (/api/status).
nonisolated struct JarvisStatus: Codable, Sendable, Equatable {
    var online: Bool?
    var volume: Int?
    var muted: Bool?
    var output: String?      // "speakers" ili "headphones"
    var song: String?        // "Jala Brat - Kamikaza"
    var cpuTemp: Double?
}

nonisolated enum JarvisError: LocalizedError {
    case notConfigured
    case badToken
    case unreachable
    case server(String)

    var errorDescription: String? {
        switch self {
        case .notConfigured: return "Set the PC address and token in Settings."
        case .badToken: return "Wrong token. Check Settings."
        case .unreachable: return "PC is not reachable. Is it on and on the same Wi-Fi?"
        case .server(let message): return message
        }
    }
}

nonisolated private struct CommandReply: Decodable {
    var reply: String?
    var source: String?
    var error: String?
}

nonisolated struct JarvisClient: Sendable {
    let host: String
    let port: Int
    let token: String

    var isConfigured: Bool { !host.isEmpty && !token.isEmpty }

    private func url(_ path: String) -> URL? {
        let h = host.trimmingCharacters(in: .whitespacesAndNewlines)
        return URL(string: "http://\(h):\(port)\(path)")
    }

    private func request(_ path: String, method: String = "GET", body: Data? = nil,
                         timeout: TimeInterval = 20) throws -> URLRequest {
        guard isConfigured, let url = url(path) else { throw JarvisError.notConfigured }
        var req = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeout)
        req.httpMethod = method
        req.setValue("Bearer \(token.trimmingCharacters(in: .whitespacesAndNewlines))", forHTTPHeaderField: "Authorization")
        if let body {
            req.httpBody = body
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        return req
    }

    /// Pošalji komandu ("pause playback"). Vraća Jarvisov odgovor.
    func send(_ text: String, confirm: Bool = false, speakOnPC: Bool = false) async throws -> String {
        let payload: [String: Any] = ["text": text, "confirm": confirm, "speak_on_pc": speakOnPC]
        let body = try JSONSerialization.data(withJSONObject: payload)
        let req = try request("/api/command", method: "POST", body: body)
        let result: (Data, URLResponse)
        do {
            result = try await URLSession.shared.data(for: req)
        } catch {
            throw JarvisError.unreachable
        }
        let (data, response) = result
        let code = (response as? HTTPURLResponse)?.statusCode ?? 0
        if code == 401 { throw JarvisError.badToken }
        let decoded = try? JSONDecoder().decode(CommandReply.self, from: data)
        guard code == 200 else { throw JarvisError.server(decoded?.error ?? "PC error (HTTP \(code))") }
        let reply = decoded?.reply ?? ""
        return reply.isEmpty ? "Done" : reply
    }

    /// HTTP kod za /api/ping: 200 = sve OK, 401 = pogrešan token, nil = PC nije dostupan.
    func pingCode(timeout: TimeInterval = 3) async -> Int? {
        guard let req = try? request("/api/ping", timeout: timeout) else { return nil }
        guard let result = try? await URLSession.shared.data(for: req) else { return nil }
        return (result.1 as? HTTPURLResponse)?.statusCode
    }

    func ping() async -> Bool { await pingCode() == 200 }

    func status() async -> JarvisStatus? {
        guard let req = try? request("/api/status", timeout: 4) else { return nil }
        guard let result = try? await URLSession.shared.data(for: req),
              (result.1 as? HTTPURLResponse)?.statusCode == 200 else { return nil }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try? decoder.decode(JarvisStatus.self, from: result.0)
    }
}

/// Paljenje PC-ja preko starog Android telefona kod kuće (jarvis_wake_relay.py u Termux-u).
/// Ide preko Tailscale-a, pa radi i na mobilnim podacima.
nonisolated enum WakeRelay {
    static func wake(relay: String, token: String, mac: String, broadcast: String) async -> Bool {
        let r = relay.trimmingCharacters(in: .whitespacesAndNewlines)
        let t = token.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !r.isEmpty, !t.isEmpty,
              let url = URL(string: "http://\(r.contains(":") ? r : r + ":8766")/wake") else { return false }
        var req = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 8)
        req.httpMethod = "POST"
        req.setValue("Bearer \(t)", forHTTPHeaderField: "Authorization")
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        var payload: [String: String] = [:]
        if !mac.isEmpty { payload["mac"] = mac }
        if !broadcast.isEmpty { payload["broadcast"] = broadcast }
        req.httpBody = try? JSONSerialization.data(withJSONObject: payload)
        guard let result = try? await URLSession.shared.data(for: req) else { return false }
        return (result.1 as? HTTPURLResponse)?.statusCode == 200
    }
}

/// Pomoćnik: osigurava da se continuation nastavi tačno jednom.
nonisolated final class ResumeOnce: @unchecked Sendable {
    private let lock = NSLock()
    private var done = false

    func run(_ body: () -> Void) {
        lock.lock()
        defer { lock.unlock() }
        guard !done else { return }
        done = true
        body()
    }
}
