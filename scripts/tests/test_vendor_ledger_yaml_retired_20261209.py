"""YAML 台帳の廃止後: 環境変数なしの保存で、既定の YAML を作り直さない。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis_kurashift_mgmt_vendor_list as mgmt_list  # noqa: E402
import jarvis_kurashift_vendor_list as re_list  # noqa: E402


class RetiredYamlTest(unittest.TestCase):
    def test_save_does_not_recreate_default_yaml(self):
        for mod in (re_list, mgmt_list):
            with self.subTest(mod=mod.__name__), tempfile.TemporaryDirectory() as d:
                missing = Path(d) / "ledger.yaml"
                with mock.patch.dict(os.environ, {"JARVIS_VENDOR_LEDGER_BACKEND": ""}), \
                        mock.patch.object(mod, "LIST_PATH", missing), \
                        mock.patch.object(mod, "_DEFAULT_LIST_PATH", missing):
                    with self.assertRaises(RuntimeError):
                        mod.save_list({"settings": {}, "vendors": []})
                self.assertFalse(missing.exists())

    def test_save_to_explicit_path_still_works(self):
        for mod in (re_list, mgmt_list):
            with self.subTest(mod=mod.__name__), tempfile.TemporaryDirectory() as d:
                out = Path(d) / "export.yaml"
                mod.save_list({"settings": {}, "vendors": []}, out)
                self.assertTrue(out.is_file())


if __name__ == "__main__":
    unittest.main()
