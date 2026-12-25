import SwiftUI

extension View {
    /// A larger touch area around a small control, without moving or resizing what is drawn. Apply it to a
    /// button's label.
    func hitTarget(horizontal: CGFloat = 0, vertical: CGFloat = 0) -> some View {
        padding(.horizontal, horizontal)
            .padding(.vertical, vertical)
            .contentShape(Rectangle())
            .padding(.horizontal, -horizontal)
            .padding(.vertical, -vertical)
    }
}
