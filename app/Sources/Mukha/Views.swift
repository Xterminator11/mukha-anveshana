import SwiftUI

enum Section: Hashable { case people, label, results, duplicates, person(Person) }

enum Finder {
    /// "Show in Finder": selects the files in a Finder window.
    static func reveal(_ paths: [String]) {
        NSWorkspace.shared.activateFileViewerSelecting(paths.map { URL(fileURLWithPath: $0) })
    }
    static func open(_ path: String) { NSWorkspace.shared.open(URL(fileURLWithPath: path)) }
}

struct ContentView: View {
    @EnvironmentObject var m: AppModel
    @State private var section: Section? = .people
    @State private var sidebarSearch = ""

    var body: some View {
        NavigationSplitView {
            List(selection: $section) {
                Label("People", systemImage: "person.2").tag(Section.people)
                Label("Name Faces (\(m.unnamed.count))", systemImage: "person.crop.circle.badge.questionmark").tag(Section.label)
                if m.results != nil { Label("Search Results", systemImage: "magnifyingglass").tag(Section.results) }
                Label("Duplicates (\(m.duplicateCount))", systemImage: "square.on.square").tag(Section.duplicates)
                SwiftUI.Section("Named") {
                    ForEach(m.named.filter { sidebarSearch.isEmpty || ($0.name ?? "").localizedCaseInsensitiveContains(sidebarSearch) }) { p in
                        HStack { AvatarView(person: p, size: 24); Text(p.name ?? ""); Spacer(); Text("\(p.photoCount)").foregroundStyle(.secondary).font(.caption) }
                            .groupDropTarget(p)     // drop a group here to merge it into this person
                            .tag(Section.person(p))
                    }
                }
            }
            .searchable(text: $sidebarSearch, placement: .sidebar, prompt: "Find person")
            .navigationSplitViewColumnWidth(min: 220, ideal: 260)
            .safeAreaInset(edge: .bottom) {
                if m.watching {
                    Label(m.watchNote.isEmpty ? "Watching your folders" : m.watchNote, systemImage: "eye")
                        .font(.caption).foregroundStyle(.secondary).lineLimit(1)
                        .frame(maxWidth: .infinity, alignment: .leading).padding(10)
                }
            }
        } detail: {
            switch section ?? .people {
            case .people: PeopleGrid()
            case .label: LabelingView()
            case .results: SearchResultsView()
            case .duplicates: DuplicatesView()
            case .person(let p): PersonPage(person: p).id(p.id)
            }
        }
        // Google-style search at the top. Names autocomplete; "Mom AND Dad" finds photos with both.
        .searchable(text: $m.query, prompt: "Search people, e.g. Mom and Dad") {
            ForEach(m.completions) { c in
                Label(c.completion, systemImage: "person.crop.circle").searchCompletion(c.completion)
            }
        }
        .onSubmit(of: .search) { m.runSearch(); section = .results }
        .onChange(of: m.named) { _, named in
            // the person being viewed may have been merged away or un-named
            if case .person(let p)? = section, !named.contains(where: { $0.kind == p.kind }) { section = .people }
        }
        .overlay(alignment: .bottom) { ToastView().padding(.bottom, 16) }
    }
}

/// "Merged Mother into Mom   [Undo]" — every edit can be taken back.
struct ToastView: View {
    @EnvironmentObject var m: AppModel
    var body: some View {
        if let t = m.toast {
            HStack(spacing: 12) {
                Text(t.text).lineLimit(2)
                if t.canUndo { Button("Undo") { m.undo() }.buttonStyle(.link) }
                Button { m.toast = nil } label: { Image(systemName: "xmark") }.buttonStyle(.plain).foregroundStyle(.secondary)
            }
            .padding(.horizontal, 16).padding(.vertical, 10)
            .background(.regularMaterial, in: Capsule()).shadow(radius: 8, y: 2)
            .transition(.move(edge: .bottom).combined(with: .opacity))
            .task(id: t.id) {
                try? await Task.sleep(for: .seconds(8))
                if m.toast?.id == t.id { withAnimation { m.toast = nil } }
            }
        }
    }
}

// MARK: Drag & drop between groups

