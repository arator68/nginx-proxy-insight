"""Model and identity regressions independent of a Home Assistant runtime."""

import unittest
from dataclasses import asdict
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from custom_components.nginx_proxy_insight.models import (
    Certificate,
    DeadHost,
    DeadHostControl,
    Health,
    InvalidResponse,
    ProxyHost,
    RedirectionHost,
    RedirectionHostControl,
    Stream,
    StreamControl,
    parse_inventory,
    resource_identity,
    timestamp,
)


class TestModels(unittest.TestCase):
    def test_health_preserves_version(self):
        health = Health.from_json(
            {
                "status": "OK",
                "setup": True,
                "version": {"major": 2, "minor": 17, "revision": 1},
            }
        )
        self.assertEqual(health.version, "2.17.1")
        self.assertTrue(health.setup)

    def test_npmplus_renewal_requires_verified_full_build(self):
        for version, supported in (
            ("2026-12-19-r1-2587d0b-2.15.1", True),
            ("2026-12-19-r1", False),
            ("2026-12-19-r1-0000000-2.15.1", False),
            ("2026-12-19-r1-2587d0b-2.15.2", False),
            ("2026-12-19-r2-2587d0b-2.15.1", False),
        ):
            with self.subTest(version=version):
                health = Health.from_json(
                    {
                        "status": "OK",
                        "setup": True,
                        "version": version,
                        "password": True,
                        "oidc": False,
                    }
                )
                self.assertEqual(health.version, version)
                self.assertIs(health.supports_certificate_renewal, supported)
                self.assertFalse(health.supports_coupled_controls)

    def test_missing_health_fields_are_unknown(self):
        health = Health.from_json({"status": "OK"})
        self.assertIsNone(health.version)
        self.assertIsNone(health.setup)

    def test_proxy_host_status_is_not_reachability(self):
        host = ProxyHost.from_json(
            {
                "id": 7,
                "domain_names": ["app.example.test"],
                "forward_host": "upstream.example.test",
                "forward_port": 8080,
                "forward_scheme": "http",
                "enabled": False,
                "certificate_id": 0,
                "meta": {"nginx_online": True, "nginx_err": "ignored"},
            }
        )
        self.assertFalse(host.enabled)
        self.assertTrue(host.nginx_online)
        self.assertEqual(host.certificate_id, 0)
        self.assertNotIn("nginx_err", asdict(host))
        self.assertNotIn("reachable", asdict(host))

    def test_missing_proxy_values_are_not_fabricated(self):
        host = ProxyHost.from_json({"id": 1})
        self.assertIsNone(host.enabled)
        self.assertIsNone(host.nginx_online)
        self.assertIsNone(host.domain_names)
        self.assertIsNone(host.certificate_id)

    def test_exact_database_boolean_values(self):
        host = ProxyHost.from_json({"id": 1, "enabled": 0, "meta": {"nginx_online": 1}})
        self.assertIs(host.enabled, False)
        self.assertIs(host.nginx_online, True)

    def test_invalid_proxy_fields_reject_the_record(self):
        for fields in (
            {"id": True},
            {"id": 0},
            {"id": "1"},
            {"forward_port": 65536},
            {"forward_port": 0},
            {"forward_port": "80"},
            {"enabled": "false"},
            {"domain_names": "example.test"},
            {"meta": []},
            {"forward_scheme": "ftp"},
        ):
            with self.subTest(fields=fields), self.assertRaises(InvalidResponse):
                ProxyHost.from_json({"id": 1, **fields})

    def test_redirection_model_and_identity(self):
        data = {
            "id": 7,
            "domain_names": ["redirect.example.test"],
            "forward_domain_name": "destination.example.test/path",
            "forward_http_code": 302,
            "forward_scheme": "auto",
            "preserve_path": False,
            "certificate_id": 0,
            "enabled": True,
            "meta": {"nginx_online": False, "nginx_err": "private"},
            "advanced_config": "private configuration",
        }
        redirect = RedirectionHost.from_json(data)
        self.assertEqual(redirect.forward_http_code, 302)
        self.assertEqual(redirect.forward_domain_name, data["forward_domain_name"])
        self.assertFalse(redirect.preserve_path)
        self.assertFalse(redirect.nginx_online)
        self.assertNotIn("private", repr(redirect))
        self.assertIsNone(RedirectionHost.from_json({"id": 7}).enabled)
        self.assertEqual(
            resource_identity("entry", "redirection_host", 7),
            "entry:redirection_host:7",
        )
        self.assertNotEqual(
            resource_identity("entry", "proxy_host", 7),
            resource_identity("entry", "redirection_host", 7),
        )
        self.assertEqual(parse_inventory([], RedirectionHost), ())
        for fields in (
            {"forward_http_code": 200},
            {"forward_scheme": "ftp"},
            {"preserve_path": "true"},
        ):
            with self.subTest(fields=fields), self.assertRaises(InvalidResponse):
                RedirectionHost.from_json({**data, **fields})
        with self.assertRaises(InvalidResponse):
            parse_inventory([data, data], RedirectionHost)

    def test_redirection_control_binds_creation_configuration_and_revision(self):
        data = {
            "id": 7,
            "enabled": True,
            "created_on": "2026-01-01 00:00:00",
            "modified_on": "2026-01-01 00:00:00",
            "owner_user_id": 1,
            "domain_names": ["redirect.example.test"],
            "forward_domain_name": "dest.example.test",
            "forward_scheme": "auto",
            "forward_http_code": 302,
            "preserve_path": True,
            "certificate_id": 0,
            "ssl_forced": False,
            "hsts_enabled": False,
            "hsts_subdomains": False,
            "http2_support": False,
            "block_exploits": False,
            "advanced_config": "synthetic private configuration",
        }
        before = RedirectionHostControl.from_json(data)
        after = RedirectionHostControl.from_json(
            {**data, "enabled": False, "modified_on": "2026-01-01 00:00:01"}
        )
        self.assertEqual(before.identity, after.identity)
        self.assertNotEqual(before.revision, after.revision)
        self.assertNotIn("synthetic private configuration", repr(before))
        for fields in (
            {"forward_http_code": 301},
            {"preserve_path": False},
            {"owner_user_id": 2},
            {"advanced_config": ""},
            {"created_on": "2026-01-01 00:00:01"},
        ):
            self.assertNotEqual(
                before.identity,
                RedirectionHostControl.from_json({**data, **fields}).identity,
            )
        for key in (
            "created_on",
            "modified_on",
            "enabled",
            "forward_domain_name",
            "advanced_config",
            "block_exploits",
        ):
            with self.subTest(key=key), self.assertRaises(InvalidResponse):
                RedirectionHostControl.from_json({**data, key: None})

    def test_stream_control_identity_and_validation(self):
        data = {
            "id": 7,
            "owner_user_id": 1,
            "created_on": "2026-01-01 00:00:00",
            "modified_on": "2026-01-01 00:00:00",
            "incoming_port": 12345,
            "forwarding_host": "target.test",
            "forwarding_port": 80,
            "tcp_forwarding": True,
            "udp_forwarding": False,
            "enabled": True,
            "certificate_id": 0,
            "meta": {"nginx_online": True, "private": "synthetic"},
        }
        actual = StreamControl.from_json(data)
        self.assertTrue(actual.host.nginx_online)
        self.assertNotIn("synthetic", repr(actual))
        self.assertEqual(
            actual.identity,
            StreamControl.from_json({**data, "enabled": False}).identity,
        )
        for changes in (
            {"incoming_port": 12346},
            {"forwarding_port": 81},
            {"udp_forwarding": True},
            {"owner_user_id": 2},
        ):
            self.assertNotEqual(
                actual.identity, StreamControl.from_json({**data, **changes}).identity
            )
        for changes in (
            {"incoming_port": 0},
            {"forwarding_port": 65536},
            {"tcp_forwarding": "true"},
            {"created_on": None},
        ):
            with self.assertRaises(InvalidResponse):
                StreamControl.from_json({**data, **changes})
        self.assertEqual(resource_identity("entry", "stream", 7), "entry:stream:7")
        with self.assertRaises(InvalidResponse):
            parse_inventory([data, data], Stream)

    def test_inventory_is_atomic(self):
        with self.assertRaises(InvalidResponse):
            parse_inventory([{"id": 1}, {"id": "wrong"}], ProxyHost)
        with self.assertRaises(InvalidResponse):
            parse_inventory([{"id": 1}, {"id": 1}], ProxyHost)
        with self.assertRaises(InvalidResponse):
            parse_inventory({"results": []}, ProxyHost)
        self.assertEqual(parse_inventory([], ProxyHost), ())

    def test_certificate_ignores_sensitive_data(self):
        cert = Certificate.from_json(
            {
                "id": 3,
                "nice_name": "Example",
                "domain_names": ["example.test"],
                "provider": "letsencrypt",
                "expires_on": "2030-01-02T03:04:05.000Z",
                "meta": {
                    "certificate_key": "test-key-not-real",
                    "dns_provider_credentials": "test-credential-not-real",
                },
                "extra": "ignored",
            }
        )
        self.assertEqual(cert.expires_on, datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC))
        self.assertEqual(
            set(asdict(cert)),
            {"id", "nice_name", "domain_names", "provider", "expires_on"},
        )
        self.assertNotIn("test-key-not-real", repr(cert))

    def test_certificate_sql_expiry_from_npm(self):
        payload = {
            "id": 1,
            "nice_name": "Local test wildcard",
            "domain_names": ["mkcert"],
            "provider": "other",
            "expires_on": "2029-03-31 09:26:16",
        }
        (cert,) = parse_inventory([payload], Certificate, product="npm")
        self.assertEqual(cert.expires_on, datetime(2029, 3, 31, 9, 26, 16, tzinfo=UTC))
        self.assertEqual(cert.domain_names, ("mkcert",))
        self.assertEqual(cert.provider, "other")
        # A supplied NPMplus zone never changes NPM's UTC contract.
        (other,) = parse_inventory(
            [payload],
            Certificate,
            product="npm",
            certificate_timezone=ZoneInfo("Europe/Berlin"),
        )
        self.assertEqual(other, cert)
        # No timezone relaxation for token expiration or other API timestamps.
        with self.assertRaises(InvalidResponse):
            timestamp(payload["expires_on"])

    def test_npmplus_expiry_uses_explicit_container_timezone(self):
        zone = ZoneInfo("Europe/Berlin")
        for value, expected in (
            ("2027-01-07 17:08:30", datetime(2027, 1, 7, 16, 8, 30, tzinfo=UTC)),
            ("2027-07-07 17:08:30", datetime(2027, 7, 7, 15, 8, 30, tzinfo=UTC)),
            ("2027-03-28 02:30:00", None),  # DST gap
            ("2027-10-31 02:30:00", None),  # DST fold
        ):
            with self.subTest(value=value):
                payload = {
                    "id": 2,
                    "domain_names": ["test.example.test"],
                    "provider": "letsencrypt",
                    "expires_on": value,
                }
                (cert,) = parse_inventory(
                    [payload], Certificate, product="npmplus", certificate_timezone=zone
                )
                self.assertEqual(cert.expires_on, expected)
                self.assertIs(cert.renewable, expected is not None)
                (unknown,) = parse_inventory([payload], Certificate, product="npmplus")
                self.assertIsNone(unknown.expires_on)
                self.assertFalse(unknown.renewable)
                self.assertEqual(unknown.renewal_identity, cert.renewal_identity)
        explicit = Certificate.from_json(
            {"id": 2, "expires_on": "2027-01-07T17:08:30+01:00"},
            product="npmplus",
        )
        self.assertEqual(
            explicit.expires_on, datetime(2027, 1, 7, 16, 8, 30, tzinfo=UTC)
        )

    def test_ambiguous_certificate_expiry_is_rejected(self):
        for value in (
            "2030-01-02T03:04:05",
            "2030-01-02",
            "2030-02-31 03:04:05",
            "not a date",
            1800000000,
        ):
            with self.subTest(value=value), self.assertRaises(InvalidResponse):
                Certificate.from_json({"id": 1, "expires_on": value})
        self.assertIsNone(Certificate.from_json({"id": 1}).expires_on)

    def test_explicit_certificate_timezone_is_preserved(self):
        cert = Certificate.from_json(
            {"id": 1, "expires_on": "2029-03-31T11:26:16+02:00"}
        )
        self.assertEqual(cert.expires_on, datetime(2029, 3, 31, 9, 26, 16, tzinfo=UTC))

    def test_identity_survives_rename_and_distinguishes_instances(self):
        old = ProxyHost.from_json({"id": 9, "domain_names": ["old.example.test"]})
        new = ProxyHost.from_json({"id": 9, "domain_names": ["new.example.test"]})
        uid = resource_identity("entry-a", "proxy_host", old.id)
        self.assertEqual(uid, resource_identity("entry-a", "proxy_host", new.id))
        self.assertNotEqual(uid, resource_identity("entry-b", "proxy_host", new.id))
        self.assertNotEqual(uid, resource_identity("entry-a", "certificate", new.id))


