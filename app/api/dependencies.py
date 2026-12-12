from fastapi import Depends, Request
from fastapi.security import APIKeyHeader

from app.container import Container
from app.core.config import Settings
from app.core.exceptions import ChatbotError
from app.domain.entities import RateLimitConfig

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


def effective_limits(settings: Settings, configured: RateLimitConfig) -> RateLimitConfig:
    """Environment variables win over the runtime config, so limits can be changed from the Vercel dashboard."""
    def pick(env_value: int | None, config_value: int) -> int:
        return config_value if env_value is None else env_value

    return RateLimitConfig(
        per_ip_per_minute=pick(settings.rate_limit_per_ip_per_minute, configured.per_ip_per_minute),
        per_ip_per_day=pick(settings.rate_limit_per_ip_per_day, configured.per_ip_per_day),
        global_per_day=pick(settings.rate_limit_global_per_day, configured.global_per_day),
    )


async def enforce_rate_limit(
    container: Container = Depends(get_container), client: str = Depends(client_id),
    settings: Settings = Depends(get_app_settings),
) -> None:
    configured = (await container.config_repository.get_runtime_config()).rate_limits
    limits = effective_limits(settings, configured)
    await container.rate_limiter.hit(client, limits.per_ip_per_minute, limits.per_ip_per_day, limits.global_per_day)