struct GroupDropTarget: ViewModifier {
    @EnvironmentObject var m: AppModel
    let person: Person
    @State private var targeted = false
    func body(content: Content) -> some View {
        content
            .overlay { if targeted { RoundedRectangle(cornerRadius: 14).strokeBorder(Color.accentColor, lineWidth: 3) } }
            .dropDestination(for: String.self) { tokens, _ in
                m.drop(tokens, onto: person)
                return true
            } isTargeted: { targeted = $0 }
    }
}
extension View {
    func groupDropTarget(_ p: Person) -> some View { modifier(GroupDropTarget(person: p)) }
}

struct AvatarView: View {
    let person: Person
    var size: CGFloat = 96
    var body: some View {
        Group {
            if let d = person.avatarThumb, let img = NSImage(data: d) {
                Image(nsImage: img).resizable().scaledToFill()
            } else if let img = Thumbnails.faceCrop(path: person.avatarPhotoPath, rect: person.avatarRect) {
                Image(nsImage: img).resizable().scaledToFill()
            } else { Color.gray.opacity(0.3) }
        }
        .frame(width: size, height: size).clipShape(Circle())
        .overlay(Circle().strokeBorder(.white.opacity(0.4), lineWidth: 1))
        .shadow(color: .black.opacity(0.15), radius: size > 40 ? 6 : 1, y: 2)
    }
}

struct PeopleGrid: View {
    @EnvironmentObject var m: AppModel
    @State private var renaming: Person?
    var body: some View {
        ScrollView {
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 130), spacing: 24)], spacing: 28) {
                ForEach(m.filtered) { p in
                    NavigationLink(value: p) {
                        VStack { AvatarView(person: p); Text(p.name ?? "").font(.headline); Text("\(p.photoCount) photos").font(.caption).foregroundStyle(.secondary) }
                            .padding(8)
                    }
                    .buttonStyle(.plain)
                    .draggable(p.ref.token)          // drag onto another person to merge
                    .groupDropTarget(p)
                    .contextMenu {
                        Button("Rename…") { renaming = p }
                        Button("Remove Name", role: .destructive) { m.removeName(p) }
                    }
                }
            }.padding(28)
        }
        .navigationTitle("People")
        .navigationSubtitle("Drag a person onto another to merge them")
        .navigationDestination(for: Person.self) { PersonPage(person: $0) }
        .sheet(item: $renaming) { RenameSheet(person: $0) }
    }
}

struct RenameSheet: View {
    @EnvironmentObject var m: AppModel
    @Environment(\.dismiss) private var dismiss
    let person: Person
    @State private var name = ""
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Rename").font(.headline)
            TextField("Name", text: $name).textFieldStyle(.roundedBorder).frame(width: 280).onSubmit(done)
            Text("Using a name that already exists merges the two people.").font(.caption).foregroundStyle(.secondary)
            HStack { Spacer(); Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction); Button("Rename", action: done).keyboardShortcut(.defaultAction) }
        }
        .padding(20).onAppear { name = person.name ?? "" }
    }
    private func done() { m.rename(person, to: name); dismiss() }
}

/// Circular avatars with photo-count badge; type a name and press Return to name the whole group.
struct LabelingView: View {
    @EnvironmentObject var m: AppModel
    var body: some View {
        ScrollView {
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 170), spacing: 24)], spacing: 28) {
                ForEach(m.unnamed) { p in ClusterCard(person: p) }
            }.padding(28)
        }
        .navigationTitle("Name Faces")
        .navigationSubtitle("Drag one group onto another if they are the same person")
        .overlay { if m.unnamed.isEmpty { ContentUnavailableView("All faces named", systemImage: "checkmark.circle") } }
    }
}

