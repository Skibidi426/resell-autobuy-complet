import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

public enum CRMError: LocalizedError, Equatable {
    case invalidServer, invalidToken, unauthorized, forbidden, rateLimited
    case offline, incompatibleResponse

    public var errorDescription: String? {
        switch self {
        case .invalidServer: "Saisissez une adresse HTTPS sans chemin ni identifiants."
        case .invalidToken: "Le format du jeton est invalide."
        case .unauthorized: "Le CRM refuse ce jeton. Vérifiez ou renouvelez l’association."
        case .forbidden: "Le CRM refuse cet accès. Vérifiez les autorisations du PC."
        case .rateLimited: "Le CRM limite les nouvelles tentatives. Réessayez plus tard."
        case .offline: "Le PC est injoignable. Vérifiez la connexion privée."
        case .incompatibleResponse: "La réponse du CRM est indisponible ou incompatible."
        }
    }
}

public struct CRMCredentials: Codable, Sendable {
    public let server: URL
    let token: String

    public init(server: String, token: String) throws {
        guard var address = URLComponents(string: server.trimmingCharacters(in: .whitespacesAndNewlines)),
              address.scheme?.lowercased() == "https",
              let host = address.host, !host.isEmpty,
              address.user == nil, address.password == nil, address.query == nil, address.fragment == nil,
              address.percentEncodedPath.isEmpty || address.percentEncodedPath == "/",
              address.port.map({ (1...65535).contains($0) }) ?? true else {
            throw CRMError.invalidServer
        }
        address.scheme = "https"
        address.path = ""
        guard let normalizedURL = address.url else { throw CRMError.invalidServer }
        let value = token.trimmingCharacters(in: .whitespacesAndNewlines)
        let allowed = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._~+/=-")
        guard (32...512).contains(value.utf8.count),
              value.unicodeScalars.allSatisfy(allowed.contains) else { throw CRMError.invalidToken }
        self.server = normalizedURL
        self.token = value
    }

    private enum CodingKeys: String, CodingKey { case server, token }

    public init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        try self.init(server: values.decode(URL.self, forKey: .server).absoluteString,
                      token: values.decode(String.self, forKey: .token))
    }
}

public enum Marketplace: String, CaseIterable, Identifiable, Sendable {
    case all = "toutes", vinted, leboncoin
    public var id: String { rawValue }
    public var label: String {
        switch self {
        case .all: "Toutes"
        case .vinted: "Vinted"
        case .leboncoin: "Leboncoin"
        }
    }
}

public struct CRMStatus: Decodable, Sendable {
    public struct Bot: Decodable, Sendable {
        public let actif: Bool?
        public let parentActif: Bool?
        public let arret: Bool
        public let pause: Bool
        public let dryRun: Bool
    }
    public struct Autocop: Decodable, Sendable {
        public let arme: Bool
    }
    public struct Veille: Decodable, Sendable {
        public let active: Bool
        public let heartbeat: TimeInterval?
        public let redemarrages: Int
    }
    public let lectureSeule: Bool
    public let horodatage: TimeInterval
    public let bot: Bot
    public let autocop: Autocop
    public let veille: Veille
}

public struct CRMListing: Decodable, Identifiable, Sendable {
    public let id: Int
    public let titre: String
    public let plateforme: String
    public let niche: String
    public let prix: Decimal?
    private let url: String?

    public var listingURL: URL? {
        let allowed = ["vinted": ["vinted.fr", "www.vinted.fr"], "leboncoin": ["leboncoin.fr", "www.leboncoin.fr"]]
        guard let url, let link = URLComponents(string: url), link.scheme == "https",
              link.user == nil, link.password == nil, link.port == nil,
              let host = link.host?.lowercased(), allowed[plateforme]?.contains(host) == true
        else { return nil }
        return link.url
    }
}

public struct CRMClient: Sendable {
    public typealias Transport = @Sendable (URLRequest) async throws -> (Data, URLResponse)
    private let credentials: CRMCredentials
    private let transport: Transport

    public init(credentials: CRMCredentials) {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.httpShouldSetCookies = false
        configuration.httpCookieStorage = nil
        configuration.urlCredentialStorage = nil
        configuration.urlCache = nil
        configuration.timeoutIntervalForRequest = 12
        configuration.timeoutIntervalForResource = 20
        let session = URLSession(configuration: configuration, delegate: NoRedirect(), delegateQueue: nil)
        self.init(credentials: credentials) { request in
            try await session.data(for: request)
        }
    }

    init(credentials: CRMCredentials, transport: @escaping Transport) {
        self.credentials = credentials
        self.transport = transport
    }

    public func status() async throws -> CRMStatus {
        let status: CRMStatus = try await get("/api/mobile/statut")
        guard status.lectureSeule else { throw CRMError.incompatibleResponse }
        return status
    }

    public func listings(platform: Marketplace) async throws -> [CRMListing] {
        struct Feed: Decodable { let annonces: [CRMListing] }
        let query = [URLQueryItem(name: "plateforme", value: platform.rawValue)]
        let feed: Feed = try await get("/api/mobile/annonces", query: query)
        return feed.annonces
    }

    private func get<Value: Decodable>(_ path: String, query: [URLQueryItem] = []) async throws -> Value {
        guard var target = URLComponents(url: credentials.server, resolvingAgainstBaseURL: false) else {
            throw CRMError.invalidServer
        }
        target.path = path
        if !query.isEmpty { target.queryItems = query }
        guard let url = target.url else { throw CRMError.invalidServer }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData)
        request.httpMethod = "GET"
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue("Bearer " + credentials.token, forHTTPHeaderField: "Authorization")
        let result: (Data, URLResponse)
        do {
            result = try await transport(request)
        } catch {
            try Task.checkCancellation()
            throw CRMError.offline
        }
        try Task.checkCancellation()
        guard let response = result.1 as? HTTPURLResponse else { throw CRMError.incompatibleResponse }
        switch response.statusCode {
        case 200: break
        case 401: throw CRMError.unauthorized
        case 403: throw CRMError.forbidden
        case 429: throw CRMError.rateLimited
        default: throw CRMError.incompatibleResponse
        }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        do {
            return try decoder.decode(Value.self, from: result.0)
        } catch {
            throw CRMError.incompatibleResponse
        }
    }
}

final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}
