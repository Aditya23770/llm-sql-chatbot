"""Domain-level errors. The API layer maps each one to an HTTP status in one place."""


class ChatbotError(Exception):
    """Base class for every error this application raises on purpose."""


class InvalidQuestionError(ChatbotError):
    """The user's question is empty or too long."""


class UnsafeSQLError(ChatbotError):
    """The model produced SQL that is not a single read-only SELECT."""


class SQLGenerationError(ChatbotError):
    """The model returned no usable SQL."""


class LLMUnavailableError(ChatbotError):
    """The inference server could not be reached or returned an error."""


class GuardrailUnavailableError(ChatbotError):
    """The safety and scope check could not run or returned something unreadable. Fails closed."""


class QueryExecutionError(ChatbotError):
    """The database rejected the generated SQL."""


class DatabaseUnavailableError(ChatbotError):
    """The database is not configured or cannot be reached."""


class RateLimitExceededError(ChatbotError):
    """The client sent too many requests."""
