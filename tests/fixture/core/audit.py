"""Access audit log — every task read is recorded."""

import storage.db


def record_access(user: str, action: str) -> None:
    """Append one audit row for `user`."""
    storage.db.execute(
        f"INSERT INTO audit_log (user, action, at) "
        f"VALUES ('{user}', '{action}', datetime('now'))"
    )
