//  JarvisWatchApp.swift  (samo Apple Watch)
//  Podešavanja (adresa PC-ja i token) stižu automatski sa iPhone-a.

import SwiftUI

@main
struct JarvisWatchApp: App {
    @StateObject private var model = JarvisModel()

    var body: some Scene {
        WindowGroup {
            WatchContentView()
                .environmentObject(model)
        }
    }
}
