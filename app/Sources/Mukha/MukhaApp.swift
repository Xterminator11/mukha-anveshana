import SwiftUI

/// A SwiftPM executable launched from Terminal is not an app bundle, so macOS
/// starts it as a background process. Promote it to a regular foreground app.
final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        NSApp.activate(ignoringOtherApps: true)
    }
}

@main
struct MukhaApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @StateObject private var model = AppModel()
    var body: some Scene {
        WindowGroup { ContentView().environmentObject(model).frame(minWidth: 900, minHeight: 600) }
            .windowToolbarStyle(.unified)
            .commands {
                // Edit ▸ Undo is left alone so it keeps working inside text fields.
                CommandGroup(after: .undoRedo) {
                    Button(model.undoLabel.map { "Undo \($0)" } ?? "Undo Last Edit") { model.undo() }
                        .keyboardShortcut("z", modifiers: [.command, .option])
                        .disabled(model.undoLabel == nil)
                }
            }
        Settings { AdminView().environmentObject(model) }   // ⌘, opens the admin panel
    }
}
