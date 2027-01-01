import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
import XCTest
@testable import ResellClient

final class CRMClientTests: XCTestCase {
    private let token = String(repeating: "x", count: 40)

    func testCredentialsRejectNonHTTPSAndCredentialsInURL() throws {
        for invalid in ["http://crm.example.test", "https://user:pass@crm.example.test",
                        "https://crm.example.test/path", "https://crm.example.test/?token=info",
                        "https://crm.example.test/#fragment"] {
            XCTAssertThrowsError(try CRMCredentials(server: invalid, token: token))
        }
        XCTAssertThrowsError(try CRMCredentials(server: "https://crm.example.test", token: "short"))
        let valid = try CRMCredentials(server: " https://crm.example.test/ ", token: token)
        XCTAssertEqual(valid.server.absoluteString, "https://crm.example.test")
    }

    func testStatusUsesBearerAndDecodesExistingContract() async throws {
        let credentials = try CRMCredentials(server: "https://crm.example.test", token: token)
        let expected = token
        let client = CRMClient(credentials: credentials) { request in
            XCTAssertEqual(request.httpMethod, "GET")
            XCTAssertNil(request.httpBody)
            XCTAssertEqual(request.url?.absoluteString, "https://crm.example.test/api/mobile/statut")
            XCTAssertEqual(request.value(forHTTPHeaderField: "Authorization"), "Bearer " + expected)
            return Self.response(request, code: 200, json: """
                {"lecture_seule":true,"horodatage":1700000000,
                 "bot":{"actif":true,"parent_actif":null,"arret":false,"pause":false,"dry_run":true},
                 "autocop":{"arme":false,"actions_distantes_autorisees":false},
                 "veille":{"active":true,"heartbeat":1700000000,"redemarrages":2}}
                """)
        }
        let status = try await client.status()
        XCTAssertTrue(status.bot.dryRun)
        XCTAssertNil(status.bot.parentActif)
        XCTAssertEqual(status.veille.redemarrages, 2)
    }

    func testListingRequestAndDirectLinks() async throws {
        let credentials = try CRMCredentials(server: "https://crm.example.test", token: token)
        let client = CRMClient(credentials: credentials) { request in
            XCTAssertEqual(request.httpMethod, "GET")
            XCTAssertEqual(request.url?.absoluteString,
                           "https://crm.example.test/api/mobile/annonces?plateforme=leboncoin")
            return Self.response(request, code: 200, json: """
                {"annonces":[
                 {"id":1,"titre":"Annonce fictive","plateforme":"leboncoin","niche":"iphone","prix":23.50,
                  "url":"https://www.leboncoin.fr/ad/telephones_objets_connectes/1234"},
                 {"id":2,"titre":"Hôte inattendu","plateforme":"leboncoin","niche":"iphone","prix":null,
                  "url":"https://leboncoin.fr.example.test/ad/1234"}]}
                """)
        }
        let listings = try await client.listings(platform: .leboncoin)
        XCTAssertEqual(listings.first?.prix, Decimal(string: "23.50"))
        XCTAssertEqual(listings.first?.listingURL?.host, "www.leboncoin.fr")
        XCTAssertNil(listings.last?.listingURL)
    }

    func testHTTPFailuresAreSeparatedAndDoNotExposeResponseContent() async throws {
        let credentials = try CRMCredentials(server: "https://crm.example.test", token: token)
        let cases: [(Int, CRMError)] = [
            (302, .incompatibleResponse), (401, .unauthorized), (403, .forbidden),
            (429, .rateLimited), (500, .incompatibleResponse),
        ]
        for (code, expected) in cases {
            let client = CRMClient(credentials: credentials) { request in
                Self.response(request, code: code, json: "Détail privé fictif")
            }
            do {
                _ = try await client.status()
                XCTFail("Une erreur HTTP devait être signalée.")
            } catch {
                XCTAssertEqual(error as? CRMError, expected)
                XCTAssertFalse(error.localizedDescription.contains("Détail privé fictif"))
            }
        }
    }

    private static func response(_ request: URLRequest, code: Int, json: String) -> (Data, URLResponse) {
        let response = HTTPURLResponse(url: request.url!, statusCode: code,
                                       httpVersion: "HTTP/1.1", headerFields: nil)!
        return (Data(json.utf8), response)
    }
}
