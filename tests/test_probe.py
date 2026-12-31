"""Network observations tested locally with synthetic destinations."""

import asyncio
import unittest
from dataclasses import replace
from unittest.mock import AsyncMock, patch

import aiohttp
from aiohttp import web
from yarl import URL

from custom_components.nginx_proxy_insight.dead_host_overview import (
    dead_host_counts,
    dead_host_view,
)
from custom_components.nginx_proxy_insight.dead_host_probe import (
    DeadHostObservation,
    DeadHostRunner,
    DeadHostTarget,
    current_dead_host,
    probe_dead_host,
)
from custom_components.nginx_proxy_insight.models import (
    NPMPLUS,
    DeadHost,
    ProxyHost,
    RedirectionHost,
    Stream,
)
from custom_components.nginx_proxy_insight.probe import (
    HostObservation,
    HttpResult,
    ProbeRunner,
    ProbeTarget,
    current_observation,
    literal_host,
    probe_host,
    probe_http,
    probe_tcp,
)
from custom_components.nginx_proxy_insight.redirection_overview import (
    redirection_counts,
    redirection_view,
)
from custom_components.nginx_proxy_insight.redirection_probe import (
    RedirectionObservation,
    RedirectionTarget,
    current_redirection,
    probe_redirection,
)
from custom_components.nginx_proxy_insight.stream_overview import (
    stream_counts,
    stream_view,
)
from custom_components.nginx_proxy_insight.stream_probe import (
    StreamRunner,
    StreamTarget,
    probe_stream,
)


def redirect_host(resource_id=1, **fields):
    return RedirectionHost.from_json(
        {
            "id": resource_id,
            "domain_names": ["redirect.example.test"],
            "forward_domain_name": "destination.example.test",
            "forward_scheme": "auto",
            "forward_http_code": 301,
            "preserve_path": True,
            "enabled": True,
            "certificate_id": 0,
            "meta": {"nginx_online": True},
            **fields,
        }
    )


def host(resource_id=1, **fields):
    """Create one synthetic configured proxy host."""
    return ProxyHost.from_json(
        {
            "id": resource_id,
            "domain_names": ["app.example.test"],
            "forward_host": "upstream.example.test",
            "forward_port": 8080,
            "enabled": True,
            "certificate_id": 0,
            **fields,
        }
    )


