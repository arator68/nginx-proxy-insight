"""Asynchronous NPM client; only explicit maintenance may change activation."""

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import aiohttp
from yarl import URL

from .models import (
    AccountScope,
    Certificate,
    DeadHost,
    DeadHostControl,
    Health,
    InvalidResponse,
    ProxyHost,
    ProxyHostControl,
    RedirectionHost,
    RedirectionHostControl,
    Stream,
    StreamControl,
    integer,
    object_value,
    parse_inventory,
    string,
    timestamp,
)


class NpmError(Exception):
    """A safe, non-sensitive API error."""


class ConnectionFailed(NpmError):
    """Connection or server failure."""


class AuthenticationFailed(NpmError):
    """Credentials or bearer token rejected."""


class PermissionDenied(NpmError):
    """The account lacks the required API permission."""


class TwoFactorRequired(AuthenticationFailed):
    """The account requires a two-factor flow not implemented in this phase."""


class UnexpectedStatus(NpmError):
    """An unexpected HTTP response status."""


@dataclass(frozen=True, slots=True)
class _Token:
    value: str = field(repr=False)
    expires: datetime

    @classmethod
    def from_json(cls, payload: object) -> "_Token":
        data = object_value(payload)
        if data.get("requires_2fa") is True:
            raise TwoFactorRequired("Two-factor authentication is required")
        return cls(string(data.get("token")), timestamp(data.get("expires")))


def normalize_base_url(value: str, *, allow_http: bool = False) -> URL:
    """Require a server origin; prohibit embedded credentials and URL extras."""
    try:
        url = URL(value.strip())
        if (
            url.scheme not in ("http", "https")
            or not url.host
            or url.user is not None
            or url.password is not None
            or url.path not in ("", "/")
            or url.query_string
            or url.fragment
            or url.explicit_port == 0
            or (url.scheme == "http" and not allow_http)
        ):
            raise ValueError
        # Access the port to validate its range even on malformed input.
        if url.port is None or not 1 <= url.port <= 65535:
            raise ValueError
        return url.origin()
    except (TypeError, ValueError):
        raise ValueError(
            "Use an HTTPS server origin without credentials, path, query or fragment. "
            "HTTP requires explicit opt-in."
        ) from None


