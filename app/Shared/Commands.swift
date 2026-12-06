//  Commands.swift  (Shared: iPhone + Apple Watch)
//  Gotova dugmad. "text" je tačno ono što Jarvis dobije, kao da si to izgovorio.
//  Slobodno dodaj svoja dugmad: JarvisCommand("Naziv", "sf.symbol", "komanda za jarvisa").

import Foundation

nonisolated struct JarvisCommand: Identifiable, Hashable, Sendable {
    let title: String
    let icon: String          // SF Symbol
    let text: String          // komanda koja ide Jarvisu
    var confirm: String?      // ako nije nil, aplikacija prvo pita "jesi siguran?"
    var destructive = false

    var id: String { title + "|" + text }

    init(_ title: String, _ icon: String, _ text: String, confirm: String? = nil, destructive: Bool = false) {
        self.title = title
        self.icon = icon
        self.text = text
        self.confirm = confirm
        self.destructive = destructive
    }
}

enum CommandSets {
    static let music: [JarvisCommand] = [
        JarvisCommand("Pause", "pause.fill", "pause playback"),
        JarvisCommand("Play", "play.fill", "resume playback"),
        JarvisCommand("Next", "forward.fill", "next song"),
        JarvisCommand("Previous", "backward.fill", "previous song"),
        JarvisCommand("-30 s", "gobackward.30", "rewind 30 seconds"),
        JarvisCommand("+30 s", "goforward.30", "skip forward 30 seconds"),
        JarvisCommand("Song?", "music.note", "what song is this"),
        JarvisCommand("Next video", "forward.end.fill", "next video"),
        JarvisCommand("Fullscreen", "arrow.up.left.and.arrow.down.right", "fullscreen"),
    ]

    static let sound: [JarvisCommand] = [
        JarvisCommand("Vol -", "speaker.wave.1.fill", "volume down"),
        JarvisCommand("Vol +", "speaker.wave.3.fill", "volume up"),
        JarvisCommand("Mute", "speaker.slash.fill", "toggle mute"),
        JarvisCommand("50%", "speaker.wave.2.fill", "volume 50 percent"),
        JarvisCommand("Speakers", "hifispeaker.fill", "switch to speakers"),
        JarvisCommand("Headphones", "headphones", "switch to headphones"),
    ]

    static let pc: [JarvisCommand] = [
        JarvisCommand("Desktop", "rectangle.on.rectangle", "show desktop"),
        JarvisCommand("Lock", "lock.fill", "lock the screen"),
        JarvisCommand("Unlock", "lock.open.fill", "unlock the screen"),
        JarvisCommand("Status", "gauge.with.dots.needle.33percent", "system status"),
        JarvisCommand("CPU temp", "thermometer.medium", "cpu temperature"),
        JarvisCommand("Clipboard", "doc.on.clipboard", "read clipboard"),
        JarvisCommand("Screenshot", "camera.viewfinder", "take a screenshot"),
        JarvisCommand("YouTube", "play.rectangle.fill", "open youtube"),
        JarvisCommand("Spotify", "music.note.list", "open spotify"),
        JarvisCommand("Dark mode", "moon.stars.fill", "turn on dark mode"),
        JarvisCommand("Light mode", "sun.max.fill", "turn on light mode"),
        JarvisCommand("Weather", "cloud.sun.fill", "what's the weather"),
    ]

    static let power: [JarvisCommand] = [
        JarvisCommand("Sleep", "moon.zzz.fill", "suspend computer", confirm: "Put the PC to sleep?"),
        JarvisCommand("Restart", "arrow.clockwise", "restart the computer", confirm: "Restart the PC?"),
        JarvisCommand("Shut down", "power", "shut down the computer", confirm: "Shut down the PC?", destructive: true),
    ]

    /// Manji izbor za sat.
    static let watch: [JarvisCommand] = [
        JarvisCommand("Pause", "pause.fill", "pause playback"),
        JarvisCommand("Play", "play.fill", "resume playback"),
        JarvisCommand("Next", "forward.fill", "next song"),
        JarvisCommand("Song?", "music.note", "what song is this"),
        JarvisCommand("Vol -", "speaker.wave.1.fill", "volume down"),
        JarvisCommand("Vol +", "speaker.wave.3.fill", "volume up"),
        JarvisCommand("Speakers", "hifispeaker.fill", "switch to speakers"),
        JarvisCommand("Phones", "headphones", "switch to headphones"),
        JarvisCommand("Lock", "lock.fill", "lock the screen"),
        JarvisCommand("Shut down", "power", "shut down the computer", confirm: "Shut down the PC?", destructive: true),
    ]
}
