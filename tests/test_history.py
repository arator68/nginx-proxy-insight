"""Regression coverage for observed-time history, gaps and persistence."""

import unittest

from custom_components.nginx_proxy_insight.history import (
    HOUR,
    RETENTION_HOURS,
    Bucket,
    HostHistory,
)

START = 500_000 * HOUR


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.history = HostHistory("a" * 64)

    def test_first_sample_has_no_time_coverage(self):
        self.history.observe(START, True, 12.5, 90)
        view = self.history.view(START)
        for period in view["periods"].values():
            self.assertIsNone(period["availability"])
            self.assertEqual(period["observed_seconds"], 0)
            self.assertEqual(period["checks"], 1)
            self.assertIsNone(period["downtime_seconds"])
            self.assertEqual(period["outages"], 0)
        self.assertEqual(view["latency"][-1]["response_ms"], 12.5)
        self.assertIsNone(view["latency"][0]["response_ms"])

    def test_failure_and_recovery(self):
        for offset, reachable, latency in (
            (0, True, 20),
            (60, False, 10),
            (120, False, None),
            (180, True, 30),
        ):
            self.history.observe(START + offset, reachable, latency, 90)
        view = self.history.view(START + 180)
        for period in view["periods"].values():
            self.assertEqual(period["availability"], 33.33)
            self.assertEqual(period["observed_seconds"], 180)
            self.assertEqual(period["downtime_seconds"], 120)
            self.assertEqual(period["checks"], 4)
            self.assertEqual(period["outages"], 1)
        self.assertEqual(view["last_outage_seconds"], 120)
        self.assertEqual(view["latency"][-1]["response_ms"], 20.0)
        self.assertEqual(view["latency"][-1]["failed_checks"], 2)

    def test_unknown_and_long_gaps_not_counted(self):
        self.history.observe(START, False, None, 90)
        self.history.observe(START + 60, None, None, 90)
        self.history.observe(START + 120, True, 50, 90)
        self.history.observe(START + 600, False, 1, 90)
        self.history.observe(START + 660, False, None, 90)
        period = self.history.view(START + 660)["periods"]["24h"]
        self.assertEqual(period["observed_seconds"], 60)
        self.assertEqual(period["downtime_seconds"], 60)
        self.assertEqual(period["availability"], 0)
        self.assertEqual(period["outages"], 2)
        self.assertEqual(period["checks"], 4)

    def test_hour_boundary(self):
        self.history.observe(START + HOUR - 30, False, 14, 90)
        self.history.observe(START + HOUR + 30, True, 18, 90)
        self.assertEqual(self.history.buckets[START // HOUR].failed, 30)
        self.assertEqual(self.history.buckets[START // HOUR + 1].failed, 30)
        self.assertEqual(
            self.history.view(START + HOUR + 30)["periods"]["24h"]["downtime_seconds"],
            60,
        )

    def test_restart_preserves_history_but_not_continuity(self):
        self.history.observe(START, False, 11, 90)
        self.history.observe(START + 60, False, 15, 90)
        restored = HostHistory.load(self.history.dump(), START + 65)
        self.assertIsNotNone(restored)
        self.assertIsNone(restored.previous)
        self.assertIsNone(restored.outage_start)
        restored.observe(START + 70, True, 10, 90)
        view = restored.view(START + 70)
        self.assertEqual(view["periods"]["24h"]["downtime_seconds"], 60)
        self.assertEqual(view["periods"]["24h"]["checks"], 3)
        self.assertEqual(view["last_outage_seconds"], 60)

    def test_rolling_retention(self):
        for hours in (0, 1, 24, 168, RETENTION_HOURS):
            self.history.observe(START + hours * HOUR, True, 10, 90)
        view = self.history.view(START + RETENTION_HOURS * HOUR)
        self.assertEqual(view["periods"]["30d"]["checks"], 4)
        self.assertEqual(view["periods"]["7d"]["checks"], 1)
        self.assertEqual(view["periods"]["24h"]["checks"], 1)
        self.assertNotIn(START // HOUR, self.history.buckets)
        self.assertLessEqual(len(self.history.buckets), RETENTION_HOURS)

    def test_malformed_storage(self):
        self.assertIsNone(HostHistory.load({"buckets": []}, START))
        self.assertIsNone(Bucket.load([60, 90, 1, 1, 1, 1, 12]))
        self.assertIsNone(Bucket.load([60, 0, 1, 2, 1, 1, 12]))
        self.assertIsNone(Bucket.load([60, 0, 1, 0, 0, 1, float("nan")]))
        restored = HostHistory.load(
            {
                "fingerprint": "a" * 64,
                "buckets": {
                    str(START // HOUR): [60, 0, 1, 0, 0, 1, 12],
                    "invalid": [1, 2],
                    str(START // HOUR - RETENTION_HOURS): [60, 0, 1, 0, 0, 1, 12],
                },
            },
            START,
        )
        self.assertEqual(len(restored.buckets), 1)