class TestTargets(unittest.TestCase):
    def test_strict_host_validation(self):
        for value in (
            "http://example.test",
            "user@example.test",
            "example.test:80",
            "*.example.test",
            "example.test/path",
            "foo?x",
            "[example.test]",
            "example.test..",
            "example.test\n",
            "fe80::1%eth0",
            "",
            None,
        ):
            with self.subTest(value=value):
                self.assertIsNone(literal_host(value))
        self.assertEqual(literal_host("Example.test"), "example.test")
        self.assertEqual(literal_host("[2001:db8::1]"), "2001:db8::1")

    def test_target_scheme_and_disabled_hosts(self):
        self.assertEqual(
            ProbeTarget.from_host(host()).url, URL("http://app.example.test/")
        )
        self.assertEqual(
            ProbeTarget.from_host(host(certificate_id=4)).url,
            URL("https://app.example.test/"),
        )
        self.assertIsNone(ProbeTarget.from_host(host(certificate_id=None)).url)
        self.assertIsNone(ProbeTarget.from_host(host(enabled=False)))
        self.assertIsNone(ProbeTarget.from_host(host(enabled=None)))
        target = ProbeTarget.from_host(host(domain_names=["*.example.test"]))
        self.assertIsNone(target.url)
        self.assertEqual(target.tcp_host, "upstream.example.test")

    def test_redirection_targets_and_counts(self):
        record = redirect_host()
        target = RedirectionTarget.from_host(record)
        self.assertEqual(target.url, URL("http://redirect.example.test/"))
        self.assertEqual(
            target.expected_location, URL("http://destination.example.test/")
        )
        self.assertEqual(
            RedirectionTarget.from_host(
                redirect_host(certificate_id=1)
            ).expected_location.scheme,
            "https",
        )
        self.assertIsNone(RedirectionTarget.from_host(redirect_host(enabled=False)))
        self.assertIsNone(
            RedirectionTarget.from_host(redirect_host(domain_names=["*.example.test"]))
        )
        self.assertIsNone(
            RedirectionTarget.from_host(
                redirect_host(
                    forward_domain_name="user:secret@destination.example.test"
                )
            )
        )
        observation = RedirectionObservation(target, True, 301, 5.2)
        results = {1: observation}
        self.assertIs(current_redirection(record, results), observation)
        self.assertIsNone(
            current_redirection(redirect_host(forward_http_code=302), results)
        )
        self.assertIsNone(current_redirection(redirect_host(enabled=False), results))
        counts = redirection_counts(
            {1: record, 2: redirect_host(2, enabled=False), 3: redirect_host(3)},
            results,
        )
        self.assertEqual(counts["redirection_host_count"], 3)
        self.assertEqual(counts["redirection_online_count"], 2)
        self.assertEqual(counts["redirection_match_count"], 1)
        self.assertEqual(counts["redirection_failed_count"], 0)
        self.assertEqual(counts["redirection_unverified_count"], 1)
        self.assertIsNone(redirection_counts(None, {})["redirection_host_count"])
        self.assertEqual(redirection_counts({}, {})["redirection_host_count"], 0)
        self.assertIsNone(
            redirection_counts({1: record}, None)["redirection_match_count"]
        )

    def test_maintenance_excludes_paused_redirections_without_changing_inventory(self):
        record = redirect_host()
        observation = RedirectionObservation(
            RedirectionTarget.from_host(record), False, 502, 5.2
        )
        view = redirection_view(
            {1: record}, {1: observation}, probes_enabled=True, maintenance={1}
        )
        counts = view["counts"]
        self.assertEqual(counts["redirection_enabled_count"], 1)
        self.assertEqual(counts["redirection_online_count"], 1)
        self.assertEqual(counts["redirection_maintenance_count"], 1)
        self.assertEqual(counts["redirection_failed_count"], 0)
        self.assertEqual(counts["redirection_unverified_count"], 0)
        self.assertTrue(view["hosts"][0]["maintenance"])
        self.assertIsNone(view["hosts"][0]["matches"])
        self.assertIsNone(view["hosts"][0]["response_ms"])
        self.assertEqual(
            redirection_counts({1: record}, None, {1})["redirection_maintenance_count"],
            1,
        )

    def test_stale_results_rejected_only_for_changed_targets(self):
        original = host()
        result = HostObservation(
            ProbeTarget.from_host(original), HttpResult(True, 200, 1.0), True
        )
        data = {original.id: result}
        self.assertIs(current_observation(original, data), result)
        self.assertIs(
            current_observation(replace(original, nginx_online=False), data), result
        )
        self.assertIsNone(current_observation(replace(original, enabled=False), data))
        self.assertIsNone(
            current_observation(replace(original, forward_port=8000), data)
        )
        self.assertIsNone(current_observation(None, data))


