import XCTest
@testable import AppleShellCore

final class KeychainStoreTests: XCTestCase {
    func testInMemoryStoreSaveLoadOverwriteAndDelete() throws {
        let store = InMemoryKeychainStore()
        XCTAssertNil(try store.loadToken(for: "gw-local"))

        try store.saveToken("tok_alpha", for: "gw-local")
        XCTAssertEqual(try store.loadToken(for: "gw-local"), "tok_alpha")

        try store.saveToken("tok_beta", for: "gw-local")
        XCTAssertEqual(try store.loadToken(for: "gw-local"), "tok_beta")

        try store.deleteToken(for: "gw-local")
        XCTAssertNil(try store.loadToken(for: "gw-local"))
    }

    func testInMemoryStoreRejectsEmptyAccountOrToken() {
        let store = InMemoryKeychainStore()
        XCTAssertThrowsError(try store.saveToken("", for: "gw-local")) { err in
            XCTAssertEqual(err as? KeychainStoreError, .invalidInput)
        }
        XCTAssertThrowsError(try store.saveToken("tok", for: "   ")) { err in
            XCTAssertEqual(err as? KeychainStoreError, .invalidInput)
        }
        XCTAssertThrowsError(try store.loadToken(for: "")) { err in
            XCTAssertEqual(err as? KeychainStoreError, .invalidInput)
        }
        XCTAssertThrowsError(try store.deleteToken(for: " ")) { err in
            XCTAssertEqual(err as? KeychainStoreError, .invalidInput)
        }
    }
}
