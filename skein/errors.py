"""Plain-language messages for the errors a turn can end with."""

from __future__ import annotations

NO_CREDENTIALS = (
    "No Anthropic credentials found. Sign in with `ant auth login` or set ANTHROPIC_API_KEY, "
    "or switch to a free local model with Ollama."
)


def friendly_error(e: BaseException, model: str) -> tuple[str, bool] | None:
    """Return (message, fatal) for errors we know how to explain, else None.

    fatal means retrying is pointless until the user fixes something."""
    import anthropic

    from .billing import LimitReached
    from .ollama import OllamaError

    if isinstance(e, LimitReached):
        return str(e), True
    if isinstance(e, OllamaError):
        return str(e), False
    if isinstance(e, anthropic.AuthenticationError):
        return NO_CREDENTIALS, True
    body = getattr(e, "body", None)
    if isinstance(e, anthropic.APIStatusError) and isinstance(body, dict) and isinstance(body.get("error"), dict) \
            and body["error"].get("type") == "skein_cloud":
        return str(body["error"].get("message") or "Skein Cloud said no."), True
    if isinstance(e, anthropic.PermissionDeniedError):
        return f"Permission denied by the API: {e.message}", False
    if isinstance(e, anthropic.NotFoundError):
        return f"Not found (check the model name '{model}'): {e.message}", False
    if isinstance(e, anthropic.RateLimitError):
        return "Rate limited, even after retries. Wait a bit and try again.", False
    if isinstance(e, anthropic.BadRequestError):
        return f"The API rejected the request: {e.message}", False
    if isinstance(e, anthropic.APIStatusError):
        return f"API error {e.status_code}: {e.message}", False
    if isinstance(e, anthropic.APIConnectionError):
        return "Couldn't reach the Anthropic API. Check your connection.", False
    if isinstance(e, TypeError) and "authentication" in str(e):
        # The SDK raises this before sending when it finds no credentials.
        return NO_CREDENTIALS, True
    return None
