//  SpeechRecognizer.swift  (samo iPhone)
//  Pritisneš mikrofon, pričaš, i kad zastaneš ~1.5 s tekst se automatski šalje Jarvisu.

import Foundation
import Speech
import AVFoundation

@MainActor
final class SpeechRecognizer: ObservableObject {
    @Published var transcript = ""
    @Published var isRecording = false
    @Published var errorMessage: String?

    private let recognizer = SFSpeechRecognizer(locale: Locale(identifier: "en-US"))
    private let engine = AVAudioEngine()
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var silenceTimer: Task<Void, Never>?

    func start() async {
        guard !isRecording else { return }
        guard await Self.authorize() else {
            errorMessage = "Allow Microphone and Speech Recognition for Jarvis in Settings."
            return
        }
        guard let recognizer, recognizer.isAvailable else {
            errorMessage = "Speech recognition is not available right now."
            return
        }
        transcript = ""
        errorMessage = nil

        let request = SFSpeechAudioBufferRecognitionRequest()
        request.shouldReportPartialResults = true
        if recognizer.supportsOnDeviceRecognition {
            request.requiresOnDeviceRecognition = true   // radi i bez interneta, brže
        }
        request.contextualStrings = ["Jarvis", "Spotify", "Brave", "Firefox", "Viber", "YouTube", "Ubuntu",
                                     "Maya Berovic", "Jala Brat", "Buba Corelli", "Legalna"]
        do {
            let session = AVAudioSession.sharedInstance()
            try session.setCategory(.playAndRecord, mode: .measurement, options: [.duckOthers, .defaultToSpeaker])
            try session.setActive(true, options: .notifyOthersOnDeactivation)
            let input = engine.inputNode
            input.removeTap(onBus: 0)
            input.installTap(onBus: 0, bufferSize: 1024, format: input.outputFormat(forBus: 0),
                             block: Self.tapBlock(for: request))
            engine.prepare()
            try engine.start()
        } catch {
            errorMessage = error.localizedDescription
            cleanUp()
            return
        }
        self.request = request
        isRecording = true
        task = recognizer.recognitionTask(with: request, resultHandler: Self.resultHandler(owner: self))
        restartSilenceTimer(after: 6)   // ako ništa ne kažeš 6 s, prestani da slušaš
    }

    func stop() {
        guard isRecording else { return }
        request?.endAudio()
        finish()
    }

    fileprivate func handle(text: String?, isFinal: Bool, failed: Bool) {
        guard isRecording else { return }
        if let text, !text.isEmpty {
            transcript = text
            restartSilenceTimer(after: 1.5)
        }
        if isFinal || failed { finish() }
    }

    private func restartSilenceTimer(after seconds: Double) {
        silenceTimer?.cancel()
        silenceTimer = Task { [weak self] in
            try? await Task.sleep(for: .seconds(seconds))
            guard !Task.isCancelled else { return }
            self?.stop()
        }
    }

    private func finish() {
        cleanUp()
        isRecording = false
    }

    private func cleanUp() {
        silenceTimer?.cancel()
        silenceTimer = nil
        if engine.isRunning { engine.stop() }
        engine.inputNode.removeTap(onBus: 0)
        task?.finish()
        task = nil
        request = nil
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    // Ovi pomoćnici su "nonisolated" jer ih iOS poziva sa audio niti, ne sa glavne.
    nonisolated private static func tapBlock(for request: SFSpeechAudioBufferRecognitionRequest) -> AVAudioNodeTapBlock {
        nonisolated(unsafe) let request = request
        return { buffer, _ in
            request.append(buffer)
        }
    }

    nonisolated private static func resultHandler(owner: SpeechRecognizer)
        -> (SFSpeechRecognitionResult?, Error?) -> Void {
        return { [weak owner] result, error in
            let text = result?.bestTranscription.formattedString
            let isFinal = result?.isFinal ?? false
            let failed = error != nil
            Task { @MainActor [owner] in
                owner?.handle(text: text, isFinal: isFinal, failed: failed)
            }
        }
    }

    nonisolated private static func authorize() async -> Bool {
        let speechOK = await withCheckedContinuation { (continuation: CheckedContinuation<Bool, Never>) in
            SFSpeechRecognizer.requestAuthorization { status in
                continuation.resume(returning: status == .authorized)
            }
        }
        guard speechOK else { return false }
        return await AVAudioApplication.requestRecordPermission()
    }
}
