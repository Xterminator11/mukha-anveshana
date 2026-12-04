import SwiftUI

struct Toast: Identifiable, Equatable {
    let id = UUID()
    let text: String
    var canUndo = false
}

struct SearchOutcome {
    let query: String
    let photos: [PhotoItem]
    let unknown: [String]
    let ambiguous: [String: [String]]
}

extension Person {
    var clusterId: Int? { if case .cluster(let i) = kind { return i } else { return nil } }
    var personId: Int? { if case .named(let i) = kind { return i } else { return nil } }
}

@MainActor
final class AppModel: ObservableObject {
    let db: Database
    let indexer: Indexer
    @Published var named: [Person] = []
    @Published var unnamed: [Person] = []
    @Published var suggestions: [Int: Suggestion] = [:]     // by unnamed-group id
    @Published var query = ""
    @Published var results: SearchOutcome?
    @Published var searching = false
    @Published var toast: Toast?
    @Published var undoLabel: String?
    @Published var duplicateCount = 0
    @Published var watching = false
    @Published var watchNote = ""
    /// Bumped on every reload so open photo grids know to refetch.
    @Published var revision = 0
    private var syncTask: Task<Void, Never>?

    init() {
        let path = ProcessInfo.processInfo.environment["MUKHA_DB"]
            ?? (NSHomeDirectory() + "/Library/Application Support/Mukha/mukha.db")
        try? FileManager.default.createDirectory(atPath: (path as NSString).deletingLastPathComponent, withIntermediateDirectories: true)
        do { db = try Database(path: path) } catch { fatalError("Cannot open database at \(path): \(error)") }
        print("Mukha: using database \(path)")
        indexer = Indexer(dbPath: path)
        indexer.onWatchLine = { [weak self] line in
            self?.watchNote = line.replacingOccurrences(of: "watch: ", with: "")
            self?.reload()
        }
        let ix = indexer
        NotificationCenter.default.addObserver(forName: NSApplication.willTerminateNotification, object: nil, queue: .main) { _ in
            ix.stopWatching()
        }
        reload()
        if db.setting("auto_watch", default: 0) == 1 { setWatching(true) }
    }

    func reload() {
        named = db.namedPeople()
        suggestions = db.suggestions()
        // groups with a name suggestion first: confirming is the fastest way to label
        let all = db.unnamedClusters()
        unnamed = all.filter { suggestions[$0.clusterId ?? -1] != nil } + all.filter { suggestions[$0.clusterId ?? -1] == nil }
        undoLabel = db.lastActionLabel()
        duplicateCount = db.duplicateGroupCount()
        revision += 1
    }

    // MARK: Search ("Mom AND Dad", "Anya, Ravi", "Dad or Priya")
    private static let separators = [" and ", " or ", "&", ",", "+", "|"]
    var isMultiTermQuery: Bool {
        Self.separators.contains { query.range(of: $0, options: .caseInsensitive) != nil }
    }
    /// Text before the name being typed, and that name.
    private func splitLastTerm(_ q: String) -> (head: String, term: String) {
        var cut = q.startIndex
        for sep in Self.separators {
            if let r = q.range(of: sep, options: [.backwards, .caseInsensitive]), r.upperBound > cut { cut = r.upperBound }
        }
        return (String(q[..<cut]), String(q[cut...]).trimmingCharacters(in: .whitespaces))
    }
    /// Autocomplete for the search bar: finishes the last name typed in the query.
    struct Completion: Identifiable { let completion: String; let name: String; var id: String { completion } }
    var completions: [Completion] {
        let (head, term) = splitLastTerm(query)
        let hits = term.isEmpty ? named : named.filter { $0.name?.localizedCaseInsensitiveContains(term) == true }
        let glue = (head.isEmpty || head.hasSuffix(" ")) ? "" : " "
        return hits.prefix(6).compactMap { p in p.name.map { Completion(completion: head + glue + $0, name: $0) } }
    }
    /// People grid filter: a plain name narrows the grid; a multi-name query waits for Return.
    var filtered: [Person] {
        query.isEmpty || isMultiTermQuery ? named : named.filter { $0.name?.localizedCaseInsensitiveContains(query) == true }
    }

    func runSearch() {
        let q = query.trimmingCharacters(in: .whitespaces)
        guard !q.isEmpty else { return }
        searching = true
        Task {
            defer { searching = false }
            do {
                let r = try await indexer.search(q)
                results = SearchOutcome(
                    query: q,
                    photos: r.photos.map { PhotoItem(id: $0.id, path: $0.path, takenAt: $0.taken_at) },
                    unknown: r.unknown, ambiguous: r.ambiguous)
            } catch { toast = Toast(text: error.localizedDescription) }
        }
    }

