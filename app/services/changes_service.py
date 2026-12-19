"""Changes service for signal change detection."""

import logging

logger = logging.getLogger(__name__)


class ChangesService:
    """Service for signal changes."""

    def __init__(self, changes_repo):
        self.changes_repo = changes_repo

    def get_changes(self, limit: int = 50, offset: int = 0) -> dict:
        """Get paginated changes."""
        changes = self.changes_repo.get_changes(limit, offset)
        total = self.changes_repo.count_changes()
        return {"changes": changes, "total": total, "limit": limit, "offset": offset}