class TestNetwork(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.requests = []

        async def handler(request):
            self.requests.append((request.method, request.path, dict(request.headers)))
            if request.path == "/absolute-redirect":
                return web.Response(
                    status=301,
                    headers={"Location": "https://destination.example.test/"},
                )
            if request.path == "/redirect":
                return web.Response(status=302, headers={"Location": "/forbidden"})
            if request.path == "/error":
                return web.Response(status=502)
            if request.path == "/auth":
                return web.Response(status=401)
            if request.path == "/method":
                return web.Response(status=405)
            return web.Response(status=200, headers={"Set-Cookie": "synthetic=secret"})

        app = web.Application()
        app.router.add_route("*", "/{path:.*}", handler)
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        server = await asyncio.get_running_loop().create_server(
            runner.server, "127.0.0.1", 0
        )
        self.addCleanup(server.close)
        self.port = server.sockets[0].getsockname()[1]
        self.url = URL.build(scheme="http", host="127.0.0.1", port=self.port)
        self.session = aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar())
        self.addAsyncCleanup(self.session.close)

    async def test_http_code_latency_and_no_redirects_or_credentials(self):
        for path, code, reachable in (
            ("/", 200, True),
            ("/auth", 401, True),
            ("/redirect", 302, True),
            ("/error", 502, False),
            ("/method", 405, True),
        ):
            result = await probe_http(self.session, self.url.with_path(path))
            self.assertEqual(result.status, code)
            self.assertIs(result.reachable, reachable)
            self.assertGreaterEqual(result.response_ms, 0)
        self.assertEqual(len(self.requests), 5)
        for method, path, headers in self.requests:
            self.assertEqual(method, "HEAD")
            self.assertNotEqual(path, "/forbidden")
            self.assertNotIn("Authorization", headers)
            self.assertNotIn("Cookie", headers)

    async def test_expected_redirection_is_checked_without_following(self):
        target = RedirectionTarget(
            self.url.with_path("/absolute-redirect"),
            301,
            URL("https://destination.example.test/"),
        )
        result = await probe_redirection(self.session, target)
        self.assertTrue(result.matches)
        self.assertEqual(result.status, 301)
        self.assertIsNotNone(result.response_ms)
        self.assertFalse(
            (
                await probe_redirection(
                    self.session, replace(target, expected_code=302)
                )
            ).matches
        )
        self.assertFalse(
            (
                await probe_redirection(
                    self.session,
                    replace(
                        target, expected_location=URL("https://wrong.example.test/")
                    ),
                )
            ).matches
        )
        self.assertFalse(
            (
                await probe_redirection(self.session, replace(target, url=self.url))
            ).matches
        )
        self.assertEqual(len(self.requests), 4)
        for method, _path, headers in self.requests:
            self.assertEqual(method, "HEAD")
            self.assertNotIn("Authorization", headers)
            self.assertNotIn("Cookie", headers)
        with patch.object(self.session, "head", side_effect=TimeoutError):
            self.assertEqual(
                await probe_redirection(self.session, target),
                RedirectionObservation(target, False),
            )

    async def test_tcp_and_http_are_independent(self):
        self.assertTrue(await probe_tcp("127.0.0.1", self.port))
        target = ProbeTarget(self.url.with_path("/error"), "127.0.0.1", self.port)
        result = await probe_host(self.session, target)
        self.assertFalse(result.http.reachable)
        self.assertEqual(result.http.status, 502)
        self.assertTrue(result.tcp_reachable)
        with patch(
            "custom_components.nginx_proxy_insight.probe.asyncio.open_connection",
            side_effect=OSError("synthetic connection failure"),
        ):
            result = await probe_host(self.session, replace(target, url=self.url))
        self.assertTrue(result.http.reachable)
        self.assertFalse(result.tcp_reachable)

    async def test_unavailable_and_unknown_measurements(self):
        with patch.object(
            self.session, "head", side_effect=aiohttp.ClientConnectionError("test")
        ):
            self.assertEqual(
                await probe_http(self.session, self.url), HttpResult(False)
            )
        self.assertEqual(await probe_http(self.session, None), HttpResult())
        self.assertIsNone(await probe_tcp(None, self.port))
        with patch.object(self.session, "head", side_effect=TimeoutError):
            self.assertEqual(
                await probe_http(self.session, self.url), HttpResult(False)
            )

    async def test_round_bound_and_rotation(self):
        runner = ProbeRunner(self.session)
        hosts = {i: host(i) for i in range(1, 13)}
        started = []

        async def slow_probe(session, target, *, ssl_context=True):
            started.append(target)
            await asyncio.sleep(10)

        with (
            patch("custom_components.nginx_proxy_insight.probe.ROUND_TIMEOUT", 0.02),
            patch(
                "custom_components.nginx_proxy_insight.probe.probe_host",
                side_effect=slow_probe,
            ),
        ):
            self.assertEqual(await runner.scan(hosts), {})
            self.assertEqual(len(started), 4)
            self.assertEqual(runner._offset, 1)
        with patch(
            "custom_components.nginx_proxy_insight.probe.probe_host",
            new_callable=AsyncMock,
        ) as probe:
            probe.return_value = HostObservation(
                ProbeTarget.from_host(host()), HttpResult(True, 200, 1.0), True
            )
            results = await runner.scan({1: host(), 2: host(2, enabled=False)})
            self.assertEqual(set(results), {1})


