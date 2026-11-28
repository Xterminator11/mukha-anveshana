import SwiftUI

@MainActor
final class AppModel: ObservableObject {
    let db: Database
    @Published var named: [Person] = []
    @Published var unnamed: [Person] = []
    @Published var query = ""
    @Published var selection: Person?

    init() {
        let path = ProcessInfo.processInfo.environment["MUKHA_DB"]
            ?? (NSHomeDirectory() + "/Library/Application Support/Mukha/mukha.db")
        try? FileManager.default.createDirectory(atPath: (path as NSString).deletingLastPathComponent, withIntermediateDirectories: true)
        do { db = try Database(path: path) } catch { fatalError("Cannot open database at \(path): \(error)") }
        print("Mukha: using database \(path)")
        reload()
    }
    func reload() { named = db.namedPeople(); unnamed = db.unnamedClusters() }

    var filtered: [Person] {
        query.isEmpty ? named : named.filter { $0.name?.localizedCaseInsensitiveContains(query) == true }
    }
    var suggestions: [Person] { Array(filtered.prefix(6)) }

    func name(_ p: Person, as name: String) {
        guard case .cluster(let id) = p.kind, !name.trimmingCharacters(in: .whitespaces).isEmpty else { return }
        db.nameCluster(id, as: name.trimmingCharacters(in: .whitespaces))
        reload()
    }
}
