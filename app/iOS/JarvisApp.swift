//  JarvisApp.swift  (samo iPhone)

import SwiftUI

@main
struct JarvisApp: App {
    @StateObject private var model = JarvisModel()

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environmentObject(model)
                .preferredColorScheme(.dark)
                .onOpenURL { url in
                    model.configure(from: url)   // jarvis://setup?... iz QR koda sa PC-ja
                }
        }
    }
}