class StreamProbeTests(unittest.IsolatedAsyncioTestCase):
    async def test_tcp_listener_and_target_are_independent_without_payload(self):
        received = []
        completed = asyncio.Event()

        async def handler(reader, writer):
            received.append(await reader.read())
            writer.close()
            await writer.wait_closed()
            completed.set()

        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        async with server:
            port = server.sockets[0].getsockname()[1]
            record = Stream(1, port, "127.0.0.1", port, True, False, True, True, 0)
            target = StreamTarget.from_host(record, "127.0.0.1")
            result = await probe_stream(target)
            self.assertTrue(result.reachable)
            self.assertTrue(result.target_reachable)
            self.assertGreaterEqual(result.response_ms, 0)
            await asyncio.wait_for(completed.wait(), timeout=2)
            self.assertTrue(all(item == b"" for item in received))
        failed = await probe_stream(target)
        self.assertFalse(failed.reachable)
        self.assertIsNone(failed.response_ms)
        udp = replace(record, id=2, tcp_forwarding=False, udp_forwarding=True)
        self.assertIsNone(StreamTarget.from_host(udp, "127.0.0.1"))
        self.assertIsNone(StreamTarget.from_host(record, "https://bad.test"))
        counts = stream_counts({1: record, 2: udp}, {1: result}, "127.0.0.1")
        self.assertEqual(counts["stream_reachable_count"], 1)
        self.assertEqual(counts["stream_unverified_count"], 1)
        view = stream_view(
            {1: record, 2: udp},
            {1: result},
            probes_enabled=True,
            listener_host="127.0.0.1",
            maintenance={1},
        )
        self.assertIsNone(view["hosts"][0]["reachable"])
        self.assertEqual(view["counts"]["stream_maintenance_count"], 1)
        self.assertEqual(view["counts"]["stream_reachable_count"], 0)
        self.assertEqual(await StreamRunner(lambda *_: False).scan({1: target}), {})


class DeadHostProbeTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_404_matches_without_following_redirects(self):
        from aiohttp.test_utils import TestServer

        calls = []

        async def handler(request):
            calls.append((request.method, request.path, request.headers))
            status = int(request.match_info["status"])
            return web.Response(
                status=status, headers={"Location": "/404"} if status == 302 else {}
            )

        app = web.Application()
        app.router.add_route("*", "/{status}", handler)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        async with aiohttp.ClientSession(
            cookie_jar=aiohttp.DummyCookieJar()
        ) as session:
            for status in (404, 200, 302, 500):
                target = DeadHostTarget(server.make_url(f"/{status}"), 0)
                result = await probe_dead_host(session, target)
                self.assertEqual(result.status, status)
                self.assertIs(result.matches, status == 404)
                self.assertIsNotNone(result.response_ms)
            self.assertEqual(
                [path for _, path, _ in calls], ["/404", "/200", "/302", "/500"]
            )
            for method, _, headers in calls:
                self.assertEqual(method, "HEAD")
                self.assertNotIn("Authorization", headers)
                self.assertNotIn("Cookie", headers)
            with patch.object(session, "head", side_effect=TimeoutError):
                self.assertEqual(
                    await probe_dead_host(session, target),
                    DeadHostObservation(target, False),
                )
            self.assertEqual(
                await DeadHostRunner(session, lambda *_: False).scan({1: target}), {}
            )

    def test_targets_counts_stale_observations_and_maintenance(self):
        record = DeadHost(1, ("404.example.test",), True, True, 0, False)
        other = replace(record, id=2, enabled=False)
        target = DeadHostTarget.from_host(record)
        self.assertEqual(str(target.url), "http://404.example.test/")
        self.assertEqual(
            str(DeadHostTarget.from_host(replace(record, certificate_id=5)).url),
            "https://404.example.test/",
        )
        for invalid in (
            replace(record, enabled=False),
            replace(record, certificate_id=None),
            replace(record, domain_names=("*.example.test",)),
            replace(record, domain_names=None),
        ):
            self.assertIsNone(DeadHostTarget.from_host(invalid))
        observations = {1: DeadHostObservation(target, True, 404, 8.0)}
        hosts = {1: record, 2: other}
        counts = dead_host_counts(hosts, observations)
        self.assertEqual(counts["dead_host_match_count"], 1)
        self.assertEqual(counts["dead_host_failed_count"], 0)
        self.assertEqual(counts["dead_host_disabled_count"], 1)
        self.assertEqual(counts["dead_host_online_count"], 1)
        self.assertIsNone(dead_host_counts(None, observations)["dead_host_count"])
        self.assertIsNone(
            current_dead_host(
                replace(record, domain_names=("changed.example.test",)), observations
            )
        )
        self.assertIsNone(
            current_dead_host(replace(record, certificate_id=5), observations)
        )
        view = dead_host_view(hosts, observations, probes_enabled=True, maintenance={1})
        self.assertEqual(view["counts"]["dead_host_maintenance_count"], 1)
        self.assertEqual(view["counts"]["dead_host_match_count"], 0)
        self.assertEqual(view["counts"]["dead_host_unverified_count"], 0)
        self.assertEqual(view["hosts"][0]["expected_status"], 404)
        self.assertIsNone(view["hosts"][0]["http_status"])


class TestNpmplusProbeTargets(unittest.TestCase):
    def test_special_proxy_modes_do_not_guess_connectivity(self):
        for scheme in ("path", "empty", "grpc", "grpcs"):
            with self.subTest(scheme=scheme):
                record = ProxyHost.from_json(
                    {
                        "id": 1,
                        "domain_names": ["app.example.test"],
                        "forward_scheme": scheme,
                        "forward_host": "upstream.example.test",
                        "forward_port": 9000,
                        "certificate_id": 0,
                        "enabled": True,
                    },
                    product=NPMPLUS,
                )
                target = ProbeTarget.from_host(record)
                if scheme in ("path", "empty"):
                    self.assertIsNone(target.tcp_host)
                    self.assertIsNone(target.tcp_port)
                else:
                    self.assertIsNone(target.url)
                    self.assertEqual(target.tcp_port, 9000)

    def test_port_ranges_and_dynamic_targets(self):
        records = parse_npmplus_streams()
        self.assertEqual(records[1].incoming_port, "20000-20010")
        self.assertIsNone(StreamTarget.from_host(records[1], "127.0.0.1"))
        target = StreamTarget.from_host(records[0], "127.0.0.1")
        self.assertEqual(target.incoming_port, 19080)
        self.assertIsNone(target.forwarding_port)
        view = stream_view(
            {r.id: r for r in reversed(records)},
            {},
            probes_enabled=True,
            listener_host="127.0.0.1",
        )
        self.assertEqual([row["id"] for row in view["hosts"]], [1, 2])
        self.assertTrue(all(row["reachable"] is None for row in view["hosts"]))


def parse_npmplus_streams():
    return tuple(
        Stream.from_json(
            {
                "id": resource_id,
                "incoming_port": port,
                "forwarding_host": "upstream.example.test",
                "forwarding_port": "$server_port",
                "enabled": True,
                "tcp_forwarding": True,
            },
            product=NPMPLUS,
        )
        for resource_id, port in ((1, "19080"), (2, "20000-20010"))
    )


