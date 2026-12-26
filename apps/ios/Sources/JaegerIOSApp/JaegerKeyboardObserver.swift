import UIKit

/// Observes native iOS/iPadOS keyboard frame transitions and reports the exact
/// overlapping height in the host view's coordinate space.
final class JaegerKeyboardObserver {
    private weak var hostView: UIView?
    private let onChange: (Double, Bool) -> Void
    private var tokens: [NSObjectProtocol] = []

    init(hostView: UIView, onChange: @escaping (Double, Bool) -> Void) {
        self.hostView = hostView
        self.onChange = onChange
        let center = NotificationCenter.default
        tokens.append(
            center.addObserver(forName: UIResponder.keyboardWillChangeFrameNotification, object: nil, queue: .main) { [weak self] note in
                self?.handle(note)
            }
        )
        tokens.append(
            center.addObserver(forName: UIResponder.keyboardWillHideNotification, object: nil, queue: .main) { [weak self] _ in
                self?.onChange(0, false)
            }
        )
    }

    deinit {
        let center = NotificationCenter.default
        tokens.forEach(center.removeObserver)
    }

    private func handle(_ note: Notification) {
        guard let view = hostView,
              let endFrame = (note.userInfo?[UIResponder.keyboardFrameEndUserInfoKey] as? NSValue)?.cgRectValue else {
            return
        }
        let converted = view.convert(endFrame, from: nil)
        let overlap = max(0, view.bounds.maxY - converted.minY)
        onChange(Double(overlap), overlap > 44)
    }
}
