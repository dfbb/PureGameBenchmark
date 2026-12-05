"""Packaging and entry-point smoke tests for puregamebench."""
from __future__ import annotations

import importlib.metadata
import unittest


class TestPackaging(unittest.TestCase):
    def test_package_importable_and_versioned(self) -> None:
        import puregamebench

        self.assertIsInstance(puregamebench.__version__, str)
        self.assertTrue(puregamebench.__version__)
        self.assertEqual(puregamebench.__version__, "0.1.0")

    def test_pgb_console_script_registered(self) -> None:
        import puregamebench  # noqa: F401 - ensure package is installed first

        eps = list(importlib.metadata.entry_points(group="console_scripts").select(name="pgb"))
        self.assertEqual(len(eps), 1)
        self.assertEqual(eps[0].value, "puregamebench.cli:main")


def test_package_importable_and_versioned() -> None:
    TestPackaging().test_package_importable_and_versioned()


if __name__ == "__main__":
    unittest.main()
