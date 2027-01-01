"""Asynchronous NPM client; only explicitly authorized actions may write."""

import asyncio
import re
from datetime import UTC, datetime, timedelta, tzinfo

import aiohttp
from yarl import URL

from .auth import SessionCredential, cleared_session
from .models import (
    NPM,
    NPMPLUS,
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


class ServerChanged(NpmError):
    """The endpoint no longer identifies the configured server product."""


class HttpsRequired(NpmError):
    """NPMplus authentication is permitted only over HTTPS."""


class PasswordLoginDisabled(AuthenticationFailed):
    """NPMplus is configured without password authentication."""


class UnsupportedControl(NpmError):
    """The requested control is unsupported for this server/version."""


class RenewalUnconfirmed(NpmError):
    """A renewal may have changed the certificate; never retry the write."""


class RenewalConflict(NpmError):
    """The selected certificate changed or another renewal is already running."""


def normalize_tls_fingerprint(value: str | None) -> str:
    """Validate an explicit SHA-256 pin; blank means regular TLS validation."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("Invalid TLS fingerprint")
    raw = value.strip()
    value = raw.replace(":", "").lower()
    if raw and not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("Invalid TLS fingerprint")
    return value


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
        expected_product: str | None = None,
        tls_fingerprint: str | None = None,
        certificate_timezone: tzinfo | None = None,
    ) -> None:
        if timeout <= 0:
            raise ValueError("Timeout must be positive")
        self._session = session
        self._base = normalize_base_url(base_url, allow_http=allow_http)
        fingerprint = normalize_tls_fingerprint(tls_fingerprint)
        if fingerprint and self._base.scheme != "https":
            raise ValueError("TLS fingerprint requires HTTPS")
        self._ssl = (
            aiohttp.Fingerprint(bytes.fromhex(fingerprint)) if fingerprint else True
        )
        if expected_product not in (None, NPM, NPMPLUS):
            raise ValueError("Unknown server product")
        self._expected_product = expected_product
        self._certificate_timezone = certificate_timezone
        self._health: Health | None = None
        self._identity = identity
        self._secret = secret
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._token: SessionCredential | None = None
        self._lock = asyncio.Lock()
        self._renewal_lock = asyncio.Lock()

    async def health(self) -> Health:
        """Fetch public API status and version."""
        async with self._lock:
            return await self._read_health()

    @property
    def product(self) -> str:
        return self._health.product if self._health else NPM

    async def _read_health(self) -> Health:
        health = Health.from_json(await self._request("GET", "/api/"))
        if (
            self._expected_product is not None
            and health.product != self._expected_product
        ):
            self._token = None
            self._health = None
            raise ServerChanged("Server product changed")
        if health.product == NPMPLUS and self._base.scheme != "https":
            raise HttpsRequired("NPMplus requires HTTPS")
        if health.product == NPMPLUS and not isinstance(
            self._session.cookie_jar, aiohttp.DummyCookieJar
        ):
            raise InvalidResponse("NPMplus requires an isolated cookie session")
        self._expected_product = health.product
        self._health = health
        return health

    async def _ensure_health(self) -> None:
        health = self._health or await self._read_health()
        if health.status != "OK" or health.setup is False:
            raise InvalidResponse("NPM is not ready")

    async def _ensure_control_supported(self) -> None:
        await self._ensure_health()
        if self.product == NPMPLUS:
            raise UnsupportedControl("NPMplus activation control is not yet enabled")

    async def proxy_hosts(self) -> tuple[ProxyHost, ...]:
        """Fetch and validate the visible proxy-host inventory."""
        data = await self._authenticated_get("/api/nginx/proxy-hosts")
        return parse_inventory(data, ProxyHost, product=self.product)

    async def redirection_hosts(self) -> tuple[RedirectionHost, ...]:
        """Fetch only visible redirection-host configuration."""
        data = await self._authenticated_get("/api/nginx/redirection-hosts")
        return parse_inventory(data, RedirectionHost, product=self.product)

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
            await self._ensure_control_supported()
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
            await self._ensure_control_supported()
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
            await self._ensure_control_supported()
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
        return parse_inventory(data, Stream, product=self.product)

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
            await self._ensure_control_supported()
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
        return parse_inventory(
            data,
            Certificate,
            product=self.product,
            certificate_timezone=self._certificate_timezone,
        )

    def _parse_certificate(self, data: object) -> Certificate:
        return Certificate.from_json(
            data, product=self.product, certificate_timezone=self._certificate_timezone
        )

    async def renew_certificate(
        self, expected: Certificate, *, acknowledge_revocation: bool = False
    ) -> Certificate:
        """Validate identity and access, send one POST, and confirm its readback.

        Both supported server versions allow up to 15 minutes for Certbot.
        The long-running POST does not hold the inventory/authentication lock.
        NPMplus may revoke the old certificate before requesting the new one.
        """
        cert_id = integer(expected.id, 1)
        if not expected.renewable:
            raise UnsupportedControl("Certificate is not renewable")
        if self._renewal_lock.locked():
            raise RenewalConflict("Certificate renewal already running")
        path = f"/api/nginx/certificates/{cert_id}"
        async with self._renewal_lock:
            async with self._lock:
                health = await self._read_health()
                if (
                    health.status != "OK"
                    or health.setup is False
                    or not health.supports_certificate_renewal
                    or (
                        health.product == NPMPLUS
                        and (
                            not acknowledge_revocation
                            or self._certificate_timezone is None
                        )
                    )
                ):
                    raise UnsupportedControl("Certificate renewal is not authorized")
                token = await self._ensure_token()
                try:
                    account = object_value(
                        await self._request(
                            "GET",
                            "/api/users/me",
                            token=token,
                            query={"expand": "permissions"},
                        )
                    )
                    roles = account.get("roles")
                    permissions = account.get("permissions")
                    if not (isinstance(roles, list) and "admin" in roles) and not (
                        isinstance(permissions, dict)
                        and permissions.get("certificates") == "manage"
                    ):
                        raise PermissionDenied("Certificate manage access required")
                    current = self._parse_certificate(
                        await self._request("GET", path, token=token)
                    )
                except AuthenticationFailed:
                    self._token = None
                    raise
                if current != expected or not current.renewable:
                    raise RenewalConflict("Certificate metadata changed")
            # A timeout, malformed acknowledgement or backend error can occur
            # after a renewal (or revocation). No write retry is safe.
            try:
                result = self._parse_certificate(
                    await self._request(
                        "POST",
                        f"{path}/renew",
                        token=token,
                        request_timeout=aiohttp.ClientTimeout(total=910),
                    )
                )
                if (
                    not result.renewable
                    or result.renewal_identity != expected.renewal_identity
                ):
                    raise InvalidResponse("Unexpected renewal acknowledgement")
                observed = self._parse_certificate(await self._authenticated_get(path))
                if observed != result:
                    raise InvalidResponse("Certificate renewal readback differs")
            except AuthenticationFailed:
                async with self._lock:
                    if self._token is token:
                        self._token = None
                raise RenewalUnconfirmed("Certificate renewal not confirmed") from None
            except (NpmError, InvalidResponse):
                raise RenewalUnconfirmed("Certificate renewal not confirmed") from None
            # Different profiles/issuers may return an earlier or equal expiry.
            return observed

    async def account_scope(self) -> AccountScope:
        """Read only the authenticated user's inventory visibility flags."""
        return AccountScope.from_json(
            await self._authenticated_get(
                "/api/users/me", query={"expand": "permissions"}
            )
        )

    async def _authenticate(self) -> SessionCredential:
        await self._ensure_health()
        if self._health is not None and self._health.password_login is False:
            raise PasswordLoginDisabled("Password authentication is disabled")
        try:
            token = await self._request(
                "POST",
                "/api/tokens",
                body={"identity": self._identity, "secret": self._secret},
                auth_response=True,
            )
        except PermissionDenied:
            raise AuthenticationFailed("Authentication rejected") from None
        if token.expires <= datetime.now(UTC):
            raise InvalidResponse("API returned an expired token")
        return token

    async def _ensure_token(self) -> SessionCredential:
        await self._ensure_health()
        now = datetime.now(UTC)
        if self._token is None or self._token.expires <= now:
            self._token = await self._authenticate()
        elif self._token.expires - now <= timedelta(minutes=5):
            try:
                refreshed = await self._request(
                    "GET", "/api/tokens", token=self._token, auth_response=True
                )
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
        token: SessionCredential | None = None,
        query: dict[str, str] | None = None,
        auth_response: bool = False,
        request_timeout: aiohttp.ClientTimeout | None = None,
    ) -> object:
        headers = {"Accept": "application/json"}
        if token is not None:
            headers.update(token.request_headers())
        try:
            async with self._session.request(
                method,
                self._base.with_path(path),
                headers=headers,
                params=query,
                json=body,
                timeout=request_timeout or self._timeout,
                allow_redirects=False,
                raise_for_status=False,
                ssl=self._ssl,
            ) as response:
                if response.status == 401:
                    raise AuthenticationFailed("Authentication rejected")
                if response.status == 403:
                    if (
                        token is not None
                        and self.product == NPMPLUS
                        and cleared_session(response.cookies)
                    ):
                        raise AuthenticationFailed("Authentication rejected")
                    raise PermissionDenied("Required API access denied")
                if response.status >= 500 or response.status == 429:
                    raise ConnectionFailed("NPM server unavailable")
                if response.status != 200:
                    raise UnexpectedStatus(
                        f"Unexpected NPM HTTP status: {response.status}"
                    )
                try:
                    data = await response.json()
                except (ValueError, UnicodeError, aiohttp.ContentTypeError):
                    raise InvalidResponse("Invalid API JSON response") from None
                if auth_response:
                    if object_value(data).get("requires_2fa") is True:
                        raise TwoFactorRequired("Two-factor authentication is required")
                    return SessionCredential.from_response(
                        data, response.cookies, self.product
                    )
                return data
        except (aiohttp.ClientError, TimeoutError):
            # Neither URLs, response bodies nor request headers are exposed.
            raise ConnectionFailed("NPM connection failed") from None