class NpmApi:
    """Use a caller-owned aiohttp session with bounded, serialized API requests."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        base_url: str,
        identity: str,
        secret: str,
        *,
        allow_http: bool = False,
        timeout: float = 15,
    ) -> None:
        if timeout <= 0:
            raise ValueError("Timeout must be positive")
        self._session = session
        self._base = normalize_base_url(base_url, allow_http=allow_http)
        self._identity = identity
        self._secret = secret
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._token: _Token | None = None
        self._lock = asyncio.Lock()

    async def health(self) -> Health:
        """Fetch public API status and version."""
        async with self._lock:
            return Health.from_json(await self._request("GET", "/api/"))

    async def proxy_hosts(self) -> tuple[ProxyHost, ...]:
        """Fetch and validate the visible proxy-host inventory."""
        data = await self._authenticated_get("/api/nginx/proxy-hosts")
        return parse_inventory(data, ProxyHost)

    async def redirection_hosts(self) -> tuple[RedirectionHost, ...]:
        """Fetch only visible redirection-host configuration."""
        data = await self._authenticated_get("/api/nginx/redirection-hosts")
        return parse_inventory(data, RedirectionHost)

    async def proxy_host_control(self, host_id: int) -> ProxyHostControl:
        """Read the exact target and its revision immediately before a control."""
        host_id = integer(host_id, 1)
        result = ProxyHostControl.from_json(
            await self._authenticated_get(f"/api/nginx/proxy-hosts/{host_id}")
        )
        if result.host.id != host_id:
            raise InvalidResponse("Unexpected proxy host identity")
        return result

    async def set_proxy_enabled(self, host_id: int, enabled: bool) -> None:
        """Issue exactly one explicit activation action; never retry a write."""
        host_id = integer(host_id, 1)
        if type(enabled) is not bool:
            raise ValueError("Invalid activation state")
        action = "enable" if enabled else "disable"
        async with self._lock:
            token = await self._ensure_token()
            try:
                result = await self._request(
                    "POST", f"/api/nginx/proxy-hosts/{host_id}/{action}", token=token
                )
            except AuthenticationFailed:
                self._token = None
                raise
            if result is not True:
                raise InvalidResponse("NPM activation was not acknowledged")

    async def redirection_host_control(self, host_id: int) -> RedirectionHostControl:
        """Read exact redirection identity and revision before explicit controls."""
        host_id = integer(host_id, 1)
        result = RedirectionHostControl.from_json(
            await self._authenticated_get(f"/api/nginx/redirection-hosts/{host_id}")
        )
        if result.host.id != host_id:
            raise InvalidResponse("Unexpected redirection host identity")
        return result

    async def set_redirection_enabled(self, host_id: int, enabled: bool) -> None:
        """Invoke the native activation endpoint exactly once, with no write retry."""
        host_id = integer(host_id, 1)
        if type(enabled) is not bool:
            raise ValueError("Invalid activation state")
        action = "enable" if enabled else "disable"
        async with self._lock:
            token = await self._ensure_token()
            try:
                result = await self._request(
                    "POST",
                    f"/api/nginx/redirection-hosts/{host_id}/{action}",
                    token=token,
                )
            except AuthenticationFailed:
                self._token = None
                raise
            if result is not True:
                raise InvalidResponse("NPM activation was not acknowledged")

    async def dead_hosts(self) -> tuple[DeadHost, ...]:
        """Fetch independently visible NPM 404 hosts."""
        return parse_inventory(
            await self._authenticated_get("/api/nginx/dead-hosts"), DeadHost
        )

    async def dead_host_control(self, host_id: int) -> DeadHostControl:
        """Read exact 404 host identity and revision before explicit controls."""
        host_id = integer(host_id, 1)
        result = DeadHostControl.from_json(
            await self._authenticated_get(f"/api/nginx/dead-hosts/{host_id}")
        )
        if result.host.id != host_id:
            raise InvalidResponse("Unexpected 404 host identity")
        return result

    async def set_dead_host_enabled(self, host_id: int, enabled: bool) -> None:
        """Invoke the native activation endpoint exactly once, with no write retry."""
        host_id = integer(host_id, 1)
        if type(enabled) is not bool:
            raise ValueError("Invalid activation state")
        action = "enable" if enabled else "disable"
        async with self._lock:
            token = await self._ensure_token()
            try:
                result = await self._request(
                    "POST",
                    f"/api/nginx/dead-hosts/{host_id}/{action}",
                    token=token,
                )
            except AuthenticationFailed:
                self._token = None
                raise
            if result is not True:
                raise InvalidResponse("NPM activation was not acknowledged")

    async def streams(self) -> tuple[Stream, ...]:
        """Fetch the independently visible stream inventory."""
        data = await self._authenticated_get("/api/nginx/streams")
        return parse_inventory(data, Stream)

    async def stream_control(self, host_id: int) -> StreamControl:
        """Read exact configuration before any coupled activation."""
        host_id = integer(host_id, 1)
        result = StreamControl.from_json(
            await self._authenticated_get(f"/api/nginx/streams/{host_id}")
        )
        if result.host.id != host_id:
            raise InvalidResponse("Unexpected stream identity")
        return result

    async def set_stream_enabled(self, host_id: int, enabled: bool) -> None:
        """Native activation, with no automatic retry of a write."""
        host_id = integer(host_id, 1)
        if type(enabled) is not bool:
            raise ValueError("Invalid activation state")
        action = "enable" if enabled else "disable"
        async with self._lock:
            token = await self._ensure_token()
            try:
                result = await self._request(
                    "POST", f"/api/nginx/streams/{host_id}/{action}", token=token
                )
            except AuthenticationFailed:
                self._token = None
                raise
            if result is not True:
                raise InvalidResponse("NPM activation was not acknowledged")

    async def certificates(self) -> tuple[Certificate, ...]:
        """Fetch certificate metadata; do not retain raw certificate secrets."""
        data = await self._authenticated_get("/api/nginx/certificates")
        return parse_inventory(data, Certificate)

    async def account_scope(self) -> AccountScope:
        """Read only the authenticated user's inventory visibility flags."""
        return AccountScope.from_json(
            await self._authenticated_get(
                "/api/users/me", query={"expand": "permissions"}
            )
        )

    async def _authenticate(self) -> _Token:
        try:
            data = await self._request(
                "POST",
                "/api/tokens",
                body={"identity": self._identity, "secret": self._secret},
            )
        except PermissionDenied:
            raise AuthenticationFailed("Authentication rejected") from None
        token = _Token.from_json(data)
        if token.expires <= datetime.now(UTC):
            raise InvalidResponse("API returned an expired token")
        return token

    async def _ensure_token(self) -> _Token:
        now = datetime.now(UTC)
        if self._token is None or self._token.expires <= now:
            self._token = await self._authenticate()
        elif self._token.expires - now <= timedelta(minutes=5):
            try:
                payload = await self._request("GET", "/api/tokens", token=self._token)
                refreshed = _Token.from_json(payload)
                if refreshed.expires <= now:
                    raise InvalidResponse("API returned an expired token")
                self._token = refreshed
            except AuthenticationFailed:
                self._token = await self._authenticate()
        return self._token

    async def _authenticated_get(
        self, path: str, *, query: dict[str, str] | None = None
    ) -> object:
        async with self._lock:
            token = await self._ensure_token()
            try:
                return await self._request("GET", path, token=token, query=query)
            except AuthenticationFailed:
                # A revoked or expired bearer token gets exactly one retry.
                self._token = None
                token = await self._ensure_token()
                try:
                    return await self._request("GET", path, token=token, query=query)
                except AuthenticationFailed:
                    self._token = None
                    raise

    async def _request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, str] | None = None,
        token: _Token | None = None,
        query: dict[str, str] | None = None,
    ) -> object:
        headers = {"Accept": "application/json"}
        if token is not None:
            headers["Authorization"] = f"Bearer {token.value}"
        try:
            async with self._session.request(
                method,
                self._base.with_path(path),
                headers=headers,
                params=query,
                json=body,
                timeout=self._timeout,
                allow_redirects=False,
                raise_for_status=False,
                ssl=True,
            ) as response:
                if response.status == 401:
                    raise AuthenticationFailed("Authentication rejected")
                if response.status == 403:
                    raise PermissionDenied("Required API access denied")
                if response.status >= 500 or response.status == 429:
                    raise ConnectionFailed("NPM server unavailable")
                if response.status != 200:
                    raise UnexpectedStatus(
                        f"Unexpected NPM HTTP status: {response.status}"
                    )
                try:
                    return await response.json()
                except (ValueError, UnicodeError, aiohttp.ContentTypeError):
                    raise InvalidResponse("Invalid API JSON response") from None
        except (aiohttp.ClientError, TimeoutError):
            # Neither URLs, response bodies nor request headers are exposed.
            raise ConnectionFailed("NPM connection failed") from None