struct ClusterCard: View {
    @EnvironmentObject var m: AppModel
    let person: Person
    @State private var name = ""
    var body: some View {
        VStack(spacing: 10) {
            AvatarView(person: person, size: 110)
                .overlay(alignment: .bottomTrailing) {
                    Text("\(person.photoCount)").font(.caption.bold()).padding(.horizontal, 7).padding(.vertical, 3)
                        .background(.regularMaterial, in: Capsule()).offset(x: 4, y: 4)
                }
                .draggable(person.ref.token)
            // "Is this Ravi?" — from already-named people (also across ages), Contacts photos or photo metadata
            if let s = m.suggestions[person.clusterId ?? -1] {
                VStack(spacing: 6) {
                    Text(question(s)).font(.callout.weight(.medium)).multilineTextAlignment(.center)
                    HStack {
                        Button("Yes, \(s.name)") { m.confirm(s) }.buttonStyle(.borderedProminent).controlSize(.small)
                        Button("No") { m.dismiss(s) }.controlSize(.small)
                    }
                }
            }
            TextField("Name", text: $name).textFieldStyle(.roundedBorder).multilineTextAlignment(.center)
                .onSubmit { m.name(person, as: name) }
            // Typing an existing name merges this group into that person (e.g. a side-profile group).
            if !name.isEmpty, let hit = m.named.first(where: { ($0.name ?? "").localizedCaseInsensitiveContains(name) && $0.name != name }) {
                Button("Same as \(hit.name ?? "")") { m.name(person, as: hit.name ?? "") }.buttonStyle(.link).font(.caption)
            }
        }
        .padding(14).background(.quaternary.opacity(0.4), in: RoundedRectangle(cornerRadius: 16))
        .groupDropTarget(person)
    }
    private func question(_ s: Suggestion) -> String {
        if let g = s.gapYears, g >= 2 { return "Could be \(s.name), \(Int(g.rounded())) years apart" }
        switch s.source {
        case "contacts": return "Is this \(s.name)? (matches a Contacts photo)"
        case "xmp": return "Tagged \(s.name) in the photo's metadata"
        default: return "Is this \(s.name)?"
        }
    }
}

// MARK: Photos

struct PersonPage: View {
    @EnvironmentObject var m: AppModel
    let person: Person
    @State private var photos: [PhotoItem] = []
    var body: some View {
        PhotoCollection(photos: photos, group: person)
            .navigationTitle(person.name ?? "Unnamed")
            .navigationSubtitle("\(photos.count) photos")
            .task(id: m.revision) { photos = m.db.photos(for: person) }
    }
}

struct SearchResultsView: View {
    @EnvironmentObject var m: AppModel
    var body: some View {
        if let r = m.results {
            VStack(spacing: 0) {
                if !r.unknown.isEmpty || !r.ambiguous.isEmpty {
                    VStack(alignment: .leading, spacing: 2) {
                        if !r.unknown.isEmpty { Text("No one named \(r.unknown.joined(separator: ", "))") }
                        ForEach(r.ambiguous.sorted(by: { $0.key < $1.key }), id: \.key) { k, v in Text("“\(k)” could be \(v.joined(separator: ", ")) — type more of the name") }
                    }
                    .font(.callout).foregroundStyle(.orange).frame(maxWidth: .infinity, alignment: .leading).padding(10)
                }
                PhotoCollection(photos: r.photos, group: nil)
                    .overlay { if r.photos.isEmpty { ContentUnavailableView.search(text: r.query) } }
            }
            .navigationTitle(r.query)
            .navigationSubtitle("\(r.photos.count) photos")
        } else {
            ContentUnavailableView("Search for people", systemImage: "magnifyingglass", description: Text("Try “Mom and Dad”"))
        }
    }
}

struct PhotoTile: View {
    let photo: PhotoItem
    var selected = false
    var height: CGFloat = 170
    var body: some View {
        Group {
            if let img = Thumbnails.image(path: photo.path, maxSize: 400) { Image(nsImage: img).resizable().scaledToFill() }
            else { Color.gray.opacity(0.2) }
        }
        .frame(height: height).clipped().clipShape(RoundedRectangle(cornerRadius: 6))
        .overlay { if selected { RoundedRectangle(cornerRadius: 6).strokeBorder(Color.accentColor, lineWidth: 3) } }
        .overlay(alignment: .topTrailing) {
            if selected { Image(systemName: "checkmark.circle.fill").symbolRenderingMode(.palette).foregroundStyle(.white, Color.accentColor).padding(6) }
        }
    }
}

/// Photo grid with selection, "Show in Finder", split-out, and a year-by-year timeline.
struct PhotoCollection: View {
    @EnvironmentObject var m: AppModel
    let photos: [PhotoItem]
    var group: Person?          // set when the photos belong to one group: enables "Not <name>"
    @State private var selected = Set<Int>()
    @State private var mode: Mode = .grid
    enum Mode: String, CaseIterable { case grid = "Grid", timeline = "Timeline" }

