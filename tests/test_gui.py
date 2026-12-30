import csv
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_SRC = str(Path(__file__).resolve().parents[1] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from PyQt6.QtWidgets import QApplication

from hid_monitor.gui import (
    CapturedEvent,
    HidMonitorWindow,
    extract_last_label,
    parse_optional_int,
    parse_scan_devices,
    render_decoded_text,
)


class TestHidGui(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv[:1])

    def setUp(self):
        self.window = HidMonitorWindow(auto_scan=False)

    def tearDown(self):
        self.window.close()

    def _sample_events(self):
        return [
            CapturedEvent("12:00:01.000", "ab", "Raw: [a b]", "ADDR 1 EP 1", "b"),
            CapturedEvent("12:00:01.100", "[CapsLock]", "Raw: [caps]", "ADDR 1 EP 1", "<CapsLock>"),
            CapturedEvent("12:00:01.200", "C", "Raw: [C]", "ADDR 1 EP 1", "C"),
            CapturedEvent("12:00:01.300", "\b \b", "Raw: [bs]", "ADDR 1 EP 1", "<Backspace>"),
            CapturedEvent("12:00:01.400", "[Ctrl+s]", "Raw: [ctrl+s]", "ADDR 1 EP 1", "Ctrl+s"),
        ]

    def test_default_view_toggles_and_retroactive_rerender(self):
        self.assertFalse(self.window.apply_backspace_cb.isChecked())
        self.assertTrue(self.window.show_special_cb.isChecked())
        self.assertFalse(self.window.hide_caps_cb.isChecked())

        for ev in self._sample_events():
            self.window.handle_captured_event(ev)

        self.assertEqual(
            self.window.decoded_edit.toPlainText(),
            "ab[CapsLock]C[Backspace][Ctrl+s]",
        )

        # Hide [CapsLock] retroactively
        self.window.hide_caps_cb.setChecked(True)
        self.assertEqual(
            self.window.decoded_edit.toPlainText(),
            "abC[Backspace][Ctrl+s]",
        )

        # Apply Backspace retroactively (skips [CapsLock] and deletes 'C')
        self.window.apply_backspace_cb.setChecked(True)
        self.assertEqual(
            self.window.decoded_edit.toPlainText(),
            "ab[Ctrl+s]",
        )

        # Even with [CapsLock] shown, Backspace skips it and deletes 'C'
        self.window.hide_caps_cb.setChecked(False)
        self.assertEqual(
            self.window.decoded_edit.toPlainText(),
            "ab[CapsLock][Ctrl+s]",
        )

        # Hide all special keys (and disables Hide [CapsLock])
        self.window.show_special_cb.setChecked(False)
        self.assertFalse(self.window.hide_caps_cb.isEnabled())
        self.assertEqual(self.window.decoded_edit.toPlainText(), "ab")

        # Matches pure render helper
        self.assertEqual(
            self.window.decoded_edit.toPlainText(),
            render_decoded_text(
                self._sample_events(),
                apply_backspace=True,
                show_special=False,
                hide_caps=True,
            ),
        )

    def test_backspace_skips_function_keys_and_capslock(self):
        chunks = [
            "test123[CapsLock]TEST123[CapsLock][CapsLock][CapsLock]test123[CapsLock]TEST[Shift+CapsLock]tewt234[F11]",
            "\b \b",
            "\b \b",
            "\b \b",
            "\b \b",
            "\b \b",
        ]
        for idx, chunk in enumerate(chunks):
            self.window.handle_captured_event(
                CapturedEvent(f"12:00:0{idx}.000", chunk, f"Raw: {idx}", "ADDR 1 EP 1", chunk)
            )

        self.window.apply_backspace_cb.setChecked(True)
        self.assertEqual(
            self.window.decoded_edit.toPlainText(),
            "test123[CapsLock]TEST123[CapsLock][CapsLock][CapsLock]test123[CapsLock]TEST[Shift+CapsLock]te[F11]",
        )

        # Also works when Backspace arrives live with Apply Backspace already checked
        self.window.handle_captured_event(
            CapturedEvent("12:00:06.000", "\b \b", "Raw: 6", "ADDR 1 EP 1", "<Backspace>")
        )
        self.assertEqual(
            self.window.decoded_edit.toPlainText(),
            "test123[CapsLock]TEST123[CapsLock][CapsLock][CapsLock]test123[CapsLock]TEST[Shift+CapsLock]t[F11]",
        )

        # Printable text stays identical when special keys are hidden
        self.window.show_special_cb.setChecked(False)
        self.assertEqual(
            self.window.decoded_edit.toPlainText(),
            "test123TEST123test123TESTt",
        )

    def test_caps_stats_events_tab_and_clear(self):
        ev = CapturedEvent(
            "12:00:01.000",
            "H",
            "ADDR 1 EP 1 | Raw: [02 00 0b 00 00 00 00 00] --> Decoded: Shift+H",
            "ADDR 1 EP 1",
            "Shift+H",
        )
        self.window.handle_captured_event(ev)
        self.window.append_event_log("[INFO] Connected")
        self.window.set_caps_lock(True)

        self.assertEqual(self.window.reports_badge.text(), "Reports: 1")
        self.assertEqual(self.window.last_key_badge.text(), "Last: Shift+H")
        self.assertEqual(self.window.endpoint_badge.text(), "ADDR 1 EP 1")
        self.assertEqual(self.window.caps_badge.text(), "CapsLock: ON")
        self.assertIn("12:00:01.000 | ADDR 1 EP 1", self.window.raw_edit.toPlainText())
        self.assertNotIn("Connected", self.window.raw_edit.toPlainText())
        self.assertIn("[INFO] Connected", self.window.events_edit.toPlainText())
        self.assertEqual(self.window.inspector_tabs.tabText(1), "Events (1)")

        self.window.clear_output()
        self.assertEqual(self.window.decoded_edit.toPlainText(), "")
        self.assertEqual(self.window.raw_edit.toPlainText(), "")
        self.assertEqual(self.window.events_edit.toPlainText(), "")
        self.assertEqual(self.window.inspector_tabs.tabText(1), "Events")
        self.assertEqual(self.window.reports_badge.text(), "Reports: 0")
        self.assertEqual(self.window.caps_badge.text(), "CapsLock: OFF")

    def test_export_txt_csv_jsonl(self):
        for ev in self._sample_events()[:2]:
            self.window.handle_captured_event(ev)

        with tempfile.TemporaryDirectory() as tmp:
            txt_path = os.path.join(tmp, "out.txt")
            csv_path = os.path.join(tmp, "out.csv")
            jsonl_path = os.path.join(tmp, "out.jsonl")

            self.window.export_to_path(txt_path)
            self.window.export_to_path(csv_path)
            self.window.export_to_path(jsonl_path)

            with open(txt_path, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "ab[CapsLock]")

            with open(csv_path, encoding="utf-8") as fh:
                rows = list(csv.reader(fh))
            self.assertEqual(rows[0], ["timestamp", "endpoint", "last_key", "decoded", "raw"])
            self.assertEqual(len(rows), 3)

            with open(jsonl_path, encoding="utf-8") as fh:
                items = [json.loads(line) for line in fh]
            self.assertEqual(len(items), 2)
            self.assertEqual(items[1]["decoded"], "[CapsLock]")

    def test_show_inspector_toggle(self):
        self.window.show_raw_cb.setChecked(False)
        self.assertTrue(self.window.inspector_tabs.isHidden())
        self.window.show_raw_cb.setChecked(True)
        self.assertFalse(self.window.inspector_tabs.isHidden())

    def test_smart_autoscroll_preserves_scrolled_up_position(self):
        for i in range(120):
            self.window.append_raw(f"line {i}\n")
        sb = self.window.raw_edit.verticalScrollBar()
        self.window.resize(900, 500)
        self.window.show()
        self.app.processEvents()

        # Simulate user scrolling to the top
        sb.setValue(0)
        self.app.processEvents()
        self.assertFalse(self.window._is_at_bottom(self.window.raw_edit))
        self.window.append_raw("new line while scrolled up\n")
        self.assertEqual(sb.value(), 0)

    def test_syntax_highlighter_attached(self):
        self.assertIsNotNone(self.window._highlighter)
        self.window.append_decoded("abc[Ctrl+a][CapsLock][Backspace][F1]<Key: 0x99>")
        self.app.processEvents()
        block = self.window.decoded_edit.document().firstBlock()
        self.assertGreater(len(block.layout().formats()), 0)

    def test_helpers(self):
        self.assertIsNone(parse_optional_int("  ", "Address"))
        self.assertEqual(parse_optional_int("37", "Address"), 37)
        with self.assertRaises(ValueError):
            parse_optional_int("-1", "Address")
        self.assertEqual(
            extract_last_label("ADDR 1 EP 1 | Raw: [02 00 04 00 00 00 00 00] --> Decoded: Shift+A\n"),
            "Shift+A",
        )
        scan_out = (
            "The following devices were found:\n"
            "fx2lafw - Saleae Logic with 8 channels: D0 D1 D2 D3 D4 D5 D6 D7\n"
        )
        self.assertEqual(
            parse_scan_devices(scan_out),
            ["fx2lafw - Saleae Logic with 8 channels: D0 D1 D2 D3 D4 D5 D6 D7"],
        )


if __name__ == "__main__":
    unittest.main()
