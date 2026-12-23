import copy
import json
import tempfile
import unittest
from pathlib import Path

import sync_script


class SyncScriptTests(unittest.TestCase):
    def test_validate_rejects_invalid_payload(self) -> None:
        payload = copy.deepcopy(sync_script._default_fallback_payload())

        payload["sar"]["unitsOnDuty"] = 999
        payload["sar"]["safetyYtd"] = -1
        payload["vesselsSummary"] = {"total": 10, "isscIssued": 11}

        errors = sync_script.validate_dashboard_payload(payload)
        self.assertTrue(any("unitsOnDuty" in error for error in errors))
        self.assertTrue(any("negative" in error for error in errors))
        self.assertTrue(any("isscIssued" in error for error in errors))

    def test_map_deduped_rows_removes_duplicate_mapped_keys(self) -> None:
        rows = [
            {"id": "one", "name": "Порт"},
            {"id": "ONE", "name": "Дублікат"},
            {"id": "", "name": "Без ідентифікатора"},
        ]

        result = sync_script._map_deduped_rows(
            rows,
            lambda row: {"id": row["id"], "name": row["name"]},
            lambda item: str(item["id"]),
        )

        self.assertEqual([{"id": "one", "name": "Порт"}], result)

    def test_sync_data_writes_valid_json_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            json_path = Path(tmp_dir) / "dashboard-data.json"

            payload, mode = sync_script.sync_data(json_path)
            written = json.loads(json_path.read_text(encoding="utf-8"))

            self.assertEqual(payload, written)
            self.assertIn(mode, {"dataport-only", "local-fallback"})
            self.assertFalse(json_path.with_name(json_path.name + ".tmp").exists())
            self.assertEqual([], sync_script.validate_dashboard_payload(written))


if __name__ == "__main__":
    unittest.main()
