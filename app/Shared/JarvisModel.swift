//  JarvisModel.swift  (Shared: iPhone + Apple Watch)
//  Stanje aplikacije: podešavanja, status PC-ja, slanje komandi, paljenje PC-ja.

import SwiftUI
import Foundation
#if os(iOS)
import UIKit
import AVFoundation
#elseif os(watchOS)
import WatchKit
#endif

private enum Key {
    static let host = "host"
    static let port = "port"
    static let token = "token"
    static let mac = "mac"
    static let broadcast = "broadcast"
    static let wakeShortcut = "wakeShortcut"
    static let relay = "relay"
    static let relayToken = "relayToken"
    static let speakReplies = "speakReplies"
    static let speakOnPC = "speakOnPC"
}

@MainActor
final class JarvisModel: ObservableObject {
    // MARK: Podešavanja (čuvaju se; iPhone ih automatski šalje satu)
    @Published var host: String { didSet { save() } }
    @Published var port: String { didSet { save() } }
    @Published var token: String { didSet { save() } }
    @Published var mac: String { didSet { save() } }
    @Published var broadcast: String { didSet { save() } }
    @Published var wakeShortcut: String { didSet { save() } }
    @Published var relay: String { didSet { save() } }        // Xiaomi kod kuće, npr. 100.70.1.2:8766
    @Published var relayToken: String { didSet { save() } }
    @Published var speakReplies: Bool { didSet { save() } }
    @Published var speakOnPC: Bool { didSet { save() } }

    // MARK: Stanje
    @Published var online: Bool?            // nil = još ne znamo
    @Published var status: JarvisStatus?
    @Published var lastReply = ""
    @Published var busy = false
    @Published var waking = false

    private let defaults = UserDefaults.standard
    private var loading = true
    #if os(iOS)
    private let synthesizer = AVSpeechSynthesizer()
    #endif

    init() {
        let d = UserDefaults.standard
        _host = Published(initialValue: d.string(forKey: Key.host) ?? "zmaj.local")
        _port = Published(initialValue: d.string(forKey: Key.port) ?? "8765")
        _token = Published(initialValue: d.string(forKey: Key.token) ?? "")
        _mac = Published(initialValue: d.string(forKey: Key.mac) ?? "")
        _broadcast = Published(initialValue: d.string(forKey: Key.broadcast) ?? "")
        _wakeShortcut = Published(initialValue: d.string(forKey: Key.wakeShortcut) ?? "")
        _relay = Published(initialValue: d.string(forKey: Key.relay) ?? "")
        _relayToken = Published(initialValue: d.string(forKey: Key.relayToken) ?? "")
        _speakReplies = Published(initialValue: d.object(forKey: Key.speakReplies) as? Bool ?? false)
        _speakOnPC = Published(initialValue: d.object(forKey: Key.speakOnPC) as? Bool ?? false)
        loading = false

        WatchSync.shared.onSettings = { [weak self] settings in
            self?.apply(settings: settings)
        }
        #if os(iOS)
        WatchSync.shared.onWakeRequest = { [weak self] in
            guard let self else { return false }
            return await self.wake()
        }
        // Sat šalje komande preko telefona (telefon ima Tailscale, pa radi i na mobilnim podacima)
        WatchSync.shared.onCommandRequest = { [weak self] text, confirm in
            guard let self else { return "iPhone app is not ready." }
            let client = self.client
            let speakPC = self.speakOnPC
            do {
                return try await client.send(text, confirm: confirm, speakOnPC: speakPC)
            } catch {
                return (error as? LocalizedError)?.errorDescription ?? error.localizedDescription
            }
        }
        WatchSync.shared.onStatusRequest = { [weak self] in
            guard let self, let status = await self.client.status(),
                  let data = try? JSONEncoder().encode(status) else { return nil }
            return String(data: data, encoding: .utf8)
        }
        #endif
        WatchSync.shared.activate()
        #if os(iOS)
        WatchSync.shared.push(settingsForWatch)
        #endif
    }

    var client: JarvisClient {
        JarvisClient(host: host, port: Int(port) ?? 8765, token: token)
    }

    var isConfigured: Bool { client.isConfigured }

    // MARK: - Komande

    func run(_ command: JarvisCommand, confirmed: Bool = false) {
        send(command.text, confirm: confirmed)
    }

