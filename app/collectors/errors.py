from typing import Any

from app.schemas.job import JobSource


class CollectorError(Exception):
    """Expected source failure with enough context for retry and health reporting."""

    def __init__(
        self,
        *,
        source: JobSource,
        message: str,
        board_token: str | None = None,
        status_code: int | None = None,
        retryable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.source = source
        self.board_token = board_token
        self.status_code = status_code
        self.retryable = retryable
        self.details = details or {}
