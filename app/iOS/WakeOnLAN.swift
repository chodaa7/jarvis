//  WakeOnLAN.swift  (samo iPhone)
//  Šalje "magic packet" mrežnoj kartici PC-ja da bi se upalio.
//  Napomena: iOS za broadcast ponekad traži posebnu Apple dozvolu (multicast entitlement).
//  Ako direktno slanje ne radi, u podešavanjima upiši ime rezervne Prečice (npr. iz aplikacije "Wake Me Up").

import Foundation
import Network

enum WakeOnLAN {
    /// 6 x 0xFF + 16 x MAC adresa
    nonisolated static func packet(mac: String) -> Data? {
        let hex = mac.replacingOccurrences(of: "[^0-9A-Fa-f]", with: "", options: .regularExpression)
        guard hex.count == 12 else { return nil }
        var bytes: [UInt8] = []
        var index = hex.startIndex
        while index < hex.endIndex {
            let next = hex.index(index, offsetBy: 2)
            guard let byte = UInt8(hex[index..<next], radix: 16) else { return nil }
            bytes.append(byte)
            index = next
        }
        var data = Data(repeating: 0xFF, count: 6)
        for _ in 0..<16 { data.append(contentsOf: bytes) }
        return data
    }

    /// true = paket je poslat (ne znači da se PC sigurno upalio).
    nonisolated static func send(mac: String, to host: String, port: UInt16 = 9) async -> Bool {
        guard let data = packet(mac: mac), let nwPort = NWEndpoint.Port(rawValue: port) else { return false }
        let connection = NWConnection(host: NWEndpoint.Host(host), port: nwPort, using: .udp)
        let queue = DispatchQueue(label: "jarvis.wol")
        return await withCheckedContinuation { (continuation: CheckedContinuation<Bool, Never>) in
            let once = ResumeOnce()
            connection.stateUpdateHandler = { state in
                switch state {
                case .ready:
                    connection.send(content: data, completion: .contentProcessed { error in
                        once.run { continuation.resume(returning: error == nil) }
                        connection.cancel()
                    })
                case .failed, .waiting:
                    once.run { continuation.resume(returning: false) }
                    connection.cancel()
                default:
                    break
                }
            }
            connection.start(queue: queue)
            queue.asyncAfter(deadline: .now() + 3) {
                once.run { continuation.resume(returning: false) }
                connection.cancel()
            }
        }
    }
}
