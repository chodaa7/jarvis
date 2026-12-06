//  Glass.swift  (Shared: iPhone + Apple Watch)
//  Liquid Glass izgled na iOS 26 / watchOS 26, a na starijim sistemima "frosted" materijal.

import SwiftUI

extension View {
    /// Stakleni panel (kartica).
    @ViewBuilder
    func jarvisGlass(cornerRadius: CGFloat = 24) -> some View {
        if #available(iOS 26.0, watchOS 26.0, *) {
            self.glassEffect(.regular, in: RoundedRectangle(cornerRadius: cornerRadius, style: .continuous))
        } else {
            self.background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: cornerRadius, style: .continuous))
        }
    }

    /// Stakleno dugme. prominent = jače obojeno (glavna akcija).
    @ViewBuilder
    func jarvisButtonStyle(prominent: Bool = false) -> some View {
        if #available(iOS 26.0, watchOS 26.0, *) {
            if prominent {
                self.buttonStyle(.glassProminent)
            } else {
                self.buttonStyle(.glass)
            }
        } else {
            if prominent {
                self.buttonStyle(.borderedProminent)
            } else {
                self.buttonStyle(.bordered)
            }
        }
    }
}

/// Grupiše više staklenih dugmića da se lepo "stapaju" (iOS 26+).
struct GlassGroup<Content: View>: View {
    private let spacing: CGFloat
    private let content: () -> Content

    init(spacing: CGFloat = 12, @ViewBuilder content: @escaping () -> Content) {
        self.spacing = spacing
        self.content = content
    }

    var body: some View {
        if #available(iOS 26.0, watchOS 26.0, *) {
            GlassEffectContainer(spacing: spacing) {
                content()
            }
        } else {
            content()
        }
    }
}

/// Jedno dugme sa ikonicom i nazivom.
struct CommandButton: View {
    let cmd: JarvisCommand
    let compact: Bool
    let action: () -> Void

    init(cmd: JarvisCommand, compact: Bool = false, action: @escaping () -> Void) {
        self.cmd = cmd
        self.compact = compact
        self.action = action
    }

    var body: some View {
        Button(action: action) {
            VStack(spacing: compact ? 3 : 6) {
                Image(systemName: cmd.icon)
                    .font(compact ? .body : .title3)
                    .symbolRenderingMode(.hierarchical)
                Text(cmd.title)
                    .font(compact ? .caption2 : .caption)
                    .fontWeight(.medium)
                    .lineLimit(1)
                    .minimumScaleFactor(0.7)
            }
            .frame(maxWidth: .infinity, minHeight: compact ? 40 : 62)
        }
        .jarvisButtonStyle(prominent: cmd.destructive)
        .tint(cmd.destructive ? Color.red : nil)
        .buttonBorderShape(.roundedRectangle(radius: compact ? 14 : 20))
    }
}

/// Tamna pozadina sa obojenim mrljama, da staklo ima šta da "prelama".
struct JarvisBackground: View {
    var body: some View {
        ZStack {
            LinearGradient(colors: [Color(red: 0.03, green: 0.04, blue: 0.10),
                                    Color(red: 0.07, green: 0.03, blue: 0.15)],
                           startPoint: .top, endPoint: .bottom)
            Circle()
                .fill(Color.blue.opacity(0.55))
                .frame(width: 320, height: 320)
                .blur(radius: 90)
                .offset(x: -120, y: -260)
            Circle()
                .fill(Color.purple.opacity(0.5))
                .frame(width: 300, height: 300)
                .blur(radius: 100)
                .offset(x: 140, y: 60)
            Circle()
                .fill(Color.cyan.opacity(0.35))
                .frame(width: 260, height: 260)
                .blur(radius: 90)
                .offset(x: -80, y: 380)
        }
        .ignoresSafeArea()
    }
}