    private var yearSections: [(year: String, photos: [PhotoItem])] {
        let cal = Calendar.current
        let groups = Dictionary(grouping: photos) { $0.date.map { String(cal.component(.year, from: $0)) } ?? "Undated" }
        return groups.keys.sorted { a, b in a == "Undated" ? false : b == "Undated" ? true : a < b }.map { ($0, groups[$0] ?? []) }
    }
    private func paths(for id: Int) -> [String] {
        let ids = selected.contains(id) ? selected : [id]
        return photos.filter { ids.contains($0.id) }.map(\.path)
    }

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                if mode == .grid {
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 170), spacing: 6)], spacing: 6) {
                        ForEach(photos) { tile($0, height: 170) }
                    }.padding(10)
                } else {
                    VStack(alignment: .leading, spacing: 0) {
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack { ForEach(yearSections, id: \.year) { y in
                                Button(y.year) { withAnimation { proxy.scrollTo(y.year, anchor: .top) } }.buttonStyle(.bordered).controlSize(.small)
                            } }.padding(.horizontal, 12).padding(.vertical, 8)
                        }
                        LazyVStack(alignment: .leading, spacing: 14, pinnedViews: [.sectionHeaders]) {
                            ForEach(yearSections, id: \.year) { y in
                                SwiftUI.Section {
                                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 130), spacing: 6)], spacing: 6) {
                                        ForEach(y.photos) { tile($0, height: 130) }
                                    }.padding(.horizontal, 10)
                                } header: {
                                    HStack(alignment: .firstTextBaseline) {
                                        Text(y.year).font(.title2.bold())
                                        Text("\(y.photos.count) photos").font(.caption).foregroundStyle(.secondary)
                                        Spacer()
                                    }
                                    .padding(.horizontal, 12).padding(.vertical, 6).background(.bar).id(y.year)
                                }
                            }
                        }
                    }
                }
            }
        }
        .toolbar {
            ToolbarItem {
                Picker("View", selection: $mode) { ForEach(Mode.allCases, id: \.self) { Text($0.rawValue).tag($0) } }.pickerStyle(.segmented)
            }
            ToolbarItem {
                Button { Finder.reveal(photos.filter { selected.contains($0.id) }.map(\.path)) } label: { Label("Show in Finder", systemImage: "folder") }
                    .disabled(selected.isEmpty).help("Show the selected photos in Finder")
            }
            if let g = group {
                ToolbarItem {
                    Button { m.split(g, photos: Array(selected)); selected = [] } label: { Label("Not \(g.name ?? "this group")", systemImage: "person.fill.xmark") }
                        .disabled(selected.isEmpty).help("Move the selected photos out into a separate group")
                }
            }
        }
        .onChange(of: photos) { _, new in selected = selected.intersection(Set(new.map(\.id))) }
    }

    @ViewBuilder private func tile(_ ph: PhotoItem, height: CGFloat) -> some View {
        PhotoTile(photo: ph, selected: selected.contains(ph.id), height: height)
            .onTapGesture(count: 2) { Finder.open(ph.path) }
            .onTapGesture { if selected.contains(ph.id) { selected.remove(ph.id) } else { selected.insert(ph.id) } }
            .contextMenu {
                Button("Show in Finder") { Finder.reveal(paths(for: ph.id)) }
                Button("Open") { Finder.open(ph.path) }
                if let g = group {
                    Divider()
                    Button("Not \(g.name ?? "this group")") {
                        m.split(g, photos: selected.contains(ph.id) ? Array(selected) : [ph.id]); selected = []
                    }
                }
            }
    }
}

// MARK: Duplicates

struct DuplicatesView: View {
    @EnvironmentObject var m: AppModel
    @State private var groups: [DuplicateGroup] = []
    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 22) {
                ForEach(groups) { g in
                    VStack(alignment: .leading, spacing: 6) {
                        Text("\(g.photos.count) similar photos").font(.headline)
                        ScrollView(.horizontal) {
                            HStack(alignment: .top, spacing: 10) {
                                ForEach(g.photos) { ph in
                                    VStack(alignment: .leading, spacing: 4) {
                                        PhotoTile(photo: ph, height: 140).frame(width: 190)
                                            .overlay(alignment: .topLeading) {
                                                if ph.isBest { Text("Largest").font(.caption2.bold()).padding(.horizontal, 6).padding(.vertical, 2).background(.regularMaterial, in: Capsule()).padding(6) }
                                            }
                                        Text((ph.path as NSString).lastPathComponent).font(.caption).lineLimit(1).frame(width: 190, alignment: .leading)
                                        Button("Show in Finder") { Finder.reveal([ph.path]) }.buttonStyle(.link).font(.caption)
                                    }
                                }
                            }
                        }
                    }
                }
            }.padding(20)
        }
        .navigationTitle("Duplicates")
        .navigationSubtitle("\(m.duplicateCount) groups — nothing is deleted; review them in Finder")
        .task(id: m.revision) { groups = m.db.duplicateGroups() }
        .overlay { if groups.isEmpty { ContentUnavailableView("No duplicates found", systemImage: "square.on.square") } }
    }
}

