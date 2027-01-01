import Foundation

public enum KeyboardBounds {
    /// Reserve a bottom inset only for a docked keyboard on this scene.
    public static func overlap(_ bounds: CGRect, _ keyboard: CGRect) -> CGFloat {
        let bottom = bounds.origin.y + bounds.size.height
        let right = min(bounds.origin.x + bounds.size.width, keyboard.origin.x + keyboard.size.width)
        let width = right - max(bounds.origin.x, keyboard.origin.x)
        let height = bottom - max(bounds.origin.y, keyboard.origin.y)
        guard width >= bounds.size.width * 0.9, keyboard.origin.y + keyboard.size.height >= bottom - 1,
              height > 44 else { return 0 }
        return height
    }
}