def generate_probe_certificates(directory):
    """Generate an ephemeral CA and a localhost leaf with strict X.509 usage."""
    from datetime import UTC, datetime, timedelta

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    now = datetime.now(UTC)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Probe test CA")])
    leaf_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])

    def builder(name, issuer, key):
        return (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(issuer)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=1))
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(key.public_key()),
                critical=False,
            )
        )

    ca = (
        builder(ca_name, ca_name, ca_key)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(False, False, False, False, False, True, True, False, False),
            critical=True,
        )
        .sign(ca_key, hashes.SHA256())
    )
    leaf = (
        builder(leaf_name, ca_name, leaf_key)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False,
        )
        .add_extension(
            x509.KeyUsage(True, False, True, False, False, False, False, False, False),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False
        )
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False
        )
        .sign(ca_key, hashes.SHA256())
    )
    cert_path = directory / "cert.pem"
    key_path = directory / "key.pem"
    cert_path.write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        leaf_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return ca.public_bytes(serialization.Encoding.PEM).decode(), cert_path, key_path


class PrivateCaTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        import ssl
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from custom_components.nginx_proxy_insight.tls import build_probe_ssl_context

        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.pem, cert_path, key_path = generate_probe_certificates(
            Path(directory.name)
        )
        self.leaf = cert_path.read_text()
        self.key = key_path.read_text()
        self.server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.server_context.load_cert_chain(cert_path, key_path)
        self.trust = build_probe_ssl_context(self.pem)

    def test_validate_bundle_and_retain_system_trust(self):
        import ssl

        from custom_components.nginx_proxy_insight.tls import build_probe_ssl_context

        self.assertIs(build_probe_ssl_context(""), True)
        self.assertTrue(self.trust.check_hostname)
        self.assertEqual(self.trust.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(
            set(ssl.create_default_context().get_ca_certs(binary_form=True))
            <= set(self.trust.get_ca_certs(binary_form=True))
        )
        for invalid in ("not a certificate", self.leaf, self.key, self.pem + self.key):
            with self.subTest(invalid=invalid[:30]), self.assertRaises(ValueError):
                build_probe_ssl_context(invalid)

    async def test_real_https_proxy_redirect_and_404(self):
        async def handler(request):
            if request.path == "/redirect":
                return web.Response(
                    status=301,
                    headers={"Location": "https://destination.example.test/"},
                )
            return web.Response(status=404 if request.path == "/missing" else 200)

        app = web.Application()
        app.router.add_route("HEAD", "/{tail:.*}", handler)
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0, ssl_context=self.server_context)
        await site.start()
        port = runner.addresses[0][1]
        url = URL.build(scheme="https", host="localhost", port=port)
        redirect = RedirectionTarget(
            url.with_path("/redirect"), 301, URL("https://destination.example.test/")
        )
        dead = DeadHostTarget(url.with_path("/missing"), 1)
        async with aiohttp.ClientSession() as session:
            untrusted = await probe_http(session, url)
            self.assertFalse(untrusted.reachable)
            self.assertEqual(untrusted.tls_error, "tls_untrusted_ca")
            self.assertIsNone(untrusted.status)
            success = await probe_http(session, url, ssl_context=self.trust)
            self.assertTrue(success.reachable)
            self.assertIsNone(success.tls_error)
            wrong_name = await probe_http(
                session, url.with_host("127.0.0.1"), ssl_context=self.trust
            )
            self.assertFalse(wrong_name.reachable)
            self.assertEqual(wrong_name.tls_error, "tls_hostname_mismatch")
            for check, target in (
                (probe_redirection, redirect),
                (probe_dead_host, dead),
            ):
                failed = await check(session, target)
                self.assertFalse(failed.matches)
                self.assertEqual(failed.tls_error, "tls_untrusted_ca")
                success = await check(session, target, ssl_context=self.trust)
                self.assertTrue(success.matches)
                self.assertIsNone(success.tls_error)