// MARK: Settings (⌘,)

/// Controls how aggressively background / barely visible faces are ignored, plus watching, duplicates and metadata.
struct AdminView: View {
    @EnvironmentObject var m: AppModel
    @State private var strictness = 0.5
    @State private var grouping = 0.55
    @State private var watch = false
    @State private var ageTolerance = 0.10
    @State private var dupDistance = 6.0
    @State private var xmpAuto = true
    @State private var xmpJPEG = false
    var body: some View {
        Form {
            SwiftUI.Section("Faces") {
                Slider(value: $strictness, in: 0...1) { Text("Ignore background faces") } minimumValueLabel: { Text("Lenient") } maximumValueLabel: { Text("Strict") }
                Text("Higher values skip small, blurry or low-confidence faces. Applies on the next scan.").font(.caption).foregroundStyle(.secondary)
                Slider(value: $grouping, in: 0.3...0.8) { Text("Grouping tolerance") } minimumValueLabel: { Text("Tight") } maximumValueLabel: { Text("Loose") }
                Slider(value: $ageTolerance, in: 0...0.15) { Text("Match across ages") } minimumValueLabel: { Text("Off") } maximumValueLabel: { Text("Generous") }
                Text("How readily a childhood group is suggested as an adult you already named. You always confirm.").font(.caption).foregroundStyle(.secondary)
                HStack {
                    Button("Suggest from Contacts photos") { m.suggestFromContacts() }
                    Button("Read names from photo metadata") { m.suggestFromMetadata() }
                }
            }
            SwiftUI.Section("New photos") {
                Toggle("Watch my folders and index new photos automatically", isOn: $watch)
                Text("Runs while Mukha is open. Faces in new photos join the people you have already named.").font(.caption).foregroundStyle(.secondary)
            }
            SwiftUI.Section("Duplicates") {
                Slider(value: $dupDistance, in: 0...14, step: 1) { Text("Similarity") } minimumValueLabel: { Text("Exact") } maximumValueLabel: { Text("Similar") }
                Button("Find duplicates again") { m.refreshDuplicates() }
            }
            SwiftUI.Section("Photo metadata (XMP)") {
                Toggle("Keep names in photo metadata up to date", isOn: $xmpAuto)
                Text("RAW photos get a sidecar .xmp file next to them; the RAW itself is never changed.").font(.caption).foregroundStyle(.secondary)
                Toggle("Also write names into JPEG files", isOn: $xmpJPEG)
                Text("Lets Apple Photos read the names. Edits the JPEG's metadata only (image data untouched); off by default.").font(.caption).foregroundStyle(.secondary)
                Button("Write names now") { m.writeMetadataNow() }
            }
        }
        .formStyle(.grouped).frame(width: 520).padding()
        .onAppear {
            strictness = m.db.setting("strictness", default: 0.5); grouping = m.db.setting("cluster_distance", default: 0.55)
            watch = m.db.setting("auto_watch", default: 0) == 1; ageTolerance = m.db.setting("age_slack_max", default: 0.10)
            dupDistance = m.db.setting("dup_distance", default: 6); xmpAuto = m.db.setting("xmp_auto", default: 1) == 1
            xmpJPEG = m.db.setting("xmp_mode", default: 0) == 1
        }
        .onChange(of: strictness) { _, v in m.db.save("strictness", v) }
        .onChange(of: grouping) { _, v in m.db.save("cluster_distance", v) }
        .onChange(of: watch) { _, v in m.setWatching(v) }
        .onChange(of: ageTolerance) { _, v in m.db.save("age_slack_max", v); m.db.save("age_slack_per_year", v / 5) }
        .onChange(of: dupDistance) { _, v in m.db.save("dup_distance", v) }
        .onChange(of: xmpAuto) { _, v in m.db.save("xmp_auto", v ? 1 : 0) }
        .onChange(of: xmpJPEG) { _, v in m.db.save("xmp_mode", v ? 1 : 0) }
    }
}
