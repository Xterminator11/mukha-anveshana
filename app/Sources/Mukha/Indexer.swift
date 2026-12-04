import Foundation

/// What `mukha search` returns.
struct SearchResponse: Decodable {
    struct Photo: Decodable { let id: Int; let path: String; let taken_at: Double? }
    let photos: [Photo]
    let unknown: [String]
    let ambiguous: [String: [String]]
}

/// Result of an edit (`merge`, `split`, `undo`…): the indexer prints one JSON object.
struct EditResult: Decodable {
    let ok: Bool
    let reason: String?
    let label: String?
    let cluster: Int?
}

enum IndexerError: LocalizedError {
    case notFound, failed(String)
    var errorDescription: String? {
        switch self {
        case .notFound: return "The Python indexer was not found. Start the app with ./start.sh so it can find it."
        case .failed(let m): return m
        }
    }
}

/// Runs the Python indexer (`mukha`) for everything that edits the library, so grouping rules, the undo
/// journal and XMP writing live in exactly one place. The app itself only reads the database.
final class Indexer: @unchecked Sendable {
    let dbPath: String
    let executable: URL?
    private var watcher: Process?
    private let lock = NSLock()
    /// Called on the main queue with each line the folder watcher prints ("watch: +3 photos, …").
    var onWatchLine: ((String) -> Void)?

    init(dbPath: String) {
        self.dbPath = dbPath
        // start.sh exports MUKHA_BIN; fall back to the repo's virtualenv next to the app.
        if let p = ProcessInfo.processInfo.environment["MUKHA_BIN"], FileManager.default.isExecutableFile(atPath: p) {
            executable = URL(fileURLWithPath: p)
        } else {
            let guess = URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
                .deletingLastPathComponent().appendingPathComponent("indexer/.venv/bin/mukha")
            executable = FileManager.default.isExecutableFile(atPath: guess.path) ? guess : nil
        }
    }
    var isAvailable: Bool { executable != nil }

    /// Run `mukha --db … <args>` and return what it printed.
    func run(_ args: [String]) async throws -> Data {
        guard let exe = executable else { throw IndexerError.notFound }
        let db = dbPath
        return try await withCheckedThrowingContinuation { cont in
            DispatchQueue.global(qos: .userInitiated).async {
                let p = Process()
                p.executableURL = exe
                p.arguments = ["--db", db] + args
                let out = Pipe()
                p.standardOutput = out
                p.standardError = FileHandle.nullDevice
                do { try p.run() } catch { cont.resume(throwing: error); return }
                let data = out.fileHandleForReading.readDataToEndOfFile()   // read first: results can exceed the pipe buffer
                p.waitUntilExit()
                if p.terminationStatus == 0 { cont.resume(returning: data) }
                else { cont.resume(throwing: IndexerError.failed("The indexer stopped with an error (\(p.terminationStatus)).")) }
            }
        }
    }

    private func edit(_ args: [String]) async throws -> EditResult {
        let data = try await run(args)
        guard let line = data.split(separator: UInt8(ascii: "\n")).last,
              let r = try? JSONDecoder().decode(EditResult.self, from: Data(line)) else { throw IndexerError.failed("Unexpected reply from the indexer.") }
        return r
    }

    // MARK: Edits (all undoable with `undo`)
    func name(cluster: Int, as name: String) async throws -> EditResult { try await edit(["name", String(cluster), name]) }
    func merge(_ src: GroupRef, into dst: GroupRef) async throws -> EditResult { try await edit(["merge", src.token, dst.token]) }
    func split(_ group: GroupRef, photos: [Int]) async throws -> EditResult {
        try await edit(["split", group.token, "--photos"] + photos.map(String.init))
    }
    func removeName(person: Int) async throws -> EditResult { try await edit(["unname", String(person)]) }
    func rename(person: Int, to name: String) async throws -> EditResult { try await edit(["rename", String(person), name]) }
    func undo() async throws -> EditResult { try await edit(["undo"]) }

    func search(_ query: String) async throws -> SearchResponse {
        try JSONDecoder().decode(SearchResponse.self, from: try await run(["search", query]))
    }
    /// Write names into XMP now (sidecars for RAW; JPEGs too when the "write into JPEG files" setting is on).
    func writeMetadata() async throws { _ = try await run(["xmp"]) }

    // MARK: Folder watcher (a long-running child process)
    var isWatching: Bool { lock.lock(); defer { lock.unlock() }; return watcher?.isRunning == true }

    func startWatching() throws {
        guard let exe = executable else { throw IndexerError.notFound }
        lock.lock(); defer { lock.unlock() }
        if watcher?.isRunning == true { return }
        let p = Process()
        p.executableURL = exe
        p.arguments = ["--db", dbPath, "watch"]
        p.environment = ProcessInfo.processInfo.environment.merging(["PYTHONUNBUFFERED": "1"]) { _, new in new }   // lines arrive as they happen
        let out = Pipe()
        p.standardOutput = out
        p.standardError = FileHandle.nullDevice
        let handler = onWatchLine
        out.fileHandleForReading.readabilityHandler = { h in
            let d = h.availableData
            if d.isEmpty { h.readabilityHandler = nil; return }
            for line in String(decoding: d, as: UTF8.self).split(whereSeparator: \.isNewline) {
                DispatchQueue.main.async { handler?(String(line)) }
            }
        }
        try p.run()
        watcher = p
    }

    func stopWatching() {
        lock.lock(); defer { lock.unlock() }
        watcher?.terminate()
        watcher = nil
    }
}
