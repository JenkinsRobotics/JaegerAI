import Foundation

/// Unions UIKit `safeAreaInsets` with the scene status-bar frame.
///
/// Duo external / cover displays draw the clock, focus, cellular and battery as a
/// vertical island on the trailing edge. That frame often never lands in
/// `safeAreaInsets` (the web view is full-bleed and `env(safe-area-inset-*)` stays
/// 0), so the page paints under it. A short trailing island is reported separately
/// as `statusTrailing` / `statusIslandBottom` and is NOT folded into `insets.right`:
/// a full-height right inset would shift the composer and bottom bar for a cluster
/// that only covers the top band. A conventional top, left, or full-side bar still
/// grows the matching edge inset.
public enum SafeAreaResolver {
    public struct Result: Equatable, Sendable {
        public var insets: EdgeInsetsValue
        public var statusTrailing: Double
        public var statusIslandBottom: Double

        public init(insets: EdgeInsetsValue, statusTrailing: Double, statusIslandBottom: Double) {
            self.insets = insets
            self.statusTrailing = statusTrailing
            self.statusIslandBottom = statusIslandBottom
        }
    }

    public static func resolve(
        viewWidth: Double,
        viewHeight: Double,
        safeArea: EdgeInsetsValue,
        statusBarHidden: Bool,
        statusBarX: Double,
        statusBarY: Double,
        statusBarWidth: Double,
        statusBarHeight: Double
    ) -> Result {
        let untouched = Result(insets: safeArea, statusTrailing: 0, statusIslandBottom: 0)
        guard !statusBarHidden, viewWidth > 1, viewHeight > 1,
              statusBarWidth > 1, statusBarHeight > 1 else { return untouched }

        let x1 = max(0, statusBarX)
        let y1 = max(0, statusBarY)
        let x2 = min(viewWidth, statusBarX + statusBarWidth)
        let y2 = min(viewHeight, statusBarY + statusBarHeight)
        let width = x2 - x1
        let height = y2 - y1
        guard width > 1, height > 1 else { return untouched }

        let onTrailing = x2 >= viewWidth - 1 && x1 > viewWidth * 0.45
        // Top-band only. A full-height trailing bar is a real right inset.
        if onTrailing && height > width && height < viewHeight * 0.45 {
            return Result(insets: safeArea, statusTrailing: viewWidth - x1, statusIslandBottom: y2)
        }

        var insets = safeArea
        if y1 <= 1, height < viewHeight * 0.5 {
            insets.top = max(insets.top, y2)
        } else if x1 <= 1, width < viewWidth * 0.45 {
            insets.left = max(insets.left, x2)
        } else if onTrailing, width < viewWidth * 0.45 {
            insets.right = max(insets.right, viewWidth - x1)
        }
        return Result(insets: insets, statusTrailing: 0, statusIslandBottom: 0)
    }
}
