"""Regression tests for health evidence, incident state and time accounting."""

import unittest
from dataclasses import replace

from custom_components.nginx_proxy_insight.health import HealthMonitor
from custom_components.nginx_proxy_insight.models import ProxyHost
from custom_components.nginx_proxy_insight.probe import (
    HostObservation,
    HttpResult,
    ProbeTarget,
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
        sample=True,
        inventory=True,
    ):
        self.now += advance
        self.monitor.update(
            self.hosts if api else None,
            {3: observation} if observation is not None else {},
            probes_enabled=probes,
            threshold=threshold,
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
            {"healthy": 0, "warning": 0, "problem": 1, "unverified": 1, "disabled": 1},
        )
        self.assertEqual({i["kind"] for i in view["active"]}, {"http", "tcp"})
        self.assertEqual(view["active"][0]["http_status"], 502)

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
        self.assertEqual(
            self.update(self.observation(tcp=None))["state"], "unverified"
        )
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
