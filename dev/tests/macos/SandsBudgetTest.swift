import AppKit

// Exercise the actual renderer into Retina-sized bitmaps without putting a
// window or icon on the desktop. Energy and CPU cover this process, excluding
// WindowServer and any display hardware. No settings or live Gateway required.
@main
@MainActor
struct SandsBudgetTest {
    struct Sample {
        let wall = ProcessInfo.processInfo.systemUptime
        let cpu = clock_gettime_nsec_np(CLOCK_PROCESS_CPUTIME_ID)
        let info: rusage_info_v6?

        init() {
            var usage = rusage_info_v6()
            let rc = withUnsafeMutablePointer(to: &usage) { pointer in
                pointer.withMemoryRebound(to: rusage_info_t?.self, capacity: 1) {
                    proc_pid_rusage(getpid(), RUSAGE_INFO_V6, $0)
                }
            }
            info = rc == 0 ? usage : nil
        }
    }

    static func surface(width: Int) -> (SandsView, NSGraphicsContext) {
        let height = width * 2 / 3
        let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 2 * width, pixelsHigh: 2 * height,
                                      bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                      colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
        let context = NSGraphicsContext(bitmapImageRep: bitmap)!
        context.cgContext.scaleBy(x: 2, y: 2)
        return (SandsView(frame: NSRect(x: 0, y: 0, width: width, height: height)), context)
    }

    static func main() {
        NSApplication.shared.setActivationPolicy(.prohibited)
        let idle = SceneInput(lifetime: 3600, busy: false, motion: true)
        let busy = SceneInput(lifetime: 3600, busy: true, motion: true)
        let low = SceneInput(lifetime: 3600, busy: true, motion: true, lowPower: true)
        let still = SceneInput(lifetime: 3600, busy: false, motion: false)
        precondition(![idle, busy, low, still].contains {
            $0.framesPerSecond(visible: false, reduceMotion: false, systemLowPower: false) != 0
        })
        precondition(idle.framesPerSecond(visible: true, reduceMotion: true, systemLowPower: false) == 0)
        precondition(still.framesPerSecond(visible: true, reduceMotion: false, systemLowPower: false) == 0)
        precondition(busy.framesPerSecond(visible: true, reduceMotion: false, systemLowPower: true) == 4)
        let menu = surface(width: 240)
        let desktop = surface(width: 210)
        let modes = [
            ("off", [], idle, 0), ("menu", [menu], idle, 8), ("desktop", [desktop], idle, 8),
            ("both", [menu, desktop], busy, 15), ("low-power", [menu, desktop], low, 4),
            ("static", [menu, desktop], still, 0)
        ]
        for (mode, surfaces, input, expected) in modes {
            let rate = input.framesPerSecond(visible: !surfaces.isEmpty, reduceMotion: false, systemLowPower: false)
            precondition(rate == expected)
            func paint() {
                autoreleasepool {
                    for (view, context) in surfaces {
                        NSGraphicsContext.saveGraphicsState()
                        NSGraphicsContext.current = context
                        context.cgContext.clear(view.bounds)
                        view.drawScene(input, phase: ProcessInfo.processInfo.systemUptime)
                        context.cgContext.flush()
                        NSGraphicsContext.restoreGraphicsState()
                    }
                }
            }
            paint()
            var count = 0
            let start = Sample()
            let span = 2.0
            while ProcessInfo.processInfo.systemUptime < start.wall + span {
                if rate != 0 {
                    paint()
                    count += 1
                }
                let deadline = start.wall + (rate > 0 ? Double(count) / Double(rate) : span)
                Thread.sleep(forTimeInterval: max(0, deadline - ProcessInfo.processInfo.systemUptime))
            }
            let end = Sample()
            let elapsed = end.wall - start.wall
            let cpu = Double(end.cpu - start.cpu) / 1e7 / elapsed
            let energy = start.info.flatMap { a in end.info.flatMap { b in
                b.ri_energy_nj > a.ri_energy_nj ? Double(b.ri_energy_nj - a.ri_energy_nj) / 1e6 : nil
            }}
            let footprint = Double(end.info?.ri_phys_footprint ?? 0) / 1_048_576
            let millijoules = energy.map { String(format: "%.2f", $0) } ?? "unavailable"
            print(String(format: "%@ · frames per surface %d · CPU %.2f%% · %.2f MiB · %@ mJ",
                         mode, count, cpu, footprint, millijoules))
            precondition((rate > 0) == (count > 0) && count <= Int(ceil(elapsed * Double(rate))))
        }
    }
}
