from fastapi import Depends, Request
from fastapi.security import APIKeyHeader

from app.container import Container
from app.core.config import Settings
from app.core.exceptions import ChatbotError

_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


class UnauthorizedError(ChatbotError):
    """Missing or wrong API key (only when API_KEY is configured)."""


def get_container(request: Request) -> Container:
    return request.app.state.container


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def client_id(request: Request, settings: Settings = Depends(get_app_settings)) -> str:
    if settings.trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


async def require_api_key(
    api_key: str | None = Depends(_api_key_header), settings: Settings = Depends(get_app_settings)
) -> None:
    if settings.api_key and api_key != settings.api_key:
        raise UnauthorizedError("Invalid or missing API key.")


async def enforce_rate_limit(
    container: Container = Depends(get_container), client: str = Depends(client_id)
) -> None:
    limits = (await container.config_repository.get_runtime_config()).rate_limits
    await container.rate_limiter.hit(client, limits.per_ip_per_minute, limits.per_ip_per_day, limits.global_per_day)
