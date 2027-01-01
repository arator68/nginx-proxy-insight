"""Regression tests for health evidence, incident state and time accounting."""

import unittest
from dataclasses import replace

from custom_components.nginx_proxy_insight.dead_host_probe import (
    DeadHostObservation,
    DeadHostTarget,
)
from custom_components.nginx_proxy_insight.health import HealthMonitor, build_group
from custom_components.nginx_proxy_insight.models import (
    DeadHost,
    ProxyHost,
    RedirectionHost,
    Stream,
)
from custom_components.nginx_proxy_insight.monitoring import (
    CONF_FAILURE_COUNT,
    CONF_HOST_SETTINGS,
    CONF_MAINTENANCE,
    CONF_MAINTENANCE_NPM,
    CONF_SLOW_RESPONSE_MS,
    MonitoringSettings,
    with_host_options,
)
from custom_components.nginx_proxy_insight.probe import (
    HostObservation,
    HttpResult,
    ProbeTarget,
)
from custom_components.nginx_proxy_insight.redirection_probe import (
    RedirectionObservation,
    RedirectionTarget,
)
from custom_components.nginx_proxy_insight.stream_probe import (
    StreamObservation,
    StreamTarget,
)


def host(resource_id=3, enabled=True):
    return ProxyHost.from_json(
        {
            "id": resource_id,
            "domain_names": [f"host-{resource_id}.example.test"],
            "forward_host": "upstream.example.test",
            "forward_port": 8080,
            "forward_scheme": "http",
            "enabled": enabled,
            "certificate_id": 0,
        }
    )


