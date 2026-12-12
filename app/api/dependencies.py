import ipaddress
import logging

from fastapi import Depends, Request
from fastapi.security import APIKeyHeader

from app.container import Container
from app.core.config import Settings
from app.core.exceptions import ChatbotError
from app.domain.entities import RateLimitConfig

_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)
logger = logging.getLogger(__name__)

# Headers that carry the visitor's real IP, most trusted first. Vercel sets x-vercel-forwarded-for and
# x-real-ip itself (a visitor cannot spoof them through Vercel's edge); x-forwarded-for is the generic one.
_CLIENT_IP_HEADERS = ("x-vercel-forwarded-for", "x-real-ip", "x-forwarded-for")


class UnauthorizedError(ChatbotError):
    """Missing or wrong API key (only when API_KEY is configured)."""


def get_container(request: Request) -> Container:
    return request.app.state.container


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def _valid_ip(value: str) -> str | None:
    candidate = value.split(",")[0].strip()
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return None


def resolve_client_ip(request: Request, trust_proxy_headers: bool) -> tuple[str, str]:
    """(ip, where it came from). Only a well-formed IP is accepted, so junk headers can't create buckets."""
    if trust_proxy_headers:
        for header in _CLIENT_IP_HEADERS:
            ip = _valid_ip(request.headers.get(header, ""))
            if ip:
                return ip, header
    host = request.client.host if request.client else ""
    return (_valid_ip(host) or "unknown"), "socket"


def masked_ip(ip: str) -> str:
    """Enough of an IP to tell visitors apart in logs without storing who they are."""
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if address.version == 4:
        a, b, *_ = ip.split(".")
        return f"{a}.{b}.x.x"
    return f"{ipaddress.ip_network(f'{ip}/32', strict=False).network_address}/32"


def client_id(request: Request, settings: Settings = Depends(get_app_settings)) -> str:
    ip, source = resolve_client_ip(request, settings.trust_proxy_headers)
    logger.info("rate limit client: %s from %s", masked_ip(ip), source)
    return ip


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
