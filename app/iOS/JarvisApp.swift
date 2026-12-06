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
        }
    }
}
