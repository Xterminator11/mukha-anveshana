import Foundation
import SQLite3

struct Person: Identifiable, Hashable {
    enum Kind: Hashable { case named(Int), cluster(Int) }
    let kind: Kind
    var name: String?
    var photoCount: Int
    var avatarPhotoPath: String
    var avatarRect: CGRect   // normalized x,y,w,h
    var avatarThumb: Data?   // pre-cropped face saved by the indexer
    var id: Kind { kind }
}

struct PhotoItem: Identifiable, Hashable {
    let id: Int
    let path: String
    var takenAt: Double? = nil      // epoch seconds (EXIF capture time, file date as fallback)
    var isBest: Bool = false        // duplicate groups: the copy we would keep

    var date: Date? { takenAt.map { Date(timeIntervalSince1970: $0) } }
}

/// "Is this Ravi?" — a likely name for an unnamed group.
struct Suggestion: Hashable {
    let clusterId: Int
    let name: String
    let source: String              // "named" (already-named face), "xmp" (photo metadata), "contacts"
    let gapYears: Double?           // photos are this many years apart: probably the same person at another age
}

struct DuplicateGroup: Identifiable, Hashable {
    let id: Int
    var photos: [PhotoItem]
}

/// Reference to a group, used for drag & drop: "person:12" or "cluster:5".
enum GroupRef: Hashable {
    case person(Int), cluster(Int)
    var token: String {
        switch self { case .person(let i): return "person:\(i)"; case .cluster(let i): return "cluster:\(i)" }
    }
    init?(token: String) {
        let parts = token.split(separator: ":")
        guard parts.count == 2, let n = Int(parts[1]) else { return nil }
        switch parts[0] { case "person": self = .person(n); case "cluster": self = .cluster(n); default: return nil }
    }
}
extension Person {
    var ref: GroupRef { switch kind { case .named(let i): return .person(i); case .cluster(let i): return .cluster(i) } }
}

/// Read/write access to the indexer's SQLite DB (the Python side owns the schema).
final class Database {
    private var db: OpaquePointer?
    init(path: String) throws {
        guard sqlite3_open(path, &db) == SQLITE_OK else { throw NSError(domain: "db", code: 1) }
        sqlite3_busy_timeout(db, 3000)
        sqlite3_exec(db, "PRAGMA journal_mode=WAL", nil, nil, nil)
    }
    deinit { sqlite3_close(db) }

