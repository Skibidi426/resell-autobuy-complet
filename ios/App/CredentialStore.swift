import Foundation
import Security
import ResellClient

enum CredentialStore {
    private static let key: [String: Any] = [
        kSecClass as String: kSecClassGenericPassword,
        kSecAttrService as String: "fr.resell.iphone.crm",
        kSecAttrAccount as String: "association",
    ]

    struct Failure: LocalizedError {
        var errorDescription: String? { "Impossible d’accéder au trousseau de l’iPhone." }
    }

    static func load() throws -> CRMCredentials? {
        var query = key
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess, let data = result as? Data else { throw Failure() }
        return try JSONDecoder().decode(CRMCredentials.self, from: data)
    }

    static func save(_ credentials: CRMCredentials) throws {
        let attributes: [String: Any] = [
            kSecValueData as String: try JSONEncoder().encode(credentials),
            kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
        ]
        let update = SecItemUpdate(key as CFDictionary, attributes as CFDictionary)
        if update == errSecItemNotFound {
            let item = key.merging(attributes) { _, value in value }
            guard SecItemAdd(item as CFDictionary, nil) == errSecSuccess else { throw Failure() }
        } else if update != errSecSuccess {
            throw Failure()
        }
    }

    static func remove() throws {
        let status = SecItemDelete(key as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else { throw Failure() }
    }
}
