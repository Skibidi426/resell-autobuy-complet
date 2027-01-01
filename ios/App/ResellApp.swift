import SwiftUI
import ResellClient

@main
struct ResellApp: App {
    var body: some Scene {
        WindowGroup { CRMView() }
    }
}

private struct CRMView: View {
    @State private var credentials: CRMCredentials?
    @State private var client: CRMClient?
    @State private var status: CRMStatus?
    @State private var listings: [CRMListing] = []
    @State private var platform = Marketplace.all
    @State private var refreshID = UUID()
    @State private var connectionID = UUID()
    @State private var lastSync: Date?
    @State private var issue: String?
    @State private var loading = false
    @State private var settings = false

    var body: some View {
        NavigationStack {
            List {
                if client == nil {
                    Button("Associer le PC", systemImage: "link") { settings = true }
                }
                if loading {
                    ProgressView("Synchronisation du CRM")
                }
                if let issue {
                    Text(issue).foregroundStyle(.secondary)
                }
                if let lastSync {
                    LabeledContent("Dernière synchronisation", value: lastSync.formatted())
                }
                if let status {
                    Section("État du CRM") {
                        LabeledContent("Mode", value: status.bot.dryRun ? "Simulation" : "Réel")
                        LabeledContent("Moteur", value: engineLabel(status.bot))
                        LabeledContent("Autocop", value: status.autocop.arme ? "Armé" : "Désarmé")
                        LabeledContent("Veille Leboncoin", value: status.veille.active ? "Active" : "Inactive")
                        if let heartbeat = status.veille.heartbeat {
                            LabeledContent("Dernier signal", value: Date(timeIntervalSince1970: heartbeat).formatted())
                        }
                        LabeledContent("Redémarrages", value: status.veille.redemarrages.formatted())
                    }
                    Section("Annonces") {
                        Picker("Plateforme", selection: $platform) {
                            ForEach(Marketplace.allCases) { value in Text(value.label).tag(value) }
                        }
                        .onChange(of: platform) { _, _ in
                            listings = []
                            refreshID = UUID()
                        }
                        if listings.isEmpty, !loading, issue == nil {
                            Text("Aucune annonce à afficher.").foregroundStyle(.secondary)
                        }
                        ForEach(listings) { listing in ListingRow(listing: listing) }
                    }
                }
            }
            .navigationTitle("Resell")
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Connexion", systemImage: "gearshape") { settings = true }
                }
            }
            .refreshable { refreshID = UUID() }
            .task {
                do {
                    if let saved = try CredentialStore.load() { connect(saved) }
                } catch {
                    issue = error.localizedDescription
                }
            }
            .task(id: refreshID) { await reload() }
            .sheet(isPresented: $settings) {
                ConnectionView(server: credentials?.server.absoluteString ?? "",
                               connected: credentials != nil, onConnect: connect, onRemove: disconnect)
            }
        }
    }

    private func engineLabel(_ bot: CRMStatus.Bot) -> String {
        if bot.arret { return "Arrêt demandé" }
        if bot.pause { return "En pause" }
        guard let active = bot.actif else { return "Inconnu" }
        return active ? "Actif" : "Arrêté"
    }

    private func connect(_ newCredentials: CRMCredentials) {
        clearResults()
        credentials = newCredentials
        client = CRMClient(credentials: newCredentials)
        refreshID = UUID()
    }

    private func disconnect() {
        clearResults()
        client = nil
        credentials = nil
        refreshID = UUID()
    }

    private func clearResults() {
        connectionID = UUID()
        status = nil
        listings = []
        lastSync = nil
        issue = nil
        loading = false
    }

    @MainActor private func reload() async {
        guard let client else { return }
        let selected = platform
        let connection = connectionID
        let attempt = refreshID
        loading = true
        issue = nil
        defer { if refreshID == attempt { loading = false } }
        do {
            let latest = try await client.status()
            let feed = try await client.listings(platform: selected)
            try Task.checkCancellation()
            guard refreshID == attempt, connection == connectionID else { return }
            status = latest
            listings = feed
            lastSync = .now
        } catch {
            guard !Task.isCancelled, refreshID == attempt, connection == connectionID else { return }
            if let refusal = error as? CRMError, refusal == .unauthorized || refusal == .forbidden {
                status = nil
                listings = []
                lastSync = nil
            }
            issue = error.localizedDescription
        }
    }
}

private struct ListingRow: View {
    let listing: CRMListing

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            if let url = listing.listingURL {
                Link(listing.titre, destination: url)
            } else {
                Text(listing.titre)
            }
            let label = Marketplace(rawValue: listing.plateforme)?.label ?? listing.plateforme
            let price = listing.prix?.formatted(.currency(code: "EUR")) ?? "Prix inconnu"
            Text("\(label) · \(listing.niche.uppercased()) · \(price)")
                .font(.footnote).foregroundStyle(.secondary)
        }
    }
}

private struct ConnectionView: View {
    @Environment(\.dismiss) private var dismiss
    @State var server: String
    @State private var token = ""
    @State private var issue: String?
    let connected: Bool
    let onConnect: (CRMCredentials) -> Void
    let onRemove: () -> Void

    init(server: String, connected: Bool, onConnect: @escaping (CRMCredentials) -> Void,
         onRemove: @escaping () -> Void) {
        _server = State(initialValue: server)
        self.connected = connected
        self.onConnect = onConnect
        self.onRemove = onRemove
    }

    var body: some View {
        NavigationStack {
            Form {
                TextField("Adresse HTTPS du PC", text: $server)
                    .textContentType(.URL).keyboardType(.URL)
                    .textInputAutocapitalization(.never).autocorrectionDisabled()
                SecureField("Jeton du CRM", text: $token)
                    .textInputAutocapitalization(.never).autocorrectionDisabled()
                if let issue { Text(issue).foregroundStyle(.secondary) }
                Button("Enregistrer l’association", action: save)
                if connected {
                    Button("Oublier ce PC", role: .destructive, action: remove)
                }
            }
            .navigationTitle("Connexion au CRM")
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Fermer") { dismiss() } } }
        }
    }

    private func save() {
        do {
            let credentials = try CRMCredentials(server: server, token: token)
            try CredentialStore.save(credentials)
            token = ""
            onConnect(credentials)
            dismiss()
        } catch {
            issue = error.localizedDescription
        }
    }

    private func remove() {
        do {
            try CredentialStore.remove()
            onRemove()
            dismiss()
        } catch {
            issue = error.localizedDescription
        }
    }
}
