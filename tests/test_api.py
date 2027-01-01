"""Mock HTTP tests exercising real request and response behavior."""

import asyncio
import ssl
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from aiohttp import ClientSession, DummyCookieJar, web
from aiohttp.test_utils import TestServer
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from custom_components.nginx_proxy_insight.api import (
    AuthenticationFailed,
    ConnectionFailed,
    HttpsRequired,
    NpmApi,
    PasswordLoginDisabled,
    PermissionDenied,
    RenewalConflict,
    RenewalUnconfirmed,
    ServerChanged,
    TwoFactorRequired,
    UnexpectedStatus,
    UnsupportedControl,
    normalize_base_url,
    normalize_tls_fingerprint,
)
from custom_components.nginx_proxy_insight.auth import SESSION_COOKIE
from custom_components.nginx_proxy_insight.models import (
    NPM,
    NPMPLUS,
    Certificate,
    InvalidResponse,
)


class TestUrls(unittest.TestCase):
    def test_https_is_default(self):
        self.assertEqual(
            str(normalize_base_url("https://example.test/")),
            "https://example.test",
        )

    def test_http_requires_explicit_opt_in(self):
        with self.assertRaises(ValueError):
            normalize_base_url("http://example.test:81")
        self.assertEqual(
            str(normalize_base_url("http://example.test:81", allow_http=True)),
            "http://example.test:81",
        )

    def test_reject_unsafe_server_origins(self):
        for value in (
            "ftp://example.test",
            "https://user:secret@example.test",
            "https://example.test/some/path",
            "https://example.test/?q=secret",
            "https://example.test/#other",
            "https://example.test:65536",
            "https://example.test:0",
            "https://",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_base_url(value)


class TestApi(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = []
        # Ephemeral mock credentials, never real or committed secrets.
        self.test_password = token_urlsafe(24)
        self.challenge_token = token_urlsafe(24)
        self.metadata_secret = token_urlsafe(24)
        self.login_count = 0
        self.login_status = 200
        self.login_challenge = False
        self.token_minutes = 60
        self.host_status = 200
        self.host_payload = [{"id": 4, "enabled": True}]
        self.host_redirect = False
        self.certificate_status = 200
        self.certificate_permission = "hidden"
        self.renew_status = 200
        self.renew_payload = {
            "id": 4,
            "nice_name": "Test Certbot certificate",
            "domain_names": ["cert.example.test"],
            "provider": "letsencrypt",
            "expires_on": "2030-04-01 03:00:00",
        }
        self.renew_ack = None
        self.renew_wait = None
        self.renew_started = asyncio.Event()
        self.version = {"major": 2, "minor": 17, "revision": 1}
        self.redirection_status = 200
        self.redirection_payload = [{"id": 4, "forward_http_code": 301}]
        self.reject_tokens = set()
        self.reject_every_token = False
        self.host_delay = 0
        self.control_status = 200
        self.control_ack = True
        self.control_payload = {
            "id": 4,
            "enabled": True,
            "created_on": "2026-01-01 10:00:00",
            "modified_on": "2026-01-01 10:00:00",
            "domain_names": ["host.example.test"],
            "forward_host": "upstream.example.test",
            "forward_port": 80,
            "forward_scheme": "http",
            "certificate_id": 0,
        }
        self.redirect_control_payload = {
            "id": 4,
            "enabled": True,
            "created_on": "2026-01-01 10:00:00",
            "modified_on": "2026-01-01 10:00:00",
            "owner_user_id": 1,
            "domain_names": ["redirect.example.test"],
            "forward_domain_name": "destination.example.test",
            "forward_http_code": 301,
            "forward_scheme": "http",
            "preserve_path": True,
            "certificate_id": 0,
            "ssl_forced": False,
            "hsts_enabled": False,
            "hsts_subdomains": False,
            "http2_support": False,
            "block_exploits": False,
            "advanced_config": "",
        }
        self.stream_payload = [
            {"id": 4, "incoming_port": 12004, "tcp_forwarding": True}
        ]
        self.stream_status = 200
        self.stream_control_payload = {
            "id": 4,
            "owner_user_id": 1,
            "created_on": "2026-01-01 10:00:00",
            "modified_on": "2026-01-01 10:00:00",
            "incoming_port": 12004,
            "forwarding_host": "upstream.example.test",
            "forwarding_port": 8080,
            "tcp_forwarding": True,
            "udp_forwarding": False,
            "enabled": True,
            "certificate_id": 0,
        }
        self.dead_host_payload = [{"id": 4, "domain_names": ["404.example.test"]}]
        self.dead_host_status = 200
        self.dead_host_control_payload = {
            "id": 4,
            "owner_user_id": 1,
            "created_on": "2026-01-01 10:00:00",
            "modified_on": "2026-01-01 10:00:00",
            "domain_names": ["404.example.test"],
            "enabled": True,
            "certificate_id": 0,
            "ssl_forced": False,
            "hsts_enabled": False,
            "hsts_subdomains": False,
            "http2_support": False,
            "advanced_config": "",
        }
        app = web.Application()
        app.router.add_get("/api/", self._health)
        app.router.add_post("/api/tokens", self._login)
        app.router.add_get("/api/tokens", self._refresh)
        app.router.add_get("/api/nginx/proxy-hosts", self._hosts)
        app.router.add_get("/api/nginx/redirection-hosts", self._redirections)
        app.router.add_get("/api/nginx/dead-hosts", self._dead_hosts)
        app.router.add_get("/api/nginx/dead-hosts/4", self._control_read)
        app.router.add_post("/api/nginx/dead-hosts/4/{action}", self._control_write)
        app.router.add_get("/api/nginx/streams", self._streams)
        app.router.add_get("/api/nginx/streams/4", self._control_read)
        app.router.add_post("/api/nginx/streams/4/{action}", self._control_write)
        app.router.add_get("/api/nginx/proxy-hosts/4", self._control_read)
        app.router.add_get("/api/nginx/redirection-hosts/4", self._control_read)
        app.router.add_post("/api/nginx/proxy-hosts/4/{action}", self._control_write)
        app.router.add_post(
            "/api/nginx/redirection-hosts/4/{action}", self._control_write
        )
        app.router.add_get("/api/nginx/certificates", self._certificates)
        app.router.add_get("/api/nginx/certificates/4", self._certificate_read)
        app.router.add_post("/api/nginx/certificates/4/renew", self._certificate_renew)
        app.router.add_get("/api/users/me", self._account_scope)
        self.server = TestServer(app)
        await self.server.start_server()
        self.addAsyncCleanup(self.server.close)
        self.session = ClientSession()
        self.addAsyncCleanup(self.session.close)
        self.client = self._client()
        await self.client.health()
        self.calls.clear()

    def _client(self, timeout=1):
        return NpmApi(
            self.session,
            str(self.server.make_url("/")),
            "reader@example.test",
            self.test_password,
            allow_http=True,
            timeout=timeout,
        )

    def _record(self, request):
        self.calls.append(
            (request.method, request.path, request.headers.get("Authorization"))
        )

    def _token_response(self, value, minutes):
        return web.json_response(
            {
                "token": value,
                "expires": (datetime.now(UTC) + timedelta(minutes=minutes)).isoformat(),
            }
        )

    async def _health(self, request):
        self._record(request)
        return web.json_response(
            {
                "status": "OK",
                "setup": True,
                "version": self.version,
            }
        )

    async def _login(self, request):
        self._record(request)
        self.login_count += 1
        self.assertEqual(
            await request.json(),
            {"identity": "reader@example.test", "secret": self.test_password},
        )
        if self.login_status != 200:
            return web.Response(status=self.login_status, text="sensitive body")
        if self.login_challenge:
            return web.json_response(
                {"requires_2fa": True, "challenge_token": self.challenge_token}
            )
        return self._token_response(f"token-{self.login_count}", self.token_minutes)

    async def _refresh(self, request):
        self._record(request)
        return self._token_response("refreshed", 60)

    async def _hosts(self, request):
        self._record(request)
        if self.host_redirect:
            raise web.HTTPFound("/api/")
        if self.host_delay:
            await asyncio.sleep(self.host_delay)
        auth = request.headers.get("Authorization")
        if self.reject_every_token or auth in self.reject_tokens:
            return web.Response(status=401)
        if self.host_status != 200:
            return web.Response(status=self.host_status, text="sensitive body")
        return web.json_response(self.host_payload)

    async def _redirections(self, request):
        self._record(request)
        if self.redirection_status != 200:
            return web.Response(status=self.redirection_status)
        return web.json_response(self.redirection_payload)

    async def _dead_hosts(self, request):
        self._record(request)
        if self.dead_host_status != 200:
            return web.Response(status=self.dead_host_status)
        return web.json_response(self.dead_host_payload)

    async def test_dead_host_read_and_control_are_type_scoped(self):
        self.assertEqual(
            (await self.client.dead_hosts())[0].domain_names, ("404.example.test",)
        )
        self.dead_host_payload = []
        self.assertEqual(await self.client.dead_hosts(), ())
        self.dead_host_status = 403
        with self.assertRaises(PermissionDenied):
            await self.client.dead_hosts()
        self.assertEqual((await self.client.proxy_hosts())[0].id, 4)
        before = await self.client.dead_host_control(4)
        await self.client.set_dead_host_enabled(4, False)
        after = await self.client.dead_host_control(4)
        self.assertFalse(after.host.enabled)
        self.assertEqual(before.identity, after.identity)
        self.assertTrue(self.control_payload["enabled"])
        self.assertTrue(self.redirect_control_payload["enabled"])
        self.assertTrue(self.stream_control_payload["enabled"])
        await self.client.set_dead_host_enabled(4, True)
        self.control_ack = False
        with self.assertRaises(InvalidResponse):
            await self.client.set_dead_host_enabled(4, False)
        self.control_status = 401
        with self.assertRaises(AuthenticationFailed):
            await self.client.set_dead_host_enabled(4, False)
        self.assertEqual(
            [
                path
                for method, path, _ in self.calls
                if method == "POST" and "/dead-hosts/" in path
            ],
            [
                "/api/nginx/dead-hosts/4/disable",
                "/api/nginx/dead-hosts/4/enable",
                "/api/nginx/dead-hosts/4/disable",
                "/api/nginx/dead-hosts/4/disable",
            ],
        )
        self.dead_host_control_payload["id"] = 5
        with self.assertRaises(InvalidResponse):
            await self.client.dead_host_control(4)

    async def _streams(self, request):
        self._record(request)
        if self.stream_status != 200:
            return web.Response(status=self.stream_status)
        return web.json_response(self.stream_payload)

    async def test_stream_read_and_control_are_type_scoped(self):
        self.assertEqual((await self.client.streams())[0].incoming_port, 12004)
        self.stream_status = 403
        with self.assertRaises(PermissionDenied):
            await self.client.streams()
        self.assertEqual((await self.client.proxy_hosts())[0].id, 4)
        before = await self.client.stream_control(4)
        await self.client.set_stream_enabled(4, False)
        disabled = await self.client.stream_control(4)
        self.assertFalse(disabled.host.enabled)
        self.assertEqual(before.identity, disabled.identity)
        self.assertTrue(self.control_payload["enabled"])
        self.assertTrue(self.redirect_control_payload["enabled"])
        await self.client.set_stream_enabled(4, True)
        self.control_status = 401
        with self.assertRaises(AuthenticationFailed):
            await self.client.set_stream_enabled(4, False)
        self.assertEqual(
            [
                path
                for method, path, _ in self.calls
                if method == "POST" and "/streams/" in path
            ],
            [
                "/api/nginx/streams/4/disable",
                "/api/nginx/streams/4/enable",
                "/api/nginx/streams/4/disable",
            ],
        )

    async def test_redirection_inventory_read_only(self):
        records = await self.client.redirection_hosts()
        self.assertEqual(records[0].forward_http_code, 301)
        self.assertEqual(
            self.calls[-1], ("GET", "/api/nginx/redirection-hosts", "Bearer token-1")
        )
        self.redirection_payload = []
        self.assertEqual(await self.client.redirection_hosts(), ())
        self.redirection_status = 403
        with self.assertRaises(PermissionDenied):
            await self.client.redirection_hosts()
        self.assertEqual((await self.client.proxy_hosts())[0].id, 4)

    async def _control_read(self, request):
        self._record(request)
        payload = (
            self.dead_host_control_payload
            if "/dead-hosts/" in request.path
            else (
                self.stream_control_payload
                if "/streams/" in request.path
                else (
                    self.redirect_control_payload
                    if "/redirection-hosts/" in request.path
                    else self.control_payload
                )
            )
        )
        return web.json_response(payload)

    async def _control_write(self, request):
        self._record(request)
        self.assertEqual(await request.read(), b"")
        if self.control_status != 200:
            return web.Response(status=self.control_status)
        payload = (
            self.dead_host_control_payload
            if "/dead-hosts/" in request.path
            else (
                self.stream_control_payload
                if "/streams/" in request.path
                else (
                    self.redirect_control_payload
                    if "/redirection-hosts/" in request.path
                    else self.control_payload
                )
            )
        )
        payload["enabled"] = request.match_info["action"] == "enable"
        return web.json_response(self.control_ack)

    async def test_redirection_activation_endpoints_are_type_scoped(self):
        before = await self.client.redirection_host_control(4)
        await self.client.set_redirection_enabled(4, False)
        disabled = await self.client.redirection_host_control(4)
        self.assertFalse(disabled.host.enabled)
        self.assertEqual(disabled.identity, before.identity)
        self.assertTrue(self.control_payload["enabled"])
        await self.client.set_redirection_enabled(4, True)
        self.assertTrue((await self.client.redirection_host_control(4)).host.enabled)
        self.assertEqual(
            [path for method, path, _ in self.calls if method == "POST"],
            [
                "/api/tokens",
                "/api/nginx/redirection-hosts/4/disable",
                "/api/nginx/redirection-hosts/4/enable",
            ],
        )

    async def test_redirection_control_rejects_bad_ack_identity_and_auth(self):
        self.redirect_control_payload["id"] = 5
        with self.assertRaises(InvalidResponse):
            await self.client.redirection_host_control(4)
        self.redirect_control_payload["id"] = 4
        self.control_ack = {"success": True}
        with self.assertRaises(InvalidResponse):
            await self.client.set_redirection_enabled(4, False)
        self.control_status = 401
        with self.assertRaises(AuthenticationFailed):
            await self.client.set_redirection_enabled(4, True)
        self.assertEqual(sum(path.endswith("/enable") for _, path, _ in self.calls), 1)

    async def test_native_activation_endpoints_and_readback(self):
        before = await self.client.proxy_host_control(4)
        self.assertTrue(before.host.enabled)
        await self.client.set_proxy_enabled(4, False)
        after = await self.client.proxy_host_control(4)
        self.assertFalse(after.host.enabled)
        self.assertEqual(before.identity, after.identity)
        await self.client.set_proxy_enabled(4, True)
        self.assertTrue((await self.client.proxy_host_control(4)).host.enabled)
        self.assertEqual(
            [path for method, path, _ in self.calls if method == "POST"],
            [
                "/api/tokens",
                "/api/nginx/proxy-hosts/4/disable",
                "/api/nginx/proxy-hosts/4/enable",
            ],
        )

    async def test_activation_rejects_ambiguous_ack_and_never_retries(self):
        self.control_ack = {"success": True}
        with self.assertRaises(InvalidResponse):
            await self.client.set_proxy_enabled(4, False)
        self.control_status = 401
        with self.assertRaises(AuthenticationFailed):
            await self.client.set_proxy_enabled(4, True)
        self.control_status = 403
        with self.assertRaises(PermissionDenied):
            await self.client.set_proxy_enabled(4, True)
        self.assertEqual(sum(path.endswith("/enable") for _, path, _ in self.calls), 2)

    async def test_control_requires_complete_matching_identity(self):
        self.control_payload["id"] = 5
        with self.assertRaises(InvalidResponse):
            await self.client.proxy_host_control(4)
        self.control_payload["id"] = 4
        del self.control_payload["created_on"]
        with self.assertRaises(InvalidResponse):
            await self.client.proxy_host_control(4)

    async def _certificates(self, request):
        self._record(request)
        if self.certificate_status != 200:
            return web.Response(status=self.certificate_status)
        return web.json_response(
            [
                {
                    "id": 4,
                    "nice_name": "Local Wildcard",
                    "domain_names": ["mkcert"],
                    "provider": "other",
                    "expires_on": "2029-03-31 09:26:16",
                    "meta": {"certificate_key": "secret"},
                }
            ]
        )

    async def _account_scope(self, request):
        self._record(request)
        self.assertEqual(request.query.get("expand"), "permissions")
        return web.json_response(
            {
                "id": 8,
                "email": "private@example.test",
                "permissions": {
                    "visibility": "all",
                    "proxy_hosts": "view",
                    "certificates": self.certificate_permission,
                    "meta": {"secret": self.metadata_secret},
                },
            }
        )

    async def _certificate_read(self, request):
        self._record(request)
        return web.json_response(self.renew_payload)

    async def _certificate_renew(self, request):
        self._record(request)
        self.renew_started.set()
        if self.renew_wait is not None:
            await self.renew_wait.wait()
        if self.renew_status != 200:
            return web.Response(status=self.renew_status, text=self.metadata_secret)
        # Reproduce Pebble changing from the longer to shorter profile.
        self.renew_payload["expires_on"] = "2030-01-07 03:00:00"
        response = self.renew_ack if self.renew_ack is not None else self.renew_payload
        return web.json_response(
            {**response, "meta": {"private": self.metadata_secret}}
        )

    def renewal_posts(self):
        return [
            call
            for call in self.calls
            if call[:2] == ("POST", "/api/nginx/certificates/4/renew")
        ]

    async def test_certificate_renewal_confirmed_by_exact_readback(self):
        self.certificate_permission = "manage"
        before = Certificate.from_json(self.renew_payload)
        renewed = await self.client.renew_certificate(before)
        self.assertLess(renewed.expires_on, before.expires_on)
        self.assertNotIn(self.metadata_secret, repr(renewed))
        self.assertEqual(len(self.renewal_posts()), 1)
        self.assertEqual(self.calls[-1][:2], ("GET", "/api/nginx/certificates/4"))

    async def test_certificate_renewal_rejects_stale_unmanaged_or_no_permission(self):
        before = Certificate.from_json(self.renew_payload)
        with self.assertRaises(PermissionDenied):
            await self.client.renew_certificate(before)
        self.certificate_permission = "manage"
        self.renew_payload["nice_name"] = "Changed"
        with self.assertRaises(RenewalConflict):
            await self.client.renew_certificate(before)
        self.renew_payload["provider"] = "other"
        with self.assertRaises(UnsupportedControl):
            await self.client.renew_certificate(
                Certificate.from_json(self.renew_payload)
            )
        self.assertEqual(self.renewal_posts(), [])

    async def test_certificate_renewal_requires_fresh_supported_version(self):
        self.version = {"major": 2, "minor": 18, "revision": 0}
        self.certificate_permission = "manage"
        with self.assertRaises(UnsupportedControl):
            await self.client.renew_certificate(
                Certificate.from_json(self.renew_payload)
            )
        self.assertEqual(self.renewal_posts(), [])

    async def test_certificate_write_failure_not_retried_or_leaked(self):
        self.certificate_permission = "manage"
        for status in (401, 403, 429, 500):
            self.renew_status = status
            self.calls.clear()
            with self.assertRaises(RenewalUnconfirmed) as err:
                await self.client.renew_certificate(
                    Certificate.from_json(self.renew_payload)
                )
            self.assertNotIn(self.metadata_secret, str(err.exception))
            self.assertEqual(len(self.renewal_posts()), 1)

    async def test_certificate_renewal_rejects_wrong_ack_or_readback(self):
        self.certificate_permission = "manage"
        for change in ({"id": 5}, {"expires_on": "2030-07-07 03:00:00"}):
            self.renew_ack = {**self.renew_payload, **change}
            self.calls.clear()
            with self.assertRaises(RenewalUnconfirmed):
                await self.client.renew_certificate(
                    Certificate.from_json(self.renew_payload)
                )
            self.assertEqual(len(self.renewal_posts()), 1)

    async def test_renewal_does_not_block_polling_and_duplicate_is_rejected(self):
        self.certificate_permission = "manage"
        self.renew_wait = asyncio.Event()
        before = Certificate.from_json(self.renew_payload)
        renewal = asyncio.create_task(self.client.renew_certificate(before))
        try:
            await asyncio.wait_for(self.renew_started.wait(), timeout=1)
            await asyncio.wait_for(self.client.proxy_hosts(), timeout=1)
            with self.assertRaises(RenewalConflict):
                await self.client.renew_certificate(before)
        finally:
            self.renew_wait.set()
            await renewal
        self.assertEqual(len(self.renewal_posts()), 1)

    async def test_account_scope_uses_only_permission_flags(self):
        scope = await self.client.account_scope()
        self.assertEqual(scope.user_id, 8)
        self.assertTrue(scope.all_proxy_hosts)
        self.assertFalse(scope.all_certificates)
        self.assertNotIn("private@example.test", repr(scope))
        self.assertNotIn(self.metadata_secret, repr(scope))
        self.assertEqual(self.calls[-1], ("GET", "/api/users/me", "Bearer token-1"))

    async def test_health_without_credentials(self):
        result = await self.client.health()
        self.assertEqual(result.status, "OK")
        self.assertEqual(self.calls, [("GET", "/api/", None)])

    async def test_login_reuse_and_read_only_methods(self):
        hosts = await self.client.proxy_hosts()
        certs = await self.client.certificates()
        self.assertEqual(hosts[0].id, 4)
        self.assertEqual(certs[0].id, 4)
        self.assertEqual(certs[0].expires_on.isoformat(), "2029-03-31T09:26:16+00:00")
        self.assertEqual(
            self.calls,
            [
                ("POST", "/api/tokens", None),
                ("GET", "/api/nginx/proxy-hosts", "Bearer token-1"),
                ("GET", "/api/nginx/certificates", "Bearer token-1"),
            ],
        )

    async def test_concurrent_requests_use_single_login(self):
        await asyncio.gather(self.client.proxy_hosts(), self.client.certificates())
        self.assertEqual(self.login_count, 1)

    async def test_near_expiry_token_is_refreshed(self):
        self.token_minutes = 1
        await self.client.proxy_hosts()
        await self.client.certificates()
        self.assertIn(("GET", "/api/tokens", "Bearer token-1"), self.calls)
        self.assertEqual(
            self.calls[-1], ("GET", "/api/nginx/certificates", "Bearer refreshed")
        )

    async def test_token_rejected_once_then_reauthenticated(self):
        self.reject_tokens.add("Bearer token-1")
        hosts = await self.client.proxy_hosts()
        self.assertEqual(hosts[0].id, 4)
        self.assertEqual(self.login_count, 2)

    async def test_repeated_rejection_is_bounded(self):
        self.reject_every_token = True
        with self.assertRaises(AuthenticationFailed):
            await self.client.proxy_hosts()
        self.assertEqual(self.login_count, 2)

    async def test_invalid_credentials_do_not_leak_body(self):
        self.login_status = 401
        with self.assertRaises(AuthenticationFailed) as ctx:
            await self.client.proxy_hosts()
        self.assertNotIn("sensitive body", str(ctx.exception))
        self.assertNotIn(self.test_password, str(ctx.exception))
        self.assertEqual(self.login_count, 1)

    async def test_two_factor_challenge_is_not_bypassed(self):
        self.login_challenge = True
        with self.assertRaises(TwoFactorRequired) as ctx:
            await self.client.proxy_hosts()
        self.assertNotIn(self.challenge_token, str(ctx.exception))
        self.assertEqual(len(self.calls), 1)

    async def test_permission_denied_distinct_from_empty_inventory(self):
        self.certificate_status = 403
        with self.assertRaises(PermissionDenied):
            await self.client.certificates()
        self.assertEqual(self.login_count, 1)
        self.host_payload = []
        self.assertEqual(await self.client.proxy_hosts(), ())

    async def test_server_failure_is_not_empty_inventory(self):
        self.host_status = 503
        with self.assertRaises(ConnectionFailed):
            await self.client.proxy_hosts()

    async def test_invalid_inventory_is_not_empty_inventory(self):
        self.host_payload = {"error": "sensitive body"}
        with self.assertRaises(InvalidResponse) as ctx:
            await self.client.proxy_hosts()
        self.assertNotIn("sensitive body", str(ctx.exception))

    async def test_redirect_is_never_followed(self):
        self.host_redirect = True
        with self.assertRaises(UnexpectedStatus):
            await self.client.proxy_hosts()
        self.assertNotIn(("GET", "/api/", "Bearer token-1"), self.calls)
        self.assertEqual(len(self.calls), 2)

    async def test_timeout_is_not_empty_inventory(self):
        self.host_delay = 0.1
        with self.assertRaises(ConnectionFailed):
            await self._client(timeout=0.01).proxy_hosts()

    async def test_expired_login_token_rejected(self):
        self.token_minutes = -1
        with self.assertRaises(InvalidResponse):
            await self.client.proxy_hosts()
        self.assertEqual(len(self.calls), 1)


class TestNpmplusApi(unittest.IsolatedAsyncioTestCase):
    """Exercise signed-cookie behavior using an actual HTTPS transport."""

    async def asyncSetUp(self):
        self.password = token_urlsafe(24)
        self.sessions = set()
        self.calls = []
        self.login_count = 0
        self.refresh_count = 0
        self.minutes = 60
        self.password_enabled = True
        self.version = "2026-12-19-r1-2587d0b-2.15.1"
        self.challenge = False
        self.denied = False
        self.clear_cookie = False
        self.redirect = False
        self.renew_permission = "manage"
        self.renew_status = 200
        self.renew_payload = {
            "id": 6,
            "nice_name": "Example",
            "provider": "letsencrypt",
            "domain_names": ["cert.example.test"],
            "expires_on": "2030-01-01 00:00:00",
        }

        def create_tls():
            key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
            now = datetime.now(UTC)
            certificate = (
                x509.CertificateBuilder()
                .subject_name(name)
                .issuer_name(name)
                .public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=1))
                .not_valid_after(now + timedelta(days=1))
                .sign(key, hashes.SHA256())
            )
            with TemporaryDirectory() as directory:
                cert_path = Path(directory) / "cert.pem"
                key_path = Path(directory) / "key.pem"
                cert_path.write_bytes(
                    certificate.public_bytes(serialization.Encoding.PEM)
                )
                key_path.write_bytes(
                    key.private_bytes(
                        serialization.Encoding.PEM,
                        serialization.PrivateFormat.PKCS8,
                        serialization.NoEncryption(),
                    )
                )
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                ctx.load_cert_chain(cert_path, key_path)
            return ctx, certificate.fingerprint(hashes.SHA256()).hex()

        ctx, self.fingerprint = await asyncio.to_thread(create_tls)
        app = web.Application()
        app.router.add_get("/api/", self.health)
        app.router.add_post("/api/tokens", self.login)
        app.router.add_get("/api/tokens", self.refresh)
        app.router.add_get("/api/nginx/{kind}", self.inventory)
        app.router.add_get("/api/users/me", self.renew_account)
        app.router.add_get("/api/nginx/certificates/6", self.renew_read)
        app.router.add_post("/api/nginx/certificates/6/renew", self.renew_write)
        self.server = TestServer(app)
        await self.server.start_server(ssl=ctx)
        self.addAsyncCleanup(self.server.close)
        self.session = ClientSession(cookie_jar=DummyCookieJar())
        self.addAsyncCleanup(self.session.close)
        self.client = self.make_client()

    def make_client(self, **kwargs):
        return NpmApi(
            self.session,
            str(self.server.make_url("/")),
            "reader@example.test",
            self.password,
            **(
                {"tls_fingerprint": self.fingerprint, "certificate_timezone": UTC}
                | kwargs
            ),
        )

    def record(self, request):
        # The signed cookie is an opaque string, never a bearer token.
        self.assertNotIn("Authorization", request.headers)
        self.calls.append(
            (request.method, request.path, request.cookies.get(SESSION_COOKIE))
        )

    async def health(self, request):
        self.record(request)
        return web.json_response(
            {
                "status": "OK",
                "setup": True,
                "version": self.version,
                "password": self.password_enabled,
                "oidc": False,
            }
        )

    def session_response(self):
        value = "s%3A" + token_urlsafe(24) + "." + token_urlsafe(24)
        self.sessions.add(value)
        response = web.json_response(
            {
                "expires": (
                    datetime.now(UTC) + timedelta(minutes=self.minutes)
                ).isoformat()
            }
        )
        response.set_cookie(
            SESSION_COOKIE, value, secure=True, httponly=True, samesite="Strict"
        )
        return response

    async def login(self, request):
        self.record(request)
        self.login_count += 1
        self.assertNotIn(SESSION_COOKIE, request.cookies)
        self.assertEqual(
            await request.json(),
            {"identity": "reader@example.test", "secret": self.password},
        )
        if self.challenge:
            return web.json_response(
                {"requires_2fa": True, "challenge_token": token_urlsafe(24)}
            )
        return self.session_response()

    async def refresh(self, request):
        self.record(request)
        self.refresh_count += 1
        self.assertIn(request.cookies.get(SESSION_COOKIE), self.sessions)
        return self.session_response()

    async def inventory(self, request):
        self.record(request)
        self.assertIn(request.cookies.get(SESSION_COOKIE), self.sessions)
        if self.redirect:
            raise web.HTTPFound("/api/")
        if self.clear_cookie:
            self.clear_cookie = False
            response = web.json_response({}, status=403)
            response.set_cookie(SESSION_COOKIE, "", secure=True, httponly=True)
            return response
        if self.denied:
            return web.json_response({}, status=403)
        items = {
            "proxy-hosts": [{"id": 1, "forward_scheme": "grpc", "forward_port": 9000}],
            "redirection-hosts": [{"id": 2, "forward_scheme": "$scheme"}],
            "streams": [
                {"id": 3, "incoming_port": "19080", "forwarding_port": "5000"},
                {
                    "id": 4,
                    "incoming_port": "20000-20010",
                    "forwarding_port": "$server_port",
                },
            ],
            "dead-hosts": [{"id": 5}],
            "certificates": [self.renew_payload],
        }
        return web.json_response(items[request.match_info["kind"]])

    async def renew_account(self, request):
        self.record(request)
        self.assertIn(request.cookies.get(SESSION_COOKIE), self.sessions)
        return web.json_response(
            {"id": 1, "permissions": {"certificates": self.renew_permission}}
        )

    async def renew_read(self, request):
        self.record(request)
        self.assertIn(request.cookies.get(SESSION_COOKIE), self.sessions)
        return web.json_response(self.renew_payload)

    async def renew_write(self, request):
        self.record(request)
        self.assertIn(request.cookies.get(SESSION_COOKIE), self.sessions)
        if self.renew_status != 200:
            return web.Response(status=self.renew_status)
        self.renew_payload["expires_on"] = "2030-01-07 03:00:00"
        return web.json_response(self.renew_payload)

    async def test_certificate_renewal_requires_revocation_acknowledgement(self):
        before = Certificate.from_json(self.renew_payload)
        with self.assertRaises(UnsupportedControl):
            await self.client.renew_certificate(before)
        self.assertEqual(self.login_count, 0)
        renewed = await self.client.renew_certificate(
            before, acknowledge_revocation=True
        )
        self.assertGreater(renewed.expires_on, before.expires_on)
        writes = [c for c in self.calls if c[1].endswith("/renew")]
        self.assertEqual(len(writes), 1)
        self.assertIn(writes[0][2], self.sessions)
        self.assertEqual(len(self.session.cookie_jar), 0)

    async def test_npmplus_local_expiry_and_exact_renewal_readback(self):
        zone = ZoneInfo("Europe/Berlin")
        client = self.make_client(certificate_timezone=zone)
        no_zone = self.make_client(certificate_timezone=None)
        self.renew_payload["expires_on"] = "2027-01-07 17:08:30"
        (before,) = await client.certificates()
        self.assertEqual(before.expires_on, datetime(2027, 1, 7, 16, 8, 30, tzinfo=UTC))
        (unknown,) = await no_zone.certificates()
        self.assertIsNone(unknown.expires_on)
        with self.assertRaises(UnsupportedControl):
            await no_zone.renew_certificate(before, acknowledge_revocation=True)
        self.assertFalse(any(c[1].endswith("/renew") for c in self.calls))
        renewed = await client.renew_certificate(before, acknowledge_revocation=True)
        self.assertEqual(renewed.expires_on, datetime(2030, 1, 7, 2, tzinfo=UTC))
        self.assertEqual((await client.certificates())[0], renewed)
        self.assertEqual(sum(c[1].endswith("/renew") for c in self.calls), 1)

    async def test_certificate_renewal_requires_exact_npmplus_build(self):
        before = Certificate.from_json(self.renew_payload)
        for version in (
            "2026-12-19-r1",
            "2026-12-19-r1-0000000-2.15.1",
            "2026-12-19-r1-2587d0b-2.15.2",
        ):
            with self.subTest(version=version):
                self.version = version
                with self.assertRaises(UnsupportedControl):
                    await self.client.renew_certificate(
                        before, acknowledge_revocation=True
                    )
        self.assertFalse(any(c[1].endswith("/renew") for c in self.calls))
        self.assertEqual(self.login_count, 0)

    async def test_certificate_renewal_plus_permission_and_failure(self):
        before = Certificate.from_json(self.renew_payload)
        self.renew_permission = "view"
        with self.assertRaises(PermissionDenied):
            await self.client.renew_certificate(before, acknowledge_revocation=True)
        self.assertFalse(any(c[1].endswith("/renew") for c in self.calls))
        self.renew_permission = "manage"
        self.renew_status = 500
        with self.assertRaises(RenewalUnconfirmed):
            await self.client.renew_certificate(before, acknowledge_revocation=True)
        self.assertEqual(sum(c[1].endswith("/renew") for c in self.calls), 1)

    async def test_login_and_all_inventory(self):
        health = await self.client.health()
        self.assertEqual(health.product, NPMPLUS)
        self.assertEqual(health.version, "2026-12-19-r1-2587d0b-2.15.1")
        self.assertEqual((await self.client.proxy_hosts())[0].forward_scheme, "grpc")
        self.assertEqual(
            (await self.client.redirection_hosts())[0].forward_scheme, "auto"
        )
        streams = await self.client.streams()
        self.assertEqual(streams[0].incoming_port, 19080)
        self.assertEqual(streams[1].incoming_port, "20000-20010")
        self.assertEqual(streams[1].forwarding_port, "$server_port")
        self.assertEqual((await self.client.dead_hosts())[0].id, 5)
        self.assertEqual((await self.client.certificates())[0].id, 6)
        self.assertEqual(self.login_count, 1)
        self.assertEqual(len(self.session.cookie_jar), 0)

    async def test_refresh_and_isolation(self):
        self.minutes = 1
        await self.client.proxy_hosts()
        original = self.calls[-1][2]
        self.minutes = 60
        await self.client.certificates()
        refreshed = self.calls[-1][2]
        self.assertNotEqual(original, refreshed)
        self.assertEqual(self.refresh_count, 1)
        another = self.make_client()
        await another.proxy_hosts()
        self.assertNotEqual(self.calls[-1][2], refreshed)
        await self.client.proxy_hosts()
        self.assertEqual(self.calls[-1][2], refreshed)
        self.assertEqual(self.login_count, 2)

    async def test_cleared_cookie_reauth_but_permission_denied_not_retried(self):
        self.clear_cookie = True
        await self.client.proxy_hosts()
        self.assertEqual(self.login_count, 2)
        self.denied = True
        with self.assertRaises(PermissionDenied):
            await self.client.proxy_hosts()
        self.assertEqual(self.login_count, 2)

    async def test_untrusted_certificate_or_wrong_pin(self):
        for fingerprint in ("", "00" * 32):
            with (
                self.subTest(fingerprint=fingerprint),
                self.assertRaises(ConnectionFailed),
            ):
                await self.make_client(tls_fingerprint=fingerprint).proxy_hosts()
        self.assertEqual(self.login_count, 0)
        self.assertEqual(
            normalize_tls_fingerprint(self.fingerprint.upper()), self.fingerprint
        )
        with self.assertRaises(ValueError):
            normalize_tls_fingerprint(":")

    async def test_password_disabled_and_two_factor(self):
        self.password_enabled = False
        with self.assertRaises(PasswordLoginDisabled):
            await self.client.proxy_hosts()
        self.assertEqual(self.login_count, 0)
        self.password_enabled = True
        self.challenge = True
        await self.client.health()
        with self.assertRaises(TwoFactorRequired):
            await self.client.proxy_hosts()
        self.assertEqual(self.login_count, 1)

    async def test_product_and_writes_are_guarded(self):
        with self.assertRaises(ServerChanged):
            await self.make_client(expected_product=NPM).proxy_hosts()
        for write in (
            self.client.set_proxy_enabled,
            self.client.set_redirection_enabled,
            self.client.set_stream_enabled,
            self.client.set_dead_host_enabled,
        ):
            with self.assertRaises(UnsupportedControl):
                await write(1, False)
        self.assertEqual(self.login_count, 0)

    async def test_http_does_not_send_credentials(self):
        app = web.Application()
        app.router.add_get("/api/", self.health)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        client = NpmApi(
            self.session,
            str(server.make_url("/")),
            "reader@example.test",
            self.password,
            allow_http=True,
        )
        with self.assertRaises(HttpsRequired):
            await client.proxy_hosts()
        self.assertEqual(self.login_count, 0)

    async def test_redirect_is_never_followed(self):
        self.redirect = True
        with self.assertRaises(UnexpectedStatus):
            await self.client.proxy_hosts()
        self.assertEqual(len(self.calls), 3)
