import Foundation

/// Tracks scene geometry across rotation, fold/unfold, Split View and Slide Over.
///
/// Contract (§D.3): the shell keeps ONE `WKWebView` for the lifetime of the scene.
/// A geometry change produces a bridge notification only; it never asks for a
/// reload or a new web view. `webViewGeneration` stays constant unless the shell
/// itself creates a web view (which happens once).
public struct SceneState: Equatable, Sendable {
    public private(set) var geometry: SceneGeometry?
    public private(set) var safeArea: EdgeInsetsValue = .zero
    public private(set) var webViewGeneration = 0
    public private(set) var reloadRequests = 0
    public private(set) var geometryChanges = 0

    public init() {}

    public mutating func webViewCreated() {
        webViewGeneration += 1
    }

    /// Records a size / trait change. Returns true when something the WebUI cares
    /// about changed (so the shell should forward it). Never reloads.
    @discardableResult
    public mutating func update(width: Double, height: Double, safeArea: EdgeInsetsValue) -> Bool {
        let next = SceneGeometry(width: width, height: height)
        let changed = geometry != next || self.safeArea != safeArea
        if geometry != nil && geometry != next { geometryChanges += 1 }
        geometry = next
        self.safeArea = safeArea
        return changed
    }

    /// The shell never reloads on resize, rotation, fold or multitasking changes.
    public var shouldReloadOnGeometryChange: Bool { false }
}
