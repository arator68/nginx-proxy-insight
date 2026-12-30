"""Regression tests for the stable-release package guard."""

import json
import tempfile
import unittest
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from scripts.verify_release import verify_release


class ReleasePackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.archive = Path(self.temp.name) / "nginx_proxy_insight.zip"

    def package(self, *, version="0.1.0", domain="nginx_proxy_insight", prefix=""):
        with ZipFile(self.archive, "w") as archive:
            archive.writestr(prefix + "__init__.py", "")
            archive.writestr(
                prefix + "manifest.json",
                json.dumps({"domain": domain, "version": version}),
            )

    def test_exact_stable_version(self):
        self.package()
        self.assertEqual(verify_release(self.archive, "0.1.0"), "0.1.0")

    def test_development_version(self):
        self.package(version="0.1.0-dev.2")
        with self.assertRaises(ValueError):
            verify_release(self.archive, "0.1.0")
        with self.assertRaises(ValueError):
            verify_release(self.archive, "0.1.0-dev.2")

    def test_wrong_version(self):
        self.package()
        with self.assertRaises(ValueError):
            verify_release(self.archive, "0.2.0")

    def test_wrong_domain(self):
        self.package(domain="other_integration")
        with self.assertRaises(ValueError):
            verify_release(self.archive, "0.1.0")

    def test_nested_package(self):
        self.package(prefix="custom_components/nginx_proxy_insight/")
        with self.assertRaises(ValueError):
            verify_release(self.archive, "0.1.0")

    def test_invalid_archive(self):
        self.archive.write_bytes(b"not a zip")
        with self.assertRaises(BadZipFile):
            verify_release(self.archive, "0.1.0")
