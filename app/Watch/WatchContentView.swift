//  WatchContentView.swift  (samo Apple Watch)
//  Status, "Talk" (diktiranje), staklena dugmad i paljenje PC-ja preko iPhone-a.

import SwiftUI

struct WatchContentView: View {
    @EnvironmentObject private var model: JarvisModel
    @State private var spoken = ""
    @State private var pending: JarvisCommand?

    private let columns = [GridItem(.flexible(), spacing: 8), GridItem(.flexible(), spacing: 8)]

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 10) {
                    HStack(spacing: 6) {
                        Circle()
                            .fill(statusColor)
                            .frame(width: 8, height: 8)
                        Text(statusTitle)
                            .font(.footnote)
                            .lineLimit(1)
                        Spacer(minLength: 0)
                    }

                    if let song = model.status?.song {
                        Label(song, systemImage: "music.note")
                            .font(.caption2)
                            .lineLimit(1)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }

                    // Dodir otvara diktiranje / tastaturu na satu
                    TextField("Talk to Jarvis", text: $spoken)
                        .onSubmit {
                            let text = spoken
                            spoken = ""
                            model.send(text)
                        }

                    if !model.lastReply.isEmpty {
                        Text(model.busy ? "…" : model.lastReply)
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }

                    GlassGroup(spacing: 8) {
                        LazyVGrid(columns: columns, spacing: 8) {
                            ForEach(CommandSets.watch) { command in
                                CommandButton(cmd: command, compact: true) { tap(command) }
                            }
                        }
                    }

                    Button {
                        Task { await model.wakeAndWait() }
                    } label: {
                        Label(model.waking ? "Starting…" : "Turn on PC", systemImage: "power")
                            .frame(maxWidth: .infinity)
                    }
                    .jarvisButtonStyle(prominent: true)
                    .tint(.green)
                    .disabled(model.waking || model.online == true)
                }
                .padding(.horizontal, 4)
            }
            .navigationTitle("Jarvis")
        }
        .alert(pending?.confirm ?? "", isPresented: Binding(
            get: { pending != nil },
            set: { if !$0 { pending = nil } }
        )) {
            Button("Yes", role: .destructive) {
                if let command = pending { model.run(command, confirmed: true) }
                pending = nil
            }
            Button("Cancel", role: .cancel) { pending = nil }
        }
        .task { await model.statusLoop() }
    }

    private var statusColor: Color {
        if model.waking { return .orange }
        switch model.online {
        case true?: return .green
        case false?: return .red
        case nil: return .gray
        }
    }

    private var statusTitle: String {
        if model.waking { return "Starting PC…" }
        if !model.isConfigured && model.online == nil { return "Open Jarvis on iPhone" }
        switch model.online {
        case true?: return "PC online"
        case false?: return "PC offline"
        case nil: return "Connecting…"
        }
    }

    private func tap(_ command: JarvisCommand) {
        if command.confirm != nil {
            pending = command
        } else {
            model.run(command)
        }
    }
}
