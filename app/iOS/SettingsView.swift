//  SettingsView.swift  (samo iPhone)
//  Najlakše: na PC-ju pokreni  python assistant.py --qr  i skeniraj QR kod kamerom telefona.

import SwiftUI

struct SettingsView: View {
    @EnvironmentObject private var model: JarvisModel
    @Environment(\.dismiss) private var dismiss
    @State private var testResult: String?
    @State private var testing = false

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Label("On the PC run:  python assistant.py --qr\nthen scan the QR code with the iPhone camera.",
                          systemImage: "qrcode.viewfinder")
                        .font(.footnote)
                }

                Section {
                    TextField("zmaj.local or 192.168.1.20", text: $model.host)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    TextField("Port", text: $model.port)
                        .keyboardType(.numberPad)
                    SecureField("Token", text: $model.token)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                } header: {
                    Text("PC")
                } footer: {
                    Text("Token on the PC:  cat ~/jarvis/remote_token.txt")
                }

                Section {
                    TextField("Xiaomi relay, e.g. 100.70.1.2:8766", text: $model.relay)
                        .keyboardType(.numbersAndPunctuation)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    SecureField("Relay token", text: $model.relayToken)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                } header: {
                    Text("Turn on PC from anywhere (Xiaomi at home)")
                } footer: {
                    Text("On the Xiaomi (Termux) run:  python jarvis_wake_relay.py --qr  and scan the QR code.")
                }

                Section {
                    TextField("MAC, e.g. A8:A1:59:12:34:56", text: $model.mac)
                        .textInputAutocapitalization(.characters)
                        .autocorrectionDisabled()
                    TextField("Broadcast, e.g. 192.168.1.255", text: $model.broadcast)
                        .keyboardType(.numbersAndPunctuation)
                        .autocorrectionDisabled()
                    TextField("Backup shortcut name (optional)", text: $model.wakeShortcut)
                        .autocorrectionDisabled()
                } header: {
                    Text("Turn on PC (Wake-on-LAN)")
                } footer: {
                    Text("If the PC doesn't wake up, make a Shortcut with a Wake-on-LAN app (e.g. Wake Me Up) and enter its name here.")
                }

                Section("Replies") {
                    Toggle("Speak replies on the iPhone", isOn: $model.speakReplies)
                    Toggle("Speak replies on the PC", isOn: $model.speakOnPC)
                }

                Section {
                    Button {
                        testing = true
                        Task {
                            testResult = await model.testConnection()
                            testing = false
                        }
                    } label: {
                        HStack {
                            Text("Test connection")
                            Spacer()
                            if testing { ProgressView() }
                        }
                    }
                    if let testResult {
                        Text(testResult)
                            .foregroundStyle(.secondary)
                    }
                }
            }
            .navigationTitle("Settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                }
            }
        }
    }
}