class DeadHostModelTests(unittest.TestCase):
    def test_inventory_and_control_identity(self):
        payload = {
            "id": 3,
            "enabled": 1,
            "domain_names": ["404.example.test"],
            "certificate_id": 0,
            "ssl_forced": 0,
            "hsts_enabled": 0,
            "hsts_subdomains": 0,
            "http2_support": 0,
            "created_on": "2026-01-01 10:00:00",
            "modified_on": "2026-01-01 10:01:00",
            "owner_user_id": 1,
            "advanced_config": "private",
            "meta": {"nginx_online": True, "private": "do-not-export"},
        }
        host = DeadHost.from_json(payload)
        self.assertTrue(host.enabled)
        self.assertTrue(host.nginx_online)
        self.assertNotIn("private", repr(host))
        self.assertIsNone(DeadHost.from_json({"id": 4}).enabled)
        control = DeadHostControl.from_json(payload)
        self.assertNotIn("private", repr(control))
        self.assertEqual(
            control.identity,
            DeadHostControl.from_json({**payload, "enabled": 0}).identity,
        )
        self.assertNotEqual(
            control.identity,
            DeadHostControl.from_json({**payload, "advanced_config": ""}).identity,
        )
        with self.assertRaises(InvalidResponse):
            DeadHostControl.from_json({"id": 3, "enabled": False})
        with self.assertRaises(InvalidResponse):
            parse_inventory([payload, payload], DeadHost)
        self.assertNotEqual(
            resource_identity("e", "dead_host", 3),
            resource_identity("e", "proxy_host", 3),
        )