    func send(_ text: String, confirm: Bool = false) {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return }
        if Self.isWakePhrase(t) {   // "turn on the PC" - PC je ugašen, pa ovo radi telefon sam
            Task { await wakeAndWait() }
            return
        }
        tapFeedback()
        busy = true
        let client = self.client
        let speakPC = speakOnPC
        Task {
            #if os(watchOS)
            // Sat: kad je telefon blizu, komanda ide preko njega (radi kod kuće i na mobilnim podacima)
            if WatchSync.shared.phoneReachable,
               let reply = await WatchSync.shared.relayCommand(t, confirm: confirm) {
                finish(reply, ok: true)
                await refresh()
                return
            }
            #endif
            do {
                let reply = try await client.send(t, confirm: confirm, speakOnPC: speakPC)
                finish(reply, ok: true)
                await refresh()
            } catch {
                finish((error as? LocalizedError)?.errorDescription ?? error.localizedDescription, ok: false)
            }
        }
    }

    private func finish(_ reply: String, ok: Bool) {
        busy = false
        lastReply = reply
        if ok { online = true }
        resultFeedback(ok)
        speakIfNeeded(reply)
    }

    static func isWakePhrase(_ text: String) -> Bool {
        let s = text.lowercased()
        // cela rečenica mora biti "turn on the PC" / "wake up my computer" / "boot ubuntu" (ne "turn on dark mode on the PC")
        let pattern = #"^(jarvis,? )?(please )?(turn on|power on|power up|switch on|wake up|wake|boot( up| into)?|start)( up)? (the |my )?(pc|computer|ubuntu|desktop)( please)?[.!]?$"#
        return s.range(of: pattern, options: .regularExpression) != nil
    }

    // MARK: - Status

    /// Osvežava status dok je ekran otvoren (.task u View-u ga prekida kad se zatvori).
    func statusLoop() async {
        while !Task.isCancelled {
            await refresh()
            #if os(watchOS)
            let pause: Double = 15
            #else
            let pause: Double = online == true ? 5 : 8
            #endif
            try? await Task.sleep(for: .seconds(pause))
        }
    }

    func refresh() async {
        #if os(watchOS)
        if WatchSync.shared.phoneReachable {
            if let json = await WatchSync.shared.relayStatus(),
               let data = json.data(using: .utf8),
               let st = try? JSONDecoder().decode(JarvisStatus.self, from: data) {
                status = st
                online = true
            } else {
                status = nil
                if !waking { online = false }
            }
            return
        }
        #endif
        guard isConfigured else {
            online = nil
            status = nil
            return
        }
        if let st = await client.status() {
            status = st
            online = true
        } else {
            status = nil
            if !waking { online = false }
        }
    }

    func testConnection() async -> String {
        guard isConfigured else { return "Fill in the PC address and the token." }
        switch await client.pingCode() {
        case 200?: return "Connected to Jarvis."
        case 401?: return "PC found, but the token is wrong."
        case let code?: return "PC answered with error \(code)."
        case nil: return "PC is not reachable. Same Wi-Fi? Is Jarvis running?"
        }
    }

    // MARK: - Paljenje PC-ja (Wake-on-LAN)

    /// Pošalji "magic packet". Na satu: zamoli telefon da ga pošalje.
    func wake() async -> Bool {
        #if os(iOS)
        // 1) preko Xiaomija kod kuće (radi i na mobilnim podacima, preko Tailscale-a)
        if !relay.isEmpty, !relayToken.isEmpty,
           await WakeRelay.wake(relay: relay, token: relayToken, mac: mac, broadcast: broadcast) {
            return true
        }
        // 2) direktno sa iPhone-a (samo kad si na kućnom Wi-Fi-ju)
        var sent = false
        if !mac.isEmpty {
            var targets: [String] = []
            for t in [broadcast, "255.255.255.255", host] where !t.isEmpty && !targets.contains(t) {
                targets.append(t)
            }
            let ports: [UInt16] = [9, 7]
            for target in targets {
                for port in ports {
                    let ok = await WakeOnLAN.send(mac: mac, to: target, port: port)
                    if ok { sent = true }
                }
            }
        }
        if !sent, !wakeShortcut.isEmpty,
           let name = wakeShortcut.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed),
           let url = URL(string: "shortcuts://run-shortcut?name=\(name)") {
            sent = await UIApplication.shared.open(url)
        }
        return sent
        #else
        return await WatchSync.shared.requestWakeFromPhone()
        #endif
    }

    /// Upali PC i čekaj da Ubuntu i Jarvis odgovore.
    func wakeAndWait() async {
        guard !waking else { return }
        #if os(iOS)
        if mac.isEmpty && wakeShortcut.isEmpty && relay.isEmpty {
            lastReply = "Add the PC's MAC address in Settings first."
            return
        }
        #endif
        if online == true {
            lastReply = "The PC is already on."
            return
        }
        waking = true
        tapFeedback()
        lastReply = "Sending the wake signal…"
        guard await wake() else {
            waking = false
            lastReply = "Couldn't send the wake signal. Check MAC and broadcast in Settings."
            resultFeedback(false)
            return
        }
        lastReply = "PC is starting… Ubuntu and Jarvis need about a minute."
        for _ in 0..<45 {
            try? await Task.sleep(for: .seconds(4))
            if Task.isCancelled { break }
            if await isPCUp() {
                online = true
                waking = false
                finish("The PC is on and Jarvis is listening.", ok: true)
                await refresh()
                return
            }
        }
        waking = false
        lastReply = "The PC didn't answer in 3 minutes. Check Wake-on-LAN and auto-login."
        resultFeedback(false)
    }

    /// Da li PC odgovara (sat proverava preko telefona kad je telefon blizu).
    private func isPCUp() async -> Bool {
        #if os(watchOS)
        if WatchSync.shared.phoneReachable {
            return await WatchSync.shared.relayStatus() != nil
        }
        #endif
        return await client.ping()
    }

    // MARK: - Podešavanja

    /// jarvis://setup?host=zmaj.local&port=8765&token=...&mac=...&broadcast=...  (QR kod sa PC-ja)
    func configure(from url: URL) {
        guard url.scheme == "jarvis",
              let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems else { return }
        var values: [String: String] = [:]
        for item in items {
            if let value = item.value { values[item.name] = value }
        }
        apply(settings: values)
        lastReply = "Settings imported from the PC."
        Task { await refresh() }
    }

    func apply(settings s: [String: String]) {
        if let v = s["host"], !v.isEmpty { host = v }
        if let v = s["port"], !v.isEmpty { port = v }
        if let v = s["token"], !v.isEmpty { token = v }
        if let v = s["mac"] { mac = v }
        if let v = s["broadcast"] { broadcast = v }
        if let v = s["speakOnPC"] { speakOnPC = (v == "1") }
        if let v = s["relay"], !v.isEmpty { relay = v }
        if let v = s["relay_token"], !v.isEmpty { relayToken = v }
    }

    private var settingsForWatch: [String: String] {
        ["host": host, "port": port, "token": token, "speakOnPC": speakOnPC ? "1" : "0"]
    }

    private func save() {
        guard !loading else { return }
        defaults.set(host, forKey: Key.host)
        defaults.set(port, forKey: Key.port)
        defaults.set(token, forKey: Key.token)
        defaults.set(mac, forKey: Key.mac)
        defaults.set(broadcast, forKey: Key.broadcast)
        defaults.set(wakeShortcut, forKey: Key.wakeShortcut)
        defaults.set(relay, forKey: Key.relay)
        defaults.set(relayToken, forKey: Key.relayToken)
        defaults.set(speakReplies, forKey: Key.speakReplies)
        defaults.set(speakOnPC, forKey: Key.speakOnPC)
        #if os(iOS)
        WatchSync.shared.push(settingsForWatch)
        #endif
    }

    // MARK: - Glas i vibracija

    private func speakIfNeeded(_ text: String) {
        #if os(iOS)
        guard speakReplies, !text.isEmpty else { return }
        let session = AVAudioSession.sharedInstance()
        try? session.setCategory(.playback, mode: .spokenAudio, options: [.duckOthers])
        try? session.setActive(true)
        let utterance = AVSpeechUtterance(string: text)
        utterance.voice = AVSpeechSynthesisVoice(language: "en-US")
        synthesizer.speak(utterance)
        #endif
    }

    private func tapFeedback() {
        #if os(iOS)
        UIImpactFeedbackGenerator(style: .light).impactOccurred()
        #elseif os(watchOS)
        WKInterfaceDevice.current().play(.click)
        #endif
    }

    private func resultFeedback(_ ok: Bool) {
        #if os(iOS)
        UINotificationFeedbackGenerator().notificationOccurred(ok ? .success : .error)
        #elseif os(watchOS)
        WKInterfaceDevice.current().play(ok ? .success : .failure)
        #endif
    }
}
