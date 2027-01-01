import UIKit
import WebKit
import CoreLocation
import EventKitUI
import VisionKit
import Vision
import JaegerIOSShellCore

/// Native confirmation is mandatory even if web content calls the bridge directly.
/// A reply belongs to the requesting document and never submits a message.
@MainActor final class DeviceActions: NSObject, WKScriptMessageHandlerWithReply, @preconcurrency CLLocationManagerDelegate,
    @preconcurrency VNDocumentCameraViewControllerDelegate, @preconcurrency EKEventEditViewDelegate {
    weak var host: JaegerWebViewController?
    private var completion: ((Any?, String?) -> Void)?
    private var location: CLLocationManager?
    private var timeout: Task<Void, Never>?

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage,
                               replyHandler: @escaping (Any?, String?) -> Void) {
        guard completion == nil, let host, host.presentedViewController == nil,
              message.frameInfo.isMainFrame, let url = message.frameInfo.request.url,
              GatewayURL.isSameOrigin(url, as: host.gateway), let draft = message.body as? String,
              draft.utf8.count <= 65536 else { replyHandler(nil, "Cannot open device actions."); return }
        completion = replyHandler
        let menu = UIAlertController(title: "Device actions", message: "Scans and location go into your draft for review.",
                                     preferredStyle: .actionSheet)
        func option(_ name: String, _ run: @escaping () -> Void) {
            menu.addAction(UIAlertAction(title: name, style: .default) { _ in run() })
        }
        if VNDocumentCameraViewController.isSupported {
            option("Scan document text") { [weak self] in self?.scan() }
        }
        option("Add approximate location once") { [weak self] in self?.locate() }
        option("Create calendar event") { [weak self] in self?.calendar(draft) }
        if !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            option("Share draft to Reminders or another app") { [weak self] in self?.share(draft) }
        }
        option("Gateway and app lock") { [weak self] in
            self?.finish()
            self?.host?.presentGatewaySwitcher()
        }
        menu.addAction(UIAlertAction(title: "Cancel", style: .cancel) { [weak self] _ in self?.finish() })
        present(menu)
    }

    func finish(text: String = "", error: String? = nil) {
        timeout?.cancel()
        timeout = nil
        location?.delegate = nil
        location = nil
        let reply = completion
        completion = nil
        reply?(error == nil ? text : nil, error)
    }

    private func present(_ controller: UIViewController) {
        guard let host else { finish(); return }
        if let pop = controller.popoverPresentationController {
            pop.sourceView = host.view
            pop.sourceRect = CGRect(x: host.view.bounds.midX, y: host.view.bounds.midY, width: 1, height: 1)
            pop.permittedArrowDirections = []
        }
        host.present(controller, animated: true)
    }

    private func share(_ draft: String) {
        let sheet = UIActivityViewController(activityItems: [draft], applicationActivities: nil)
        sheet.completionWithItemsHandler = { [weak self] _, _, _, _ in self?.finish() }
        present(sheet)
    }

    private func calendar(_ draft: String) {
        let store = EKEventStore()
        let event = EKEvent(eventStore: store)
        event.title = String(draft.prefix(100))
        event.startDate = Date().addingTimeInterval(3600)
        event.endDate = event.startDate.addingTimeInterval(3600)
        let editor = EKEventEditViewController()
        editor.eventStore = store
        editor.event = event
        editor.editViewDelegate = self
        editor.isModalInPresentation = true
        present(editor)
    }

    func eventEditViewController(_ controller: EKEventEditViewController, didCompleteWith action: EKEventEditViewAction) {
        controller.dismiss(animated: true)
        finish()
    }

    private func locate() {
        let manager = CLLocationManager()
        location = manager
        manager.desiredAccuracy = kCLLocationAccuracyKilometer
        manager.delegate = self
        timeout = Task { [weak self] in
            try? await Task.sleep(for: .seconds(25))
            if !Task.isCancelled { self?.finish(error: "Location timed out. Try again.") }
        }
        if manager.authorizationStatus == .notDetermined { manager.requestWhenInUseAuthorization() }
        else { locationManagerDidChangeAuthorization(manager) }
    }

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        guard manager === location else { return }
        switch manager.authorizationStatus {
        case .authorizedAlways, .authorizedWhenInUse: manager.requestLocation()
        case .notDetermined: break
        default: finish(error: "Location is unavailable. Check Jaeger in Settings.")
        }
    }

    func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        guard manager === location else { return }
        guard let fix = locations.last, fix.horizontalAccuracy >= 0, abs(fix.timestamp.timeIntervalSinceNow) < 120 else {
            finish(error: "No recent location available.")
            return
        }
        let point = fix.coordinate
        finish(text: String(format: "Approximate location %.2f, %.2f", locale: Locale(identifier: "en_US_POSIX"),
                            point.latitude, point.longitude))
    }

    func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {
        if manager === location { finish(error: "Could not get a location fix.") }
    }

    private func scan() {
        let scanner = VNDocumentCameraViewController()
        scanner.delegate = self
        scanner.isModalInPresentation = true
        present(scanner)
    }

    func documentCameraViewControllerDidCancel(_ controller: VNDocumentCameraViewController) {
        controller.dismiss(animated: true)
        finish()
    }

    func documentCameraViewController(_ controller: VNDocumentCameraViewController, didFailWithError error: Error) {
        controller.dismiss(animated: true)
        finish(error: "Scan failed. Check camera access.")
    }

    func documentCameraViewController(_ controller: VNDocumentCameraViewController, didFinishWith scan: VNDocumentCameraScan) {
        controller.dismiss(animated: true)
        guard scan.pageCount <= 10 else { finish(error: "Scan up to 10 pages at a time."); return }
        Task {
            let text = await Task.detached(priority: .userInitiated) {
                var pages = [String]()
                for index in 0..<scan.pageCount {
                    let text: String? = autoreleasepool {
                        guard let image = scan.imageOfPage(at: index).cgImage else { return nil }
                        let request = VNRecognizeTextRequest()
                        do { try VNImageRequestHandler(cgImage: image).perform([request]) }
                        catch { return nil }
                        return request.results?.compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n")
                    }
                    guard let text, !text.isEmpty else { return "" }
                    pages.append(text)
                }
                return pages.joined(separator: "\n\n")
            }.value
            if text.isEmpty || text.utf8.count > 65536 { finish(error: "Could not read every page. Try a shorter scan.") }
            else { finish(text: text) }
        }
    }
}
