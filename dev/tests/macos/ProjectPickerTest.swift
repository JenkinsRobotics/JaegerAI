import Foundation

@main @MainActor
struct ProjectPickerTest {
    static func main() throws {
        let files = FileManager.default
        let fixture = files.temporaryDirectory.resolvingSymlinksInPath().appendingPathComponent(UUID().uuidString)
        let root = fixture.appendingPathComponent("Project")
        let selected = root.appendingPathComponent("Space ü 一")
        let outside = fixture.appendingPathComponent("Project-other")
        let link = root.appendingPathComponent("linked")
        try files.createDirectory(at: selected, withIntermediateDirectories: true)
        defer { try? files.removeItem(at: fixture) }
        try files.createDirectory(at: outside, withIntermediateDirectories: true)
        try files.createSymbolicLink(at: link, withDestinationURL: outside)
        precondition(ProjectPicker.accepts(selected, root: root))
        precondition(ProjectPicker.accepts(root, root: root))
        // Workspace switching allows another project, but not the filesystem root.
        precondition(ProjectPicker.accepts(outside, root: root))
        precondition(!ProjectPicker.accepts(URL(fileURLWithPath: "/"), root: root))
        precondition(!ProjectPicker.accepts(link, root: root))
        precondition(!ProjectPicker.accepts(root.appendingPathComponent("gone"), root: root))
        print("Mac project scope and Unicode folder checks passed.")
    }
}
