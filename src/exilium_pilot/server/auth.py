"""LAN security configuration and FastAPI authentication dependencies."""

from __future__ import annotations

import ipaddress
import secrets

from fastapi import HTTPException, Request, WebSocket, status
from pydantic import BaseModel, model_validator


def is_loopback_host(host: str) -> bool:
    """Return True only for localhost or valid loopback IP literals."""
    normalized = host.strip().lower()
    if not normalized:
        return False
    if normalized == "localhost":
        return True
    candidate = (
        normalized[1:-1] if normalized.startswith("[") and normalized.endswith("]") else normalized
    )
    try:
        return ipaddress.ip_address(candidate).is_loopback
    except ValueError:
        return False


def _extract_bearer_token(header: str | None) -> str | None:
    if not header:
        return None
    parts = header.strip().split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1]


def _tokens_match(provided: str, expected: str) -> bool:
    return secrets.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


class ServerSecurityConfig(BaseModel):
    """Resolved bind host, Bearer token, and read-only policy for the HTTP/WS server."""

    host: str = "127.0.0.1"
    api_token: str | None = None
    lan_readonly: bool = False

    @model_validator(mode="after")
    def _reject_unauthenticated_lan_write(self) -> ServerSecurityConfig:
        token = self.api_token.strip() if self.api_token and self.api_token.strip() else None
        if not is_loopback_host(self.host) and not self.lan_readonly and token is None:
            raise ValueError(
                "Non-loopback bind with lan_readonly=False requires api_token; "
                "use ServerSecurityConfig.resolve() to auto-generate one."
            )
        return self

    @property
    def is_loopback(self) -> bool:
        """Return True when bound strictly to a loopback interface."""
        return is_loopback_host(self.host)

    @property
    def auth_required(self) -> bool:
        """Return True when Bearer/query token authentication is enforced."""
        return bool(not self.is_loopback and self.api_token)

    def public_summary(self) -> dict[str, object]:
        """Return non-secret security posture metadata safe for status responses."""
        return {
            "host": self.host,
            "lan_readonly": self.lan_readonly,
            "auth_required": self.auth_required,
        }

    @classmethod
    def resolve(
        cls,
        host: str,
        api_token: str | None = None,
        lan_readonly: bool = False,
    ) -> tuple[ServerSecurityConfig, bool]:
        """Resolve security settings; auto-generate a secret for open non-loopback binds."""
        token = api_token.strip() if api_token and api_token.strip() else None
        generated = False
        if not is_loopback_host(host) and not lan_readonly and token is None:
            # 24 random bytes -> 32 URL-safe base64 characters.
            token = secrets.token_urlsafe(24)
            generated = True
        return (cls(host=host, api_token=token, lan_readonly=lan_readonly), generated)


def _get_security_config(request: Request) -> ServerSecurityConfig:
    sec: ServerSecurityConfig | None = getattr(request.app.state, "security", None)
    if sec is None:
        return ServerSecurityConfig()
    return sec


def verify_read_access(request: Request) -> None:
    """Enforce Bearer token auth on non-loopback reads when a token is active."""
    sec = _get_security_config(request)
    if not sec.auth_required:
        return
    assert sec.api_token is not None
    provided = _extract_bearer_token(request.headers.get("authorization"))
    if provided is None or not _tokens_match(provided, sec.api_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )


def verify_write_access(request: Request) -> None:
    """Enforce read authentication and reject all mutations in LAN read-only mode."""
    verify_read_access(request)
    sec = _get_security_config(request)
    if sec.lan_readonly:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Server is running in LAN read-only mode",
        )


async def verify_ws_access(websocket: WebSocket) -> bool:
    """Validate WebSocket token auth via ``?token=`` or Bearer header; close 1008 on failure."""
    sec: ServerSecurityConfig | None = getattr(websocket.app.state, "security", None)
    if sec is None or not sec.auth_required:
        return True
    assert sec.api_token is not None

    candidate = websocket.query_params.get("token")
    if candidate is None:
        candidate = _extract_bearer_token(websocket.headers.get("authorization"))

    if candidate is not None and _tokens_match(candidate, sec.api_token):
        return True

    await websocket.close(code=1008, reason="Unauthorized")
    return False
