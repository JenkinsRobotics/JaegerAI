import Foundation

/// Breakpoint classes from the locked design spec (§B). The shell only *reports*
/// the class to the WebUI; `frontend/nexus` owns every layout decision via
/// container queries. Classes are measured on the container (the scene), not the device.
public enum LayoutClass: String, Sendable, CaseIterable {
    case compact, medium, regular, expanded, wide

    public static func classify(width: Double) -> LayoutClass {
        switch width {
        case ..<600: return .compact
        case ..<840: return .medium
        case ..<1200: return .regular
        case ..<1600: return .expanded
        default: return .wide
        }
    }
}

/// Coarse description of the current scene, used for diagnostics and the bridge.
public enum ScenePosture: String, Sendable {
    case phonePortrait
    case phoneLandscape
    case foldCover
    case foldInner
    case tablet
    case tabletSplitOrSlideOver
}

public struct SceneGeometry: Equatable, Sendable {
    public var width: Double
    public var height: Double
    public var layoutClass: LayoutClass
    /// Spec §B height modifier: height < 500 px (phone landscape, cover landscape).
    public var isShort: Bool

    public init(width: Double, height: Double) {
        self.width = width
        self.height = height
        self.layoutClass = LayoutClass.classify(width: width)
        self.isShort = height < 500
    }
}

public struct EdgeInsetsValue: Equatable, Sendable {
    public var top: Double
    public var left: Double
    public var bottom: Double
    public var right: Double

    public init(top: Double, left: Double, bottom: Double, right: Double) {
        self.top = top
        self.left = left
        self.bottom = bottom
        self.right = right
    }

    public static let zero = EdgeInsetsValue(top: 0, left: 0, bottom: 0, right: 0)
}