    private func rows(_ sql: String, _ binds: [Any] = [], _ f: (OpaquePointer) -> Void) {
        var st: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &st, nil) == SQLITE_OK, let st else { return }
        defer { sqlite3_finalize(st) }
        bind(st, binds)
        while sqlite3_step(st) == SQLITE_ROW { f(st) }
    }
    private func exec(_ sql: String, _ binds: [Any]) {
        var st: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &st, nil) == SQLITE_OK, let st else { return }
        defer { sqlite3_finalize(st) }
        bind(st, binds)
        sqlite3_step(st)
    }
    private func bind(_ st: OpaquePointer, _ binds: [Any]) {
        let T = unsafeBitCast(-1, to: sqlite3_destructor_type.self)
        for (i, b) in binds.enumerated() {
            let n = Int32(i + 1)
            switch b {
            case let v as Int: sqlite3_bind_int64(st, n, Int64(v))
            case let v as Double: sqlite3_bind_double(st, n, v)
            case let v as String: sqlite3_bind_text(st, n, v, -1, T)
            default: break
            }
        }
    }
    private func blob(_ st: OpaquePointer, _ c: Int32) -> Data? {
        guard let p = sqlite3_column_blob(st, c) else { return nil }
        let n = Int(sqlite3_column_bytes(st, c)); return n > 0 ? Data(bytes: p, count: n) : nil
    }
    private func text(_ st: OpaquePointer, _ c: Int32) -> String? {
        sqlite3_column_text(st, c).map { String(cString: $0) }
    }

    // MARK: People
    private func people(_ sql: String) -> [Person] {
        var out: [Person] = []
        rows(sql) { st in
            let isNamed = sqlite3_column_int(st, 0) == 1  // kind: 1 = named person
            let key = Int(sqlite3_column_int64(st, 1))
            out.append(Person(
                kind: isNamed ? .named(key) : .cluster(key),
                name: text(st, 2),
                photoCount: Int(sqlite3_column_int(st, 3)),
                avatarPhotoPath: text(st, 4) ?? "",
                avatarRect: CGRect(x: sqlite3_column_double(st, 5), y: sqlite3_column_double(st, 6),
                                   width: sqlite3_column_double(st, 7), height: sqlite3_column_double(st, 8)),
                avatarThumb: blob(st, 9)))
        }
        return out
    }
    /// Both grids read the indexer-maintained `group_summary` table, so opening the app or naming a
    /// group never has to scan the faces table.
    private static let groupSQL = """
        SELECT s.kind, s.key, p.name, s.photo_count, ph.path, f.x, f.y, f.w, f.h, b.thumb
        FROM group_summary s
        JOIN faces f ON f.id = s.cover_face_id
        JOIN photos ph ON ph.id = f.photo_id
        LEFT JOIN face_blobs b ON b.face_id = f.id
        LEFT JOIN people p ON s.kind = 1 AND p.id = s.key
        WHERE s.kind = ?
        """
    func namedPeople() -> [Person] {
        people(Self.groupSQL.replacingOccurrences(of: "s.kind = ?", with: "s.kind = 1") + " ORDER BY p.name COLLATE NOCASE")
    }
    /// Unnamed groups, biggest first, so the most valuable ones get named first.
    func unnamedClusters() -> [Person] {
        people(Self.groupSQL.replacingOccurrences(of: "s.kind = ?", with: "s.kind = 0") + " ORDER BY s.photo_count DESC")
    }
    // MARK: Photos
    func photos(for p: Person) -> [PhotoItem] {
        let (col, key): (String, Int) = {
            switch p.kind {
            case .named(let i): return ("person_id", i)
            case .cluster(let i): return ("cluster_id", i)
            }
        }()
        var out: [PhotoItem] = []
        rows("""
            SELECT ph.id, ph.path, ph.taken_at FROM photos ph
            WHERE ph.id IN (SELECT photo_id FROM faces WHERE \(col)=?) ORDER BY ph.taken_at, ph.path
            """, [key]) {
            out.append(PhotoItem(id: Int(sqlite3_column_int64($0, 0)), path: text($0, 1) ?? "",
                                 takenAt: sqlite3_column_type($0, 2) == SQLITE_NULL ? nil : sqlite3_column_double($0, 2)))
        }
        return out
    }

    // MARK: Suggestions, duplicates, undo
    /// Open name suggestions, keyed by unnamed-group id.
    func suggestions() -> [Int: Suggestion] {
        var out: [Int: Suggestion] = [:]
        rows("""
            SELECT s.cluster_id, s.name, s.source, s.gap_years FROM suggestions s
            WHERE s.dismissed = 0 AND s.cluster_id IN (SELECT key FROM group_summary WHERE kind = 0)
            """) {
            let c = Int(sqlite3_column_int64($0, 0))
            out[c] = Suggestion(clusterId: c, name: text($0, 1) ?? "", source: text($0, 2) ?? "named",
                                gapYears: sqlite3_column_type($0, 3) == SQLITE_NULL ? nil : sqlite3_column_double($0, 3))
        }
        return out
    }
    func dismissSuggestion(cluster: Int) { exec("UPDATE suggestions SET dismissed=1 WHERE cluster_id=?", [cluster]) }

    /// The biggest duplicate / burst groups first (capped: the list is for review, not completeness).
    func duplicateGroups(limit: Int = 300) -> [DuplicateGroup] {
        var order: [Int] = [], byId: [Int: [PhotoItem]] = [:]
        rows("""
            WITH top AS (SELECT group_id FROM dup_groups GROUP BY group_id ORDER BY COUNT(*) DESC, group_id LIMIT ?)
            SELECT d.group_id, ph.id, ph.path, ph.taken_at, d.is_best FROM dup_groups d
            JOIN top ON top.group_id = d.group_id JOIN photos ph ON ph.id = d.photo_id
            ORDER BY d.group_id, d.is_best DESC, ph.taken_at
            """, [limit]) {
            let g = Int(sqlite3_column_int64($0, 0))
            if byId[g] == nil { order.append(g) }
            byId[g, default: []].append(PhotoItem(
                id: Int(sqlite3_column_int64($0, 1)), path: text($0, 2) ?? "",
                takenAt: sqlite3_column_type($0, 3) == SQLITE_NULL ? nil : sqlite3_column_double($0, 3),
                isBest: sqlite3_column_int($0, 4) == 1))
        }
        return order.map { DuplicateGroup(id: $0, photos: byId[$0] ?? []) }
    }
    func duplicateGroupCount() -> Int {
        var n = 0
        rows("SELECT COUNT(DISTINCT group_id) FROM dup_groups") { n = Int(sqlite3_column_int64($0, 0)) }
        return n
    }

    /// Label of the edit ⌘-undo would revert, if any.
    func lastActionLabel() -> String? {
        var label: String?
        rows("SELECT label FROM actions WHERE undone=0 ORDER BY id DESC LIMIT 1") { label = text($0, 0) }
        return label
    }

    // MARK: Settings (admin panel)
    func setting(_ key: String, default d: Double) -> Double {
        var v = d
        rows("SELECT value FROM settings WHERE key=?", [key]) { v = sqlite3_column_double($0, 0) }
        return v
    }
    func save(_ key: String, _ value: Double) {
        exec("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", [key, value])
    }
}
