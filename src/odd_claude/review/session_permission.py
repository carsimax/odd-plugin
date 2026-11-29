"""Session standing permission (port of upstream `review-session-standing-permission.ts`, whose design this follows). The human grants it by
choosing the session option of the consent question; afterwards `review_start` in THAT session answers consent `granted` itself. No pass limit.

It lives only in memory, on the object a review MCP server owns: Claude Code starts one stdio MCP server per session, so the permission is
revoked at session start (a new server holds nothing) and at shutdown (the process ends) without any stored state. Keyed to the SHA-256 of
the canonical Git common dir: worktrees of one clone share it, other clones do not. `revoke` is the explicit revocation. It bumps a
revocation epoch, and `grant` re-checks the epoch the caller read before the human answered, so a revoke that races a grant wins. An RDD
mode change does not revoke (upstream). Divergence: `/clear` does not restart the MCP server, so it does not revoke (docs/contracts)."""
import hashlib
import threading

from .snapshot import resolve_repository


def repository_identity(cwd: str) -> str:
    """`sha256:<hex>` of the canonical Git common dir; raises when `cwd` is not in a Git repository."""
    return "sha256:" + hashlib.sha256(resolve_repository(cwd)["commonDir"].encode()).hexdigest()


class SessionPermission:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._repos: set[str] = set()
        self._epoch = 0

    def epoch(self) -> int:
        with self._lock:
            return self._epoch

    def grant(self, cwd: str, expected_epoch: int | None = None) -> bool:
        """False (nothing stored) when a revoke happened since `expected_epoch` was read."""
        identity = repository_identity(cwd)
        with self._lock:
            if expected_epoch is not None and expected_epoch != self._epoch:
                return False
            self._repos.add(identity)
            return True

    def has(self, cwd: str) -> bool:
        try:
            identity = repository_identity(cwd)
        except Exception:  # noqa: BLE001 - a permission that cannot be proven is not granted
            return False
        with self._lock:
            return identity in self._repos

    def revoke(self, cwd: str) -> bool:
        """Advances the epoch always; True when this repository held a permission."""
        identity = repository_identity(cwd)
        with self._lock:
            self._epoch += 1
            had = identity in self._repos
            self._repos.discard(identity)
            return had
