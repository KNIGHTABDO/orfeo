import Foundation

/// Which Knight chats were deleted on any device, by file name. Travels inside the backup.
enum DeletedChats {
    /// Excluded from the synced defaults by its `backup.` prefix: it has its own field in the backup.
    private static let key = "backup.deletedChats"

    static var all: [String: Date] {
        UserDefaults.standard.dictionary(forKey: key) as? [String: Date] ?? [:]
    }

    static func record(_ conversationIds: some Sequence<String>) {
        var deleted = all
        for id in conversationIds { deleted["\(id).json"] = Date() }
        replace(deleted)
    }

    static func replace(_ deleted: [String: Date]) {
        guard deleted != all else { return }
        UserDefaults.standard.set(deleted, forKey: key)
    }
}
