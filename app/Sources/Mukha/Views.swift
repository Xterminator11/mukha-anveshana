import SwiftUI

enum Section: Hashable { case people, label, person(Person) }

struct ContentView: View {
    @EnvironmentObject var m: AppModel
    @State private var section: Section? = .people
    @State private var sidebarSearch = ""

    var body: some View {
        NavigationSplitView {
            List(selection: $section) {
                Label("People", systemImage: "person.2").tag(Section.people)
                Label("Name Faces (\(m.unnamed.count))", systemImage: "person.crop.circle.badge.questionmark").tag(Section.label)
                SwiftUI.Section("Named") {
                    ForEach(m.named.filter { sidebarSearch.isEmpty || ($0.name ?? "").localizedCaseInsensitiveContains(sidebarSearch) }) { p in
                        HStack { AvatarView(person: p, size: 24); Text(p.name ?? ""); Spacer(); Text("\(p.photoCount)").foregroundStyle(.secondary).font(.caption) }
                            .tag(Section.person(p))
                    }
                }
            }
            .searchable(text: $sidebarSearch, placement: .sidebar, prompt: "Find person")
            .navigationSplitViewColumnWidth(min: 220, ideal: 260)
        } detail: {
            switch section ?? .people {
            case .people: PeopleGrid()
            case .label: LabelingView()
            case .person(let p): PhotoGrid(person: p)
            }
        }
        // Google-style search at the top with name suggestions
        .searchable(text: $m.query, prompt: "Search people") {
            ForEach(m.suggestions) { p in
                Label(p.name ?? "", systemImage: "person.crop.circle").searchCompletion(p.name ?? "")
            }
        }
        .onChange(of: m.query) { _, q in if !q.isEmpty { section = .people } }
    }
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
    var body: some View {
        ScrollView {
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 130), spacing: 24)], spacing: 28) {
                ForEach(m.filtered) { p in
                    NavigationLink(value: p) {
                        VStack { AvatarView(person: p); Text(p.name ?? "").font(.headline); Text("\(p.photoCount) photos").font(.caption).foregroundStyle(.secondary) }
                    }.buttonStyle(.plain)
                }
            }.padding(28)
        }
        .navigationTitle("People")
        .navigationDestination(for: Person.self) { PhotoGrid(person: $0) }
    }
}

/// Circular avatars with photo-count badge; type a name and press Return to name the whole group.
struct LabelingView: View {
    @EnvironmentObject var m: AppModel
    var body: some View {
        ScrollView {
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 150), spacing: 24)], spacing: 28) {
                ForEach(m.unnamed) { p in ClusterCard(person: p) }
            }.padding(28)
        }
        .navigationTitle("Name Faces")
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
            TextField("Name", text: $name).textFieldStyle(.roundedBorder).multilineTextAlignment(.center)
                .onSubmit { m.name(person, as: name) }
            // Typing an existing name merges this group into that person (e.g. a side-profile group).
            if !name.isEmpty, let hit = m.named.first(where: { ($0.name ?? "").localizedCaseInsensitiveContains(name) && $0.name != name }) {
                Button("Same as \(hit.name ?? "")") { m.name(person, as: hit.name ?? "") }.buttonStyle(.link).font(.caption)
            }
        }
        .padding(14).background(.quaternary.opacity(0.4), in: RoundedRectangle(cornerRadius: 16))
    }
}

struct PhotoGrid: View {
    @EnvironmentObject var m: AppModel
    let person: Person
    var body: some View {
        let photos = m.db.photos(for: person)
        ScrollView {
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 170), spacing: 6)], spacing: 6) {
                ForEach(photos) { ph in
                    Group {
                        if let img = Thumbnails.image(path: ph.path, maxSize: 400) { Image(nsImage: img).resizable().scaledToFill() }
                        else { Color.gray.opacity(0.2) }
                    }
                    .frame(height: 170).clipped().clipShape(RoundedRectangle(cornerRadius: 6))
                    .onTapGesture(count: 2) { NSWorkspace.shared.open(URL(fileURLWithPath: ph.path)) }
                }
            }.padding(10)
        }
        .navigationTitle(person.name ?? "Unnamed")
        .navigationSubtitle("\(photos.count) photos")
    }
}

/// ⌘, — controls how aggressively background / barely visible faces are ignored.
struct AdminView: View {
    @EnvironmentObject var m: AppModel
    @State private var strictness = 0.5
    @State private var grouping = 0.55
    var body: some View {
        Form {
            Slider(value: $strictness, in: 0...1) { Text("Ignore background faces") } minimumValueLabel: { Text("Lenient") } maximumValueLabel: { Text("Strict") }
            Text("Higher values skip small, blurry or low-confidence faces. Applies on the next scan.").font(.caption).foregroundStyle(.secondary)
            Slider(value: $grouping, in: 0.3...0.8) { Text("Grouping tolerance") } minimumValueLabel: { Text("Tight") } maximumValueLabel: { Text("Loose") }
        }
        .formStyle(.grouped).frame(width: 460).padding()
        .onAppear { strictness = m.db.setting("strictness", default: 0.5); grouping = m.db.setting("cluster_distance", default: 0.55) }
        .onChange(of: strictness) { _, v in m.db.save("strictness", v) }
        .onChange(of: grouping) { _, v in m.db.save("cluster_distance", v) }
    }
}
