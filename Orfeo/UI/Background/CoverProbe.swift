import SwiftUI
import UIKit

/// Tells whether a sheet or full-screen cover is presented over this view. SwiftUI keeps the views underneath
/// "appeared", so they have to be asked through UIKit.
struct CoverProbe: UIViewRepresentable {
    @Binding var isCovered: Bool

    func makeUIView(context: Context) -> ProbeView {
        let view = ProbeView()
        view.isUserInteractionEnabled = false
        view.onChange = { isCovered = $0 }
        return view
    }

    func updateUIView(_ view: ProbeView, context: Context) {
        view.onChange = { isCovered = $0 }
    }

    static func dismantleUIView(_ view: ProbeView, coordinator: ()) {
        view.stop()
    }

    final class ProbeView: UIView {
        var onChange: ((Bool) -> Void)?
        private var loop: Task<Void, Never>?
        private var covered = false

        override func didMoveToWindow() {
            super.didMoveToWindow()
            stop()
            guard window != nil else { return }
            // Presentations post no notification; twice a second is cheap and soon enough.
            loop = Task { @MainActor [weak self] in
                while !Task.isCancelled {
                    self?.check()
                    do { try await Task.sleep(for: .milliseconds(500)) } catch { return }
                }
            }
        }

        func stop() {
            loop?.cancel()
            loop = nil
        }

        private func check() {
            guard var top = window?.rootViewController else { return }
            while let presented = top.presentedViewController, !presented.isBeingDismissed { top = presented }
            let now = !isDescendant(of: top.view)
            guard now != covered else { return }
            covered = now
            onChange?(now)
        }
    }
}
