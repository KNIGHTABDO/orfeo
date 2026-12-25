import SwiftUI
import UIKit

/// Fine film grain over the living background: one small noise tile made once and tiled, hiding gradient banding.
/// Light and dark specks with their own alpha, composited normally: a blend mode would need an extra full-screen
/// pass for every frame of the field underneath.
struct GrainOverlay: View {
    var opacity: Double

    var body: some View {
        Image(uiImage: Self.tile)
            .resizable(resizingMode: .tile)
            .opacity(opacity)
            .ignoresSafeArea()
            .allowsHitTesting(false)
            .accessibilityHidden(true)
    }

    private static let tile: UIImage = {
        let side = 128
        var gen = SplitMix(seed: 0x0F2E0)
        var bytes = [UInt8](repeating: 0, count: side * side * 4)
        for pixel in 0..<(side * side) {
            let offset = Int(gen.next() >> 56) - 128
            let alpha = UInt8(min(255, abs(offset) * 2))
            let value: UInt8 = offset > 0 ? alpha : 0     // premultiplied white or black
            bytes.replaceSubrange(pixel * 4 ..< pixel * 4 + 4, with: [value, value, value, alpha])
        }
        let provider = CGDataProvider(data: Data(bytes) as CFData)
        guard let provider,
              let cg = CGImage(width: side, height: side, bitsPerComponent: 8, bitsPerPixel: 32, bytesPerRow: side * 4,
                               space: CGColorSpaceCreateDeviceRGB(),
                               bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.premultipliedLast.rawValue),
                               provider: provider, decode: nil, shouldInterpolate: false, intent: .defaultIntent)
        else { return UIImage() }
        return UIImage(cgImage: cg, scale: 2, orientation: .up)
    }()
}

/// Tiny deterministic PRNG so the grain looks the same every launch (and in CI screenshots).
private struct SplitMix {
    var state: UInt64
    init(seed: UInt64) { state = seed }
    mutating func next() -> UInt64 {
        state &+= 0x9E37_79B9_7F4A_7C15
        var z = state
        z = (z ^ (z >> 30)) &* 0xBF58_476D_1CE4_E5B9
        z = (z ^ (z >> 27)) &* 0x94D0_49BB_1331_11EB
        return z ^ (z >> 31)
    }
}
