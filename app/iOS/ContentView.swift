//  ContentView.swift  (samo iPhone)
//  Glavni ekran: status PC-ja, mikrofon, polje za kucanje i staklena dugmad.

import SwiftUI

struct ContentView: View {
    @EnvironmentObject private var model: JarvisModel
    @StateObject private var speech = SpeechRecognizer()
    @State private var input = ""
    @State private var showSettings = false
    @State private var pending: JarvisCommand?
    @FocusState private var inputFocused: Bool

    private let columns = [GridItem(.adaptive(minimum: 96), spacing: 12)]

    var body: some View {
        NavigationStack {
            ZStack {
                JarvisBackground()
                ScrollView {
                    VStack(spacing: 22) {
                        statusCard
                        talkCard
                        section("Music & video", CommandSets.music)
                        section("Sound", CommandSets.sound)
                        section("PC", CommandSets.pc)
                        powerSection
                    }
                    .padding(.horizontal)
                    .padding(.bottom, 32)
                }
                .scrollDismissesKeyboard(.interactively)
            }
            .navigationTitle("Jarvis")
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        showSettings = true
                    } label: {
                        Image(systemName: "gearshape.fill")
                    }
                }
            }
            .sheet(isPresented: $showSettings) {
                SettingsView()
                    .environmentObject(model)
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
            .onChange(of: speech.isRecording) { _, recording in
                // kad prestaneš da pričaš -> pošalji Jarvisu
                if !recording {
                    let text = speech.transcript
                    speech.transcript = ""
                    if !text.isEmpty { model.send(text) }
                }
            }
            .onAppear {
                if !model.isConfigured { showSettings = true }
            }
        }
    }

    // MARK: - Status

    private var statusCard: some View {
        HStack(alignment: .top, spacing: 14) {
            Circle()
                .fill(statusColor)
                .frame(width: 12, height: 12)
                .padding(.top, 5)
                .shadow(color: statusColor.opacity(0.8), radius: 6)
            VStack(alignment: .leading, spacing: 6) {
                Text(statusTitle)
                    .font(.headline)
                if let song = model.status?.song {
                    Label(song, systemImage: "music.note")
                        .font(.subheadline)
                        .lineLimit(1)
                }
                HStack(spacing: 14) {
                    if let volume = model.status?.volume {
                        Label("\(volume)%", systemImage: model.status?.muted == true ? "speaker.slash.fill" : "speaker.wave.2.fill")
                    }
                    if let output = model.status?.output {
                        Label(output.capitalized, systemImage: output == "headphones" ? "headphones" : "hifispeaker.fill")
                    }
                    if let temp = model.status?.cpuTemp {
                        Label("\(Int(temp))°C", systemImage: "thermometer.medium")
                    }
                }
                .font(.caption)
                .foregroundStyle(.secondary)
            }
            Spacer(minLength: 0)
        }
        .padding()
        .frame(maxWidth: .infinity, alignment: .leading)
        .jarvisGlass()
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
        if model.waking { return "Waking up the PC…" }
        switch model.online {
        case true?: return "PC is online"
        case false?: return "PC is offline"
        case nil: return model.isConfigured ? "Connecting…" : "Open Settings to connect"
        }
    }

    // MARK: - Govor i kucanje

    private var talkCard: some View {
        VStack(spacing: 16) {
            Button {
                if speech.isRecording {
                    speech.stop()
                } else {
                    Task { await speech.start() }
                }
            } label: {
                Image(systemName: speech.isRecording ? "waveform" : "mic.fill")
                    .font(.system(size: 34, weight: .semibold))
                    .symbolEffect(.variableColor.iterative, isActive: speech.isRecording)
                    .frame(width: 84, height: 84)
            }
            .jarvisButtonStyle(prominent: true)
            .buttonBorderShape(.circle)
            .tint(speech.isRecording ? .red : .blue)

            Text(talkText)
                .font(.callout)
                .multilineTextAlignment(.center)
                .foregroundStyle(.secondary)
                .frame(maxWidth: .infinity)
                .animation(.default, value: model.lastReply)

            HStack(spacing: 10) {
                TextField("Type a command…", text: $input)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .submitLabel(.send)
                    .focused($inputFocused)
                    .onSubmit(sendInput)
                    .padding(.horizontal, 16)
                    .padding(.vertical, 12)
                    .background(Color.white.opacity(0.08), in: Capsule())
                Button(action: sendInput) {
                    Image(systemName: "paperplane.fill")
                        .frame(width: 26, height: 26)
                }
                .jarvisButtonStyle()
                .buttonBorderShape(.circle)
                .disabled(input.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
        .padding(20)
        .jarvisGlass(cornerRadius: 30)
    }

    private var talkText: String {
        if let error = speech.errorMessage { return error }
        if speech.isRecording { return speech.transcript.isEmpty ? "Listening…" : speech.transcript }
        if model.busy { return "…" }
        return model.lastReply.isEmpty ? "Tap the mic and talk to Jarvis" : model.lastReply
    }

    private func sendInput() {
        let text = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        model.send(text)
        input = ""
        inputFocused = false
    }

    // MARK: - Dugmad

    private func section(_ title: String, _ commands: [JarvisCommand]) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(title)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(.secondary)
                .padding(.leading, 4)
            GlassGroup(spacing: 12) {
                LazyVGrid(columns: columns, spacing: 12) {
                    ForEach(commands) { command in
                        CommandButton(cmd: command) { tap(command) }
                    }
                }
            }
        }
    }

    private var powerSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Power")
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(.secondary)
                .padding(.leading, 4)
            GlassGroup(spacing: 12) {
                VStack(spacing: 12) {
                    Button {
                        Task { await model.wakeAndWait() }
                    } label: {
                        Label(model.waking ? "Starting…" : "Turn on PC", systemImage: "power")
                            .font(.headline)
                            .frame(maxWidth: .infinity, minHeight: 50)
                    }
                    .jarvisButtonStyle(prominent: true)
                    .tint(.green)
                    .buttonBorderShape(.roundedRectangle(radius: 22))
                    .disabled(model.waking || model.online == true)

                    LazyVGrid(columns: columns, spacing: 12) {
                        ForEach(CommandSets.power) { command in
                            CommandButton(cmd: command) { tap(command) }
                        }
                    }
                }
            }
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
