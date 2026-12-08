"""Pure validation for AI capability and quota inputs."""


def validate_capability_request(
    *,
    bot: str,
    capability: str,
    prompt: str,
    cache_ttl_seconds: int,
    rate_limit: int,
    quota_limit: int | None,
) -> None:
    """Reject incomplete capability requests and invalid reliability limits."""
    if not bot.strip() or not capability.strip() or not prompt.strip():
        raise ValueError("bot, capability and prompt are required")
    if cache_ttl_seconds < 1 or rate_limit < 1:
        raise ValueError("cache TTL and rate limit must be positive")
    if quota_limit is not None and quota_limit < 1:
        raise ValueError("quota_limit must be positive")


def validate_rate_window(*, limit: int, window_seconds: float) -> None:
    if limit < 1 or window_seconds <= 0:
        raise ValueError("limit and window_seconds must be positive")


def validate_quota_record(*, amount: int, limit: int | None) -> None:
    if amount < 0:
        raise ValueError("amount cannot be negative")
    if limit is not None and limit < 1:
        raise ValueError("limit must be positive")


def validate_remaining_limit(limit: int) -> None:
    if limit < 0:
        raise ValueError("limit cannot be negative")