    // MARK: Edits — all go through the indexer, which journals them for undo
    private func edit(_ op: @escaping () async throws -> EditResult) {
        Task {
            do {
                let r = try await op()
                reload()
                if r.ok { toast = Toast(text: undoLabel ?? "Done", canUndo: undoLabel != nil); scheduleMetadataSync() }
                else { toast = Toast(text: r.reason.map { "Nothing changed: \($0)" } ?? "Nothing changed") }
            } catch { toast = Toast(text: error.localizedDescription) }
        }
    }

    func name(_ p: Person, as name: String) {
        guard let c = p.clusterId else { return }
        let n = name.trimmingCharacters(in: .whitespaces)
        guard !n.isEmpty else { return }
        edit { [indexer] in try await indexer.name(cluster: c, as: n) }
    }
    func confirm(_ s: Suggestion) { edit { [indexer] in try await indexer.name(cluster: s.clusterId, as: s.name) } }
    func dismiss(_ s: Suggestion) { db.dismissSuggestion(cluster: s.clusterId); reload() }

    /// Drag & drop: dragged group(s) are merged into `target`.
    func drop(_ tokens: [String], onto target: Person) {
        for t in tokens {
            guard let src = GroupRef(token: t), src != target.ref else { continue }
            edit { [indexer] in try await indexer.merge(src, into: target.ref) }
        }
    }
    func split(_ group: Person, photos: [Int]) {
        guard !photos.isEmpty else { return }
        edit { [indexer] in try await indexer.split(group.ref, photos: photos) }
    }
    func removeName(_ p: Person) { if let i = p.personId { edit { [indexer] in try await indexer.removeName(person: i) } } }
    func rename(_ p: Person, to name: String) {
        if let i = p.personId, !name.trimmingCharacters(in: .whitespaces).isEmpty {
            edit { [indexer] in try await indexer.rename(person: i, to: name) }
        }
    }
    func undo() {
        guard undoLabel != nil else { return }
        toast = nil
        Task {
            do {
                let r = try await indexer.undo()
                reload()
                toast = Toast(text: r.ok ? "Undid: \(r.label ?? "last change")" : "Nothing to undo")
                if r.ok { scheduleMetadataSync() }
            } catch { toast = Toast(text: error.localizedDescription) }
        }
    }

    // MARK: Metadata (XMP): kept in step with the names a few seconds after you stop editing
    func scheduleMetadataSync() {
        guard db.setting("xmp_auto", default: 1) == 1, indexer.isAvailable else { return }
        syncTask?.cancel()
        syncTask = Task { [indexer] in
            try? await Task.sleep(for: .seconds(6))
            guard !Task.isCancelled else { return }
            try? await indexer.writeMetadata()
        }
    }
    func writeMetadataNow() {
        Task {
            do { try await indexer.writeMetadata(); toast = Toast(text: "Names written to photo metadata") }
            catch { toast = Toast(text: error.localizedDescription) }
        }
    }
    /// Contacts photos / metadata face names -> "Is this …?" suggestions. All local.
    func suggestFromContacts() { runIndexer(["contacts"], done: "Compared faces with your Contacts photos", fail: "Couldn't read Contacts photos. Give Terminal Full Disk Access (Privacy & Security), then try again.") }
    func suggestFromMetadata() { runIndexer(["import-hints"], done: "Read names from photo metadata", fail: "Couldn't read photo metadata.") }
    private func runIndexer(_ args: [String], done: String, fail: String) {
        Task {
            do { _ = try await indexer.run(args); reload(); toast = Toast(text: done) }
            catch IndexerError.notFound { toast = Toast(text: IndexerError.notFound.localizedDescription) }
            catch { toast = Toast(text: fail) }
        }
    }
    func refreshDuplicates() {
        Task {
            do { _ = try await indexer.run(["dups"]); reload(); toast = Toast(text: "Duplicates refreshed") }
            catch { toast = Toast(text: error.localizedDescription) }
        }
    }

    // MARK: Folder watching
    func setWatching(_ on: Bool) {
        db.save("auto_watch", on ? 1 : 0)
        if on {
            do { try indexer.startWatching() } catch { toast = Toast(text: error.localizedDescription) }
        } else {
            indexer.stopWatching()
        }
        watching = indexer.isWatching
        watchNote = watching ? "Watching your folders" : ""
    }
}
