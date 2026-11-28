import SwiftUI

@main
struct MukhaApp: App {
    @StateObject private var model = AppModel()
    var body: some Scene {
        WindowGroup { ContentView().environmentObject(model).frame(minWidth: 900, minHeight: 600) }
            .windowToolbarStyle(.unified)
        Settings { AdminView().environmentObject(model) }   // ⌘, opens the admin panel
    }
}
