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
        Settings { AdminView().environmentObject(model) }   // ⌘, opens the admin panel
    }
}