class HealthTests(unittest.TestCase):
    def setUp(self):
        self.monitor = HealthMonitor()
        self.host = host()
        self.hosts = {3: self.host}
        self.now = 1800000000

    def observation(self, http=True, tcp=True, latency=20, status=200):
        return HostObservation(
            ProbeTarget.from_host(self.host), HttpResult(http, status, latency), tcp
        )

    def update(
        self,
        observation=None,
        *,
        advance=60,
        api=True,
        probes=True,
        threshold=1000,
        failure_count=1,
        overrides=None,
        sample=True,
        inventory=True,
    ):
        self.now += advance
        self.monitor.update(
            self.hosts if api else None,
            {3: observation} if observation is not None else {},
            probes_enabled=probes,
            settings=MonitoringSettings(threshold, failure_count, overrides or {}),
            now=self.now,
            max_gap=90,
            inventory_sample=inventory,
            probe_sample=sample,
        )
        return self.monitor.view

    def test_priority_and_distinct_counts(self):
        self.hosts[4] = host(4, False)
        self.hosts[5] = host(5)
        view = self.update(self.observation(False, False, 10, 502))
        self.assertEqual(view["state"], "problem")
        self.assertEqual(
            view["counts"],
            {
                "healthy": 0,
                "warning": 0,
                "problem": 1,
                "unverified": 1,
                "disabled": 1,
                "monitoring_disabled": 0,
                "maintenance": 0,
            },
        )
        self.assertEqual({i["kind"] for i in view["active"]}, {"http", "tcp"})
        self.assertEqual(view["active"][0]["http_status"], 502)

    def test_tls_failure_remains_a_measured_problem_with_specific_evidence(self):
        self.host = replace(self.host, certificate_id=1)
        self.hosts = {3: self.host}
        result = HostObservation(
            ProbeTarget.from_host(self.host),
            HttpResult(False, tls_error="tls_untrusted_ca"),
            True,
        )
        view = self.update(result)
        self.assertEqual(view["state"], "problem")
        self.assertEqual(view["active"][0]["tls_error"], "tls_untrusted_ca")
        view = self.update(self.observation())
        self.assertEqual(view["state"], "healthy")
        self.assertEqual(view["recent"][0]["tls_error"], "tls_untrusted_ca")
        restored = HealthMonitor()
        restored.load(self.monitor.dump(), self.now)
        self.assertEqual(restored.recent[0].tls_error, "tls_untrusted_ca")

    def test_latency_threshold_only_successful_http(self):
        self.assertEqual(
            self.update(self.observation(latency=1000))["state"], "healthy"
        )
        view = self.update(self.observation(latency=1001))
        self.assertEqual(view["state"], "warning")
        self.assertEqual(view["active"][0]["kind"], "slow")
        self.assertEqual(
            self.update(self.observation(False, True, 1200, 502))["state"], "problem"
        )
        slow = next(i for i in self.monitor.view["active"] if i["kind"] == "slow")
        self.assertFalse(slow["confirmed"])
        view = self.update(self.observation(latency=1200), threshold=0)
        self.assertEqual(view["state"], "healthy")
        self.assertEqual(
            {i["outcome"] for i in view["recent"]},
            {"recovered", "monitoring_ended"},
        )

    def test_observed_recovery_and_no_duplicate_time(self):
        failure = self.observation(False, True, 10, 502)
        self.update(failure)
        view = self.update(failure, advance=30, sample=False)
        self.assertEqual(view["active"][0]["seconds"], 0)
        view = self.update(failure, advance=30, inventory=False)
        self.assertEqual(view["active"][0]["seconds"], 60)
        view = self.update(self.observation())
        self.assertEqual(view["active"], [])
        self.assertEqual(view["recent"][0]["seconds"], 120)
        self.assertEqual(view["recent"][0]["outcome"], "recovered")
        restored = HealthMonitor()
        restored.load(self.monitor.dump(), self.now)
        self.assertEqual(restored.recent[0].seconds, 120)

    def test_missing_and_api_failure_are_not_recovery(self):
        fail = self.observation(False, True, 10, 502)
        self.update(fail)
        self.update(fail)
        view = self.update()
        self.assertEqual(view["state"], "unverified")
        self.assertFalse(view["active"][0]["confirmed"])
        self.assertEqual(view["active"][0]["seconds"], 60)
        view = self.update(api=False)
        self.assertEqual(view["state"], "inventory_unavailable")
        self.assertTrue(all(v is None for v in view["counts"].values()))
        self.assertEqual(len(view["active"]), 2)
        self.assertEqual(view["recent"], [])
        view = self.update()
        self.assertEqual(view["state"], "unverified")
        self.assertEqual(view["recent"][0]["kind"], "api")
        self.assertEqual(view["recent"][0]["seconds"], 60)
        view = self.update(fail)
        self.assertEqual(view["active"][0]["seconds"], 60)
        view = self.update(self.observation())
        self.assertEqual(view["recent"][0]["seconds"], 120)

    def test_restart_long_gaps_paused(self):
        fail = self.observation(False, True, 10, 502)
        self.update(fail)
        self.update(fail)
        saved = self.monitor.dump()
        self.monitor = HealthMonitor()
        self.monitor.load(saved, self.now + 3600)
        view = self.update(fail, advance=3600)
        self.assertEqual(view["active"][0]["seconds"], 60)
        view = self.update(fail, advance=600)
        self.assertEqual(view["active"][0]["seconds"], 60)
        view = self.update(self.observation())
        self.assertEqual(view["recent"][0]["seconds"], 120)

    def test_changed_disabled_and_missing_hosts_not_recovered(self):
        fail = self.observation(False, True, 10, 502)
        self.update(fail)
        self.host = replace(self.host, domain_names=("renamed.example.test",))
        self.hosts[3] = self.host
        view = self.update(fail, sample=False)
        self.assertEqual(view["state"], "unverified")
        self.assertEqual(view["recent"][0]["outcome"], "monitoring_ended")
        self.update(self.observation(False, True, 10, 502))
        self.hosts[3] = replace(self.host, enabled=False)
        view = self.update()
        self.assertEqual(view["state"], "no_checks")
        self.assertEqual(view["counts"]["disabled"], 1)
        self.assertEqual(view["recent"][0]["outcome"], "monitoring_ended")
        self.assertEqual(view["active"], [])
        self.hosts[3] = self.host
        self.update(self.observation(False, True, 10, 502))
        self.hosts.clear()
        view = self.update()
        self.assertEqual(view["state"], "no_checks")
        self.assertEqual(view["recent"][0]["outcome"], "monitoring_ended")

    def test_no_probes_and_unknown_fields(self):
        self.assertEqual(self.update(probes=False)["state"], "monitoring_disabled")
        self.assertEqual(self.update(self.observation(tcp=None))["state"], "unverified")
        self.assertEqual(self.update(self.observation(tcp=False))["state"], "warning")
        self.hosts[3] = replace(self.host, enabled=None)
        view = self.update()
        self.assertEqual(view["state"], "unverified")
        self.assertFalse(view["active"][0]["confirmed"])

    def test_bounded_history_and_malformed_storage(self):
        for _ in range(60):
            self.update(self.observation(False, True, 10, 502))
            self.update(self.observation())
        self.assertEqual(len(self.monitor.recent), 50)
        saved = self.monitor.dump()
        saved["recent"].extend([None, {}, {"kind": "api"}])
        restored = HealthMonitor()
        restored.load(saved, self.now)
        self.assertEqual(len(restored.recent), 50)
        self.update(self.observation(), advance=31 * 86400)
        self.assertEqual(self.monitor.recent, [])

    def test_confirmation_requires_fresh_consecutive_samples(self):
        fail = self.observation(False, True, 20, 502)
        view = self.update(fail, failure_count=3)
        self.assertEqual(view["state"], "unverified")
        self.assertIsNone(view["hosts"]["3"]["problem"])
        self.assertEqual(view["active"], [])
        self.update(fail, failure_count=3, sample=False, advance=30)
        self.update(fail, failure_count=3, advance=30)
        view = self.update(fail, failure_count=3)
        self.assertEqual(view["state"], "problem")
        self.assertTrue(view["hosts"]["3"]["problem"])
        self.assertEqual(view["active"][0]["seconds"], 120)
        view = self.update(self.observation(), failure_count=3)
        self.assertEqual(view["state"], "healthy")
        self.assertFalse(view["hosts"]["3"]["problem"])
        self.assertEqual(view["recent"][0]["seconds"], 180)

    def test_pending_failure_breaks_on_missing_success_gap_or_restart(self):
        fail = self.observation(False, True, 20, 502)
        for break_kind in ("missing", "recovered", "api", "gap", "restart", "target"):
            with self.subTest(break_kind=break_kind):
                self.monitor = HealthMonitor()
                self.host = host()
                self.hosts = {3: self.host}
                fail = self.observation(False, True, 20, 502)
                self.update(fail, failure_count=2)
                if break_kind == "missing":
                    self.update(failure_count=2)
                elif break_kind == "recovered":
                    self.update(self.observation(), failure_count=2)
                elif break_kind == "api":
                    self.update(api=False, failure_count=2)
                elif break_kind == "restart":
                    saved = self.monitor.dump()
                    self.monitor = HealthMonitor()
                    self.monitor.load(saved, self.now)
                elif break_kind == "target":
                    self.host = replace(self.host, forward_port=8000)
                    self.hosts[3] = self.host
                    self.update(failure_count=2, sample=False)
                    fail = self.observation(False, True, 20, 502)
                view = self.update(
                    fail, failure_count=2, advance=200 if break_kind == "gap" else 60
                )
                self.assertEqual(view["state"], "unverified")
                self.assertEqual(view["active"], [])

    def test_policy_overrides_and_independent_warnings(self):
        overrides = {"3": {CONF_SLOW_RESPONSE_MS: 50, CONF_FAILURE_COUNT: 2}}
        slow = self.observation(latency=60)
        view = self.update(slow, failure_count=3, overrides=overrides)
        self.assertIsNone(view["hosts"]["3"]["warning"])
        view = self.update(slow, failure_count=3, overrides=overrides)
        self.assertTrue(view["hosts"]["3"]["warning"])
        self.assertFalse(view["hosts"]["3"]["problem"])
        self.assertEqual(view["state"], "warning")
        self.assertEqual(view["active"][0]["kind"], "slow")
        self.assertEqual(view["hosts"]["3"]["threshold_ms"], 50)
        self.assertEqual(view["hosts"]["3"]["failure_count"], 2)
        overrides["3"][CONF_SLOW_RESPONSE_MS] = 100
        view = self.update(slow, failure_count=3, overrides=overrides)
        self.assertFalse(view["hosts"]["3"]["warning"])
        self.assertEqual(view["recent"][0]["outcome"], "monitoring_ended")

    def test_maintenance_is_not_recovery(self):
        fail = self.observation(False, False, 10, 502)
        self.update(fail)
        view = self.update(fail, overrides={"3": {CONF_MAINTENANCE: True}})
        self.assertEqual(view["state"], "no_checks")
        self.assertEqual(view["hosts"]["3"]["state"], "maintenance")
        self.assertEqual(view["counts"]["maintenance"], 1)
        self.assertIsNone(view["hosts"]["3"]["problem"])
        self.assertIsNone(view["hosts"]["3"]["warning"])
        self.assertEqual(view["active"], [])
        self.assertEqual(view["recent"][0]["outcome"], "monitoring_ended")
        view = self.update(fail, failure_count=2)
        self.assertEqual(view["active"], [])
        self.assertEqual(view["state"], "unverified")

    def test_retired_monitoring_flag_does_not_hide_hosts(self):
        options = {
            CONF_HOST_SETTINGS: {
                "3": {
                    "host_monitoring": False,
                    CONF_SLOW_RESPONSE_MS: 50,
                    CONF_FAILURE_COUNT: 3,
                    CONF_MAINTENANCE_NPM: True,
                },
                "4": {"host_monitoring": False, CONF_MAINTENANCE: True},
            },
        }
        settings = MonitoringSettings.from_options(options)
        self.assertEqual(settings.host(3).mode, "active")
        self.assertEqual(settings.host(3).threshold, 50)
        self.assertEqual(settings.host(3).failure_count, 3)
        self.assertTrue(settings.host(3).maintenance_npm)
        self.assertEqual(settings.host(4).mode, "maintenance")
        self.assertEqual(set(settings.monitored_hosts({3: host(3), 4: host(4)})), {3})
        form = settings.host_form(3)
        self.assertNotIn("host_monitoring", form)
        updated = with_host_options(options, 3, form)
        self.assertEqual(updated[CONF_HOST_SETTINGS]["3"], form)
        self.assertEqual(
            updated[CONF_HOST_SETTINGS]["4"], options[CONF_HOST_SETTINGS]["4"]
        )
        view = self.update(self.observation(), overrides=options[CONF_HOST_SETTINGS])
        self.assertEqual(view["hosts"]["3"]["state"], "healthy")
        self.assertEqual(view["counts"]["monitoring_disabled"], 0)

    def test_defaults_override_inheritance_and_instance_isolation(self):
        options = {
            CONF_SLOW_RESPONSE_MS: 400,
            CONF_FAILURE_COUNT: 3,
            CONF_HOST_SETTINGS: {
                "3": {CONF_SLOW_RESPONSE_MS: 0, CONF_FAILURE_COUNT: 0},
                "4": {CONF_MAINTENANCE: True},
                "5": {"host_monitoring": False},
                "6": {CONF_SLOW_RESPONSE_MS: "invalid", CONF_FAILURE_COUNT: True},
            },
        }
        settings = MonitoringSettings.from_options(options)
        self.assertEqual(settings.host(3).threshold, 0)
        self.assertEqual(settings.host(3).failure_count, 3)
        self.assertEqual(settings.host(6).threshold, 400)
        self.assertEqual(settings.host(6).failure_count, 3)
        self.assertEqual(settings.host_form(4)[CONF_SLOW_RESPONSE_MS], -1)
        self.assertEqual(settings.host_form(4)[CONF_FAILURE_COUNT], 0)
        self.assertEqual(
            set(settings.monitored_hosts({i: host(i) for i in range(3, 7)})), {3, 5, 6}
        )
        self.assertEqual(MonitoringSettings().host(4).mode, "active")


