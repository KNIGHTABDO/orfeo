import SwiftUI
import UIKit

/// Hosts toasts in their own window above everything (sheets, the full player, Streamora's window), so a message
/// is never hidden by a presentation layer. Touches outside the capsule fall through.
@MainActor
final class ToastWindow {
    static let shared = ToastWindow()

    /// One toast window per app window (iPad can show several), found by that window's UIState.
    private struct Host {
        let window: PassthroughWindow
        let ui: UIState
    }
    private var hosts: [ObjectIdentifier: Host] = [:]
    private var hideTasks: [ObjectIdentifier: Task<Void, Never>] = [:]
    /// The most recently shown app window's state.
    private(set) var ui: UIState?

    func statusBarAppearanceChanged() {
        for host in hosts.values {
            host.window.overrideUserInterfaceStyle = interfaceStyle
            host.window.rootViewController?.setNeedsStatusBarAppearanceUpdate()
        }
    }

    /// Streamora and the full player are always dark; otherwise Orfeo's chosen appearance.
    private var interfaceStyle: UIUserInterfaceStyle {
        if DuetCoordinator.shared.world == .movies || ui?.isPlayerPresented == true { return .dark }
        switch LookStore.shared.current.appearance {
        case .dark: return .dark
        case .light: return .light
        case .system: return .unspecified
        }
    }

    /// What the side underneath shows, for the overlay windows that own the status bar while visible.
    var statusBarStyle: UIStatusBarStyle {
        switch interfaceStyle {
        case .light: return .darkContent
        case .dark: return .lightContent
        default:
            // The HUD window is forced dark, so `.default` would resolve to light content; use the system style.
            return systemInterfaceStyle == .light ? .darkContent : .lightContent
        }
    }

    /// The scene's own style; window overrides don't change it.
    private var systemInterfaceStyle: UIUserInterfaceStyle {
        let scene = ui.flatMap { hosts[ObjectIdentifier($0)]?.window.windowScene }
            ?? UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        return scene?.traitCollection.userInterfaceStyle ?? .dark
    }

    /// Visible only while a toast is up, so an idle topmost window never owns the status bar.
    func setHasToast(_ hasToast: Bool, for ui: UIState) {
        let key = ObjectIdentifier(ui)
        hideTasks[key]?.cancel()
        if hasToast {
            statusBarAppearanceChanged()
            hosts[key]?.window.isHidden = false
            return
        }
        hideTasks[key] = Task { @MainActor [weak self] in
            do { try await Task.sleep(for: .milliseconds(600)) } catch { return } // let the exit transition finish
            guard let self, let host = self.hosts[key], host.ui.toast == nil else { return }
            host.window.isHidden = true
        }
    }

    func install(ui: UIState, in scene: UIWindowScene) {
        self.ui = ui
        hosts = hosts.filter { $0.value.window.windowScene != nil }
        let key = ObjectIdentifier(ui)
        guard hosts[key]?.window.windowScene !== scene else { return }
        let window = PassthroughWindow(windowScene: scene)
        window.windowLevel = .normal + 3
        window.backgroundColor = .clear
        window.overrideUserInterfaceStyle = interfaceStyle
        let host = ToastHostingController(rootView: ToastHostView(ui: ui) { [weak window] in window?.capsuleFrame = $0 })
        host.view.backgroundColor = .clear
        window.rootViewController = host
        window.isHidden = ui.toast == nil
        hosts[key] = Host(window: window, ui: ui)
    }
}

/// Reports the window scene a view ends up in.
struct WindowSceneReader: UIViewRepresentable {
    let onScene: @MainActor (UIWindowScene) -> Void

    func makeUIView(context: Context) -> ReaderView {
        let view = ReaderView()
        view.isUserInteractionEnabled = false
        view.onScene = onScene
        return view
    }

    func updateUIView(_ view: ReaderView, context: Context) {}

    final class ReaderView: UIView {
        var onScene: (@MainActor (UIWindowScene) -> Void)?

        override func didMoveToWindow() {
            super.didMoveToWindow()
            guard let scene = window?.windowScene, let onScene else { return }
            // Not during the view update that moved us: a new window is made from here.
            Task { @MainActor in onScene(scene) }
        }
    }
}

private final class PassthroughWindow: UIWindow {
    var capsuleFrame: CGRect = .zero

    override var canBecomeKey: Bool { false }

    override func hitTest(_ point: CGPoint, with event: UIEvent?) -> UIView? {
        let hit = super.hitTest(point, with: event)
        guard hit === rootViewController?.view || hit === self else { return hit }
        let frame = MainActor.assumeIsolated { capsuleFrame }
        guard frame.insetBy(dx: -6, dy: -6).contains(point) else { return nil }
        return hit
    }
}

/// Topmost window: forward status-bar appearance so Streamora's hidden status bar is not overridden.
private final class ToastHostingController: UIHostingController<ToastHostView> {
    override var prefersStatusBarHidden: Bool { DuetCoordinator.shared.statusBarHidden }
    override var preferredStatusBarStyle: UIStatusBarStyle { ToastWindow.shared.statusBarStyle }
}

private struct ToastHostView: View {
    let ui: UIState
    let onFrame: (CGRect) -> Void
    @Environment(\.horizontalSizeClass) private var sizeClass

    /// iPad: below the top tab bar. iPhone: above the tab bar and mini player, clear of navigation bars;
    /// over the full player (no navigation bar, controls at the bottom) it stays at the top.
    private var docksAtBottom: Bool { sizeClass == .compact && !ui.isPlayerPresented }

    var body: some View {
        VStack(spacing: 0) {
            if docksAtBottom { Spacer(minLength: 0) }
            if let toast = ui.toast {
                ToastCapsule(text: toast, actionTitle: ui.toastActionTitle) {
                    let action = ui.toastAction
                    ui.dismissToast()
                    action?()
                }
                .id(ui.toastID)
                .onGeometryChange(for: CGRect.self) { $0.frame(in: .global) } action: { onFrame($0) }
                .transition(.move(edge: docksAtBottom ? .bottom : .top).combined(with: .opacity))
                .onAppear { AccessibilityNotification.Announcement(toast).post() }
            }
            if !docksAtBottom { Spacer(minLength: 0) }
        }
        .padding(.top, sizeClass == .regular ? 64 : 12)
        .padding(.bottom, docksAtBottom ? 120 : 0)
        .padding(.horizontal, 20)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .animation(.smooth, value: ui.toastID)
        .onChange(of: ui.toast) { _, new in
            if new == nil { onFrame(.zero) }
        }
        .tint(LookStore.shared.accent)
    }
}

struct ToastCapsule: View {
    let text: String
    let actionTitle: String?
    let action: () -> Void

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: "info.circle.fill")
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(Theme.accent)
            Text(text)
                .font(.subheadline.weight(.medium))
                .foregroundStyle(Theme.label)
                .lineLimit(2)
            if let actionTitle {
                Button(actionTitle, action: action)
                    .font(.subheadline.weight(.bold))
                    .tint(Theme.accent)
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
        .glassEffect(.regular, in: .capsule)
    }
}
