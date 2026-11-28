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

struct PhotoItem: Identifiable, Hashable { let id: Int; let path: String }

/// Read/write access to the indexer's SQLite DB (the Python side owns the schema).
final class Database {
    private var db: OpaquePointer?
    init(path: String) throws {
        guard sqlite3_open(path, &db) == SQLITE_OK else { throw NSError(domain: "db", code: 1) }
        sqlite3_busy_timeout(db, 3000)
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
            let isNamed = sqlite3_column_int(st, 0) == 1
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
    func namedPeople() -> [Person] {
        people("""
        SELECT 1, p.id, p.name, COUNT(DISTINCT f.photo_id),
               (SELECT ph.path FROM faces f2 JOIN photos ph ON ph.id=f2.photo_id WHERE f2.person_id=p.id ORDER BY f2.det_score*f2.h DESC LIMIT 1),
               (SELECT f2.x FROM faces f2 WHERE f2.person_id=p.id ORDER BY f2.det_score*f2.h DESC LIMIT 1),
               (SELECT f2.y FROM faces f2 WHERE f2.person_id=p.id ORDER BY f2.det_score*f2.h DESC LIMIT 1),
               (SELECT f2.w FROM faces f2 WHERE f2.person_id=p.id ORDER BY f2.det_score*f2.h DESC LIMIT 1),
               (SELECT f2.h FROM faces f2 WHERE f2.person_id=p.id ORDER BY f2.det_score*f2.h DESC LIMIT 1),
               (SELECT f2.thumb FROM faces f2 WHERE f2.person_id=p.id ORDER BY f2.det_score*f2.h DESC LIMIT 1)
        FROM people p JOIN faces f ON f.person_id=p.id GROUP BY p.id ORDER BY p.name COLLATE NOCASE
        """)
    }
    /// Unnamed groups, biggest first, so the most valuable ones get named first.
    func unnamedClusters() -> [Person] {
        people("""
        SELECT 0, f.cluster_id, NULL, COUNT(DISTINCT f.photo_id), ph.path, f.x, f.y, f.w, f.h, f.thumb, MAX(f.det_score*f.h)
        FROM faces f JOIN photos ph ON ph.id=f.photo_id
        WHERE f.person_id IS NULL AND f.cluster_id IS NOT NULL
        GROUP BY f.cluster_id
        ORDER BY 4 DESC
        """)
    }
    func nameCluster(_ cluster: Int, as name: String) {
        var pid = 0
        rows("SELECT id FROM people WHERE name=?", [name]) { pid = Int(sqlite3_column_int64($0, 0)) }
        if pid == 0 {
            exec("INSERT INTO people(name) VALUES(?)", [name])
            pid = Int(sqlite3_last_insert_rowid(db))
        }
        exec("UPDATE faces SET person_id=?, cluster_id=NULL WHERE cluster_id=? AND person_id IS NULL", [pid, cluster])
    }

    // MARK: Photos
    func photos(for p: Person) -> [PhotoItem] {
        let (col, key): (String, Int) = { if case .named(let i) = p.kind { return ("person_id", i) } else if case .cluster(let i) = p.kind { return ("cluster_id", i) }; return ("", 0) }()
        var out: [PhotoItem] = []
        rows("SELECT DISTINCT ph.id, ph.path FROM faces f JOIN photos ph ON ph.id=f.photo_id WHERE f.\(col)=? ORDER BY ph.path", [key]) {
            out.append(PhotoItem(id: Int(sqlite3_column_int64($0, 0)), path: text($0, 1) ?? ""))
        }
        return out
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