class AllResourceHealthTests(unittest.TestCase):
    """Independent clocks and overlapping resource IDs share one health overview."""

    def setUp(self):
        self.monitor = HealthMonitor()
        self.now = 1800000000
        self.settings = MonitoringSettings()
        self.hosts = {i: host(i) for i in range(3, 8)}
        self.proxy = {
            i: HostObservation(
                ProbeTarget.from_host(h), HttpResult(True, 200, 15), True
            )
            for i, h in self.hosts.items()
        }
        self.redirect = RedirectionHost.from_json(
            {
                "id": 3,
                "domain_names": ["redirect.example.test"],
                "forward_domain_name": "destination.example.test",
                "forward_http_code": 301,
                "forward_scheme": "http",
                "preserve_path": True,
                "certificate_id": 0,
                "enabled": True,
            }
        )
        self.stream = Stream.from_json(
            {
                "id": 3,
                "incoming_port": 19080,
                "forwarding_host": "upstream.example.test",
                "forwarding_port": 5000,
                "tcp_forwarding": True,
                "udp_forwarding": False,
                "enabled": True,
                "certificate_id": 0,
            }
        )
        self.dead = DeadHost.from_json(
            {
                "id": 3,
                "domain_names": ["404.example.test"],
                "enabled": True,
                "certificate_id": 0,
            }
        )
        self.records = {
            "redirection_host": {3: self.redirect},
            "stream": {3: self.stream},
            "dead_host": {3: self.dead},
        }
        self.results = {
            "redirection_host": {
                3: RedirectionObservation(
                    RedirectionTarget.from_host(self.redirect), True, 301, 8
                )
            },
            "stream": {
                3: StreamObservation(
                    StreamTarget.from_host(self.stream, "npm.example.test"),
                    False,
                    None,
                    True,
                )
            },
            "dead_host": {
                3: DeadHostObservation(
                    DeadHostTarget.from_host(self.dead), True, 404, 5
                )
            },
        }

    def update(self, fresh=None, *, paused=(), off=(), api=True):
        self.now += 60
        fresh = set(("proxy_host", *self.records)) if fresh is None else fresh
        groups = {
            kind: build_group(
                kind,
                records if api else None,
                self.results[kind],
                settings=self.settings,
                probes_enabled=kind not in off,
                probe_sample=kind in fresh,
                max_gap=90,
                maintenance=frozenset({3}) if kind in paused else frozenset(),
                listener_host="npm.example.test",
            )
            for kind, records in self.records.items()
        }
        self.monitor.update(
            self.hosts if api else None,
            self.proxy,
            settings=self.settings,
            probes_enabled="proxy_host" not in off,
            probe_sample="proxy_host" in fresh,
            inventory_sample=True,
            now=self.now,
            max_gap=90,
            extra_groups=groups,
        )
        return self.monitor.view

    def test_dashboard_example_all_four_types(self):
        view = self.update()
        self.assertEqual(view["state"], "problem")
        self.assertEqual(view["counts"]["healthy"], 7)
        self.assertEqual(view["counts"]["problem"], 1)
        self.assertEqual(sum(view["counts"].values()), 8)
        self.assertEqual(view["active"][0]["kind"], "listener_tcp")
        self.assertEqual(view["active"][0]["resource_type"], "stream")
        self.assertEqual(view["groups"]["dead_host"]["hosts"]["3"]["state"], "healthy")
        self.assertEqual(view["hosts"]["3"]["state"], "healthy")

    def test_independent_confirmation_and_incident_keys(self):
        self.settings = MonitoringSettings(threshold=1000, failure_count=2)
        self.proxy[3] = replace(self.proxy[3], tcp_reachable=False)
        self.results["stream"][3] = replace(
            self.results["stream"][3],
            reachable=True,
            response_ms=10,
            target_reachable=False,
        )
        self.update()
        view = self.update({"proxy_host"})
        self.assertEqual(view["counts"]["warning"], 1)
        self.assertEqual(view["counts"]["unverified"], 1)
        # Keep the second stream sample within its own observation interval.
        self.now -= 60
        view = self.update({"stream"})
        self.assertEqual(view["counts"]["warning"], 2)
        self.assertEqual(
            {(i["resource_type"], i["kind"]) for i in view["active"]},
            {("proxy_host", "tcp"), ("stream", "tcp")},
        )
        self.proxy[3] = replace(self.proxy[3], tcp_reachable=True)
        view = self.update({"proxy_host"})
        self.assertEqual(view["counts"]["warning"], 1)
        self.assertEqual(view["active"][0]["resource_type"], "stream")
        self.assertEqual(view["active"][0]["seconds"], 60)

    def test_wrong_expected_responses_and_successful_latency(self):
        self.results["redirection_host"][3] = replace(
            self.results["redirection_host"][3], matches=False, status=200
        )
        self.results["dead_host"][3] = replace(
            self.results["dead_host"][3], matches=False, status=200
        )
        view = self.update()
        self.assertEqual(view["counts"]["problem"], 3)
        self.assertEqual(
            {i["kind"] for i in view["active"]},
            {"listener_tcp", "redirection", "dead_host"},
        )
        self.results["redirection_host"][3] = replace(
            self.results["redirection_host"][3],
            matches=True,
            status=301,
            response_ms=1500,
        )
        self.results["dead_host"][3] = replace(
            self.results["dead_host"][3], matches=True, status=404
        )
        self.results["stream"][3] = replace(
            self.results["stream"][3], reachable=True, response_ms=1300
        )
        view = self.update()
        self.assertEqual(view["state"], "warning")
        self.assertEqual(view["counts"]["warning"], 2)
        self.settings = MonitoringSettings(threshold=0)
        self.assertEqual(self.update()["counts"]["healthy"], 8)

    def test_maintenance_partial_inventory_and_unsupported_probe(self):
        self.update()
        view = self.update(set(), paused=("stream",))
        self.assertEqual(view["counts"]["maintenance"], 1)
        self.assertEqual(view["state"], "healthy")
        self.assertEqual(view["recent"][0]["outcome"], "monitoring_ended")
        self.records["stream"][3] = replace(self.stream, tcp_forwarding=False)
        view = self.update()
        self.assertEqual(view["counts"]["unverified"], 1)
        self.assertEqual(view["state"], "unverified")
        self.records["stream"] = None
        view = self.update()
        self.assertEqual(view["unavailable_groups"], ["stream"])
        self.assertEqual(view["counts"]["healthy"], 7)
        self.assertEqual(view["state"], "unverified")
        view = self.update(api=False)
        self.assertEqual(view["state"], "inventory_unavailable")
        self.assertTrue(all(v is None for v in view["counts"].values()))

    def test_probe_disabled_is_not_green(self):
        view = self.update(off=("stream",))
        self.assertEqual(view["counts"]["monitoring_disabled"], 1)
        self.assertEqual(view["counts"]["healthy"], 7)
        self.assertEqual(view["state"], "unverified")

    def test_old_proxy_incident_storage_remains_compatible(self):
        self.proxy[3] = replace(self.proxy[3], tcp_reachable=False)
        self.update()
        saved = self.monitor.dump()
        for item in saved["active"]:
            if item["resource_type"] == "proxy_host":
                del item["resource_type"]
        self.monitor = HealthMonitor()
        self.monitor.load(saved, self.now)
        view = self.update()
        self.assertEqual(len(view["active"]), 2)
        self.assertEqual(view["recent"], [])
        self.assertEqual(
            {i["resource_type"] for i in view["active"]}, {"proxy_host", "stream"}
        )
