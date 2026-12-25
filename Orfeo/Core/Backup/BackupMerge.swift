import CryptoKit
import Foundation

/// Merges the server's backup into this device's state, item by item.
///
/// `base` holds one hash per item as both sides had it at the last sync, so "changed here" and "changed there" can be
/// told apart. Without it (first sync, or state saved by an older version) nothing is removed. Chats are never dropped
/// for being absent on one side: only a recorded deletion removes one.
@MainActor
enum BackupMerge {
    static func merge(local: BackupContent, remote: BackupContent, base: [String: String]?, preferRemote: Bool) -> BackupContent {
        var merged = local

        merged.defaults = merge(local.defaults, remote.defaults.filter { BackupSnapshot.isSynced(key: $0.key) },
                                prefix: "d:", base: base, preferRemote: preferRemote, absenceDeletes: true) { mine, _ in mine }

        var theirSecrets = remote.secrets
        // A secret this device cannot open counts as unchanged: the local copy stays.
        for name in remote.undecryptedSecrets.keys { theirSecrets[name] = local.secrets[name] }
        merged.secrets = merge(local.secrets, theirSecrets, prefix: "s:", base: base, preferRemote: preferRemote,
                               absenceDeletes: true) { mine, _ in mine }

        let chats = merge(local.conversations, remote.conversations, prefix: "c:", base: base, preferRemote: preferRemote,
                          absenceDeletes: false) { mine, theirs in
            updatedAt(theirs) > updatedAt(mine) ? theirs : mine
        }
        let deleted = (local.deletedChats ?? [:]).merging(remote.deletedChats ?? [:]) { max($0, $1) }
        // A chat written to after it was deleted elsewhere is newer than the deletion and stays.
        merged.conversations = chats.filter { chat in deleted[chat.key].map { updatedAt(chat.value) > $0 } ?? true }
        merged.deletedChats = deleted.isEmpty ? nil : deleted

        merged.serverAddresses = local.serverAddresses
            + remote.serverAddresses.filter { !local.serverAddresses.contains($0) }
        return merged
    }

    static func hashes(_ content: BackupContent) -> [String: String] {
        var out: [String: String] = [:]
        for (key, value) in content.defaults { out["d:" + key] = hash(value) }
        for (key, value) in content.secrets { out["s:" + key] = hash(value) }
        for (key, value) in content.conversations { out["c:" + key] = hash(value) }
        return out
    }

    /// Fingerprint of the personal part only: downloads are per device kind and address order differs between devices.
    static func personalFingerprint(_ content: BackupContent) -> String {
        var content = content
        content.defaults = content.defaults.filter { BackupSnapshot.isSynced(key: $0.key) }
        content.serverAddresses = content.serverAddresses.sorted()
        content.downloads = [:]
        return content.fingerprint
    }

    private static func merge<Value: Codable & Equatable>(
        _ local: [String: Value], _ remote: [String: Value], prefix: String, base: [String: String]?,
        preferRemote: Bool, absenceDeletes: Bool, conflict: (Value, Value) -> Value
    ) -> [String: Value] {
        var out: [String: Value] = [:]
        for key in Set(local.keys).union(remote.keys) {
            let mine = local[key], theirs = remote[key]
            let result: Value?
            if mine == theirs {
                result = mine
            } else if !absenceDeletes, mine == nil || theirs == nil {
                result = mine ?? theirs
            } else if let base, mine.flatMap({ hash($0) }) == base[prefix + key] {
                result = theirs
            } else if let base, theirs.flatMap({ hash($0) }) == base[prefix + key] {
                result = mine
            } else if let mine, let theirs {
                // Both changed, or no base to tell. Chats go by their own date either way.
                result = base == nil && preferRemote && absenceDeletes ? theirs : conflict(mine, theirs)
            } else {
                result = mine ?? theirs
            }
            out[key] = result
        }
        return out
    }

    private static func hash<Value: Encodable>(_ value: Value) -> String {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        guard let data = try? encoder.encode(value) else { return UUID().uuidString }
        return SHA256.hash(data: data).prefix(12).map { String(format: "%02x", $0) }.joined()
    }

    private struct ChatStamp: Decodable { var updatedAt: Date }

    private static func updatedAt(_ chat: Data) -> Date {
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .iso8601
        return (try? decoder.decode(ChatStamp.self, from: chat))?.updatedAt ?? .distantPast
    }
}
