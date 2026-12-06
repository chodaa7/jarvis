//  WatchSync.swift  (Shared: iPhone + Apple Watch)
//  - iPhone šalje podešavanja (adresu PC-ja i token) satu, da ih ne kucaš na satu.
//  - Sat traži od iPhone-a da pošalje "Wake-on-LAN" (sat sam ne može da pošalje taj paket).

import Foundation
import WatchConnectivity

@MainActor
final class WatchSync: NSObject, WCSessionDelegate {
    static let shared = WatchSync()

    /// Sat: stigla su nova podešavanja sa telefona.
    var onSettings: (([String: String]) -> Void)?
    /// Telefon: sat traži da se upali PC.
    var onWakeRequest: (() async -> Bool)?
    /// Telefon: sat šalje komandu preko telefona (radi i na mobilnim podacima, preko Tailscale-a na telefonu).
    var onCommandRequest: ((String, Bool) async -> String)?
    /// Telefon: sat traži status PC-ja (JSON).
    var onStatusRequest: (() async -> String?)?

    private var latestContext: [String: String]?

    func activate() {
        guard WCSession.isSupported() else { return }
        WCSession.default.delegate = self
        WCSession.default.activate()
    }

    #if os(iOS)
    /// Pošalji podešavanja satu (stižu i ako aplikacija na satu trenutno nije otvorena).
    func push(_ settings: [String: String]) {
        latestContext = settings
        guard WCSession.isSupported() else { return }
        let session = WCSession.default
        guard session.activationState == .activated, session.isPaired, session.isWatchAppInstalled else { return }
        try? session.updateApplicationContext(settings)
    }
    #endif

    #if os(watchOS)
    /// Da li je iPhone u blizini (preko njega idu komande).
    nonisolated var phoneReachable: Bool {
        guard WCSession.isSupported() else { return false }
        let session = WCSession.default
        return session.activationState == .activated && session.isReachable
    }

    /// Zamoli iPhone da pošalje Wake-on-LAN paket.
    nonisolated func requestWakeFromPhone() async -> Bool {
        let value = await askPhone(["wake": true], key: "ok")
        return (value as? Bool) ?? false
    }

    /// Pošalji komandu PC-ju preko telefona. nil = telefon nije dostupan.
    nonisolated func relayCommand(_ text: String, confirm: Bool) async -> String? {
        await askPhone(["cmd": text, "confirm": confirm], key: "reply") as? String
    }

    /// Status PC-ja preko telefona (JSON).
    nonisolated func relayStatus() async -> String? {
        let json = await askPhone(["status": true], key: "status") as? String
        return (json?.isEmpty ?? true) ? nil : json
    }

    nonisolated private func askPhone(_ message: [String: Any], key: String) async -> (any Sendable)? {
        guard WCSession.isSupported() else { return nil }
        let session = WCSession.default
        guard session.activationState == .activated else { return nil }
        nonisolated(unsafe) let msg = message
        return await withCheckedContinuation { (continuation: CheckedContinuation<(any Sendable)?, Never>) in
            let once = ResumeOnce()
            session.sendMessage(msg, replyHandler: { reply in
                let value: (any Sendable)?
                if let s = reply[key] as? String {
                    value = s
                } else if let b = reply[key] as? Bool {
                    value = b
                } else {
                    value = nil
                }
                once.run { continuation.resume(returning: value) }
            }, errorHandler: { _ in
                once.run { continuation.resume(returning: nil) }
            })
        }
    }
    #endif

    // MARK: - WCSessionDelegate

    nonisolated func session(_ session: WCSession, activationDidCompleteWith activationState: WCSessionActivationState,
                             error: Error?) {
        #if os(iOS)
        Task { @MainActor in
            if let context = self.latestContext {
                self.push(context)
            }
        }
        #endif
    }

    #if os(iOS)
    nonisolated func sessionDidBecomeInactive(_ session: WCSession) {}

    nonisolated func sessionDidDeactivate(_ session: WCSession) {
        WCSession.default.activate()
    }
    #endif

    nonisolated func session(_ session: WCSession, didReceiveApplicationContext applicationContext: [String: Any]) {
        let settings = applicationContext.compactMapValues { $0 as? String }
        Task { @MainActor in
            self.onSettings?(settings)
        }
    }

    nonisolated func session(_ session: WCSession, didReceiveMessage message: [String: Any],
                             replyHandler: @escaping ([String: Any]) -> Void) {
        let wantsWake = (message["wake"] as? Bool) ?? false
        let wantsStatus = (message["status"] as? Bool) ?? false
        let command = message["cmd"] as? String
        let confirm = (message["confirm"] as? Bool) ?? false
        nonisolated(unsafe) let reply = replyHandler
        Task { @MainActor in
            if let command, let handler = self.onCommandRequest {
                let answer = await handler(command, confirm)
                reply(["reply": answer])
            } else if wantsStatus, let handler = self.onStatusRequest {
                let json = await handler() ?? ""
                reply(["status": json])
            } else {
                var ok = false
                if wantsWake, let handler = self.onWakeRequest {
                    ok = await handler()
                }
                reply(["ok": ok])
            }
        }
    }
}
