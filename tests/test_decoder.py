import os
from pathlib import Path
import signal
import subprocess
import sys
import unittest
from unittest import mock

_SRC = str(Path(__file__).resolve().parents[1] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

import hid_monitor.cli as hid_cli
from hid_monitor.cli import parse_args, terminate_proc
from hid_monitor.decoder import HidStreamDecoder, derive_dp_dm, parse_hex_bytes


class TestHidStreamDecoder(unittest.TestCase):
    def feed_all(self, lines, **kwargs):
        decoder = HidStreamDecoder(**kwargs)
        chunks = []
        for line in lines:
            out = decoder.feed_line(line)
            if out is not None:
                chunks.append(out)
        return "".join(chunks)

    def test_basic_typing_and_enter(self):
        lines = [
            "DATA0 [ 02 00 0b 00 00 00 00 00 ]",  # H
            "DATA0 [ 00 00 00 00 00 00 00 00 ]",
            "DATA0 [ 00 00 0c 00 00 00 00 00 ]",  # i
            "DATA0 [ 00 00 00 00 00 00 00 00 ]",
            "DATA0 [ 00 00 28 00 00 00 00 00 ]",  # Enter
        ]
        self.assertEqual(self.feed_all(lines), "Hi\n")

    def test_right_modifiers_supported(self):
        lines = [
            "DATA0 [ 10 00 06 00 00 00 00 00 ]",  # RCtrl+c
            "DATA0 [ 00 00 00 00 00 00 00 00 ]",
            "DATA0 [ 40 00 08 00 00 00 00 00 ]",  # RAlt+e
            "DATA0 [ 00 00 00 00 00 00 00 00 ]",
            "DATA0 [ 80 00 0f 00 00 00 00 00 ]",  # RGUI+l
        ]
        self.assertEqual(self.feed_all(lines), "[Ctrl+c][Alt+e][GUI+l]")

    def test_modifier_only_press_and_release_suppressed(self):
        lines = [
            "DATA0 [ 01 00 00 00 00 00 00 00 ]",
            "DATA0 [ 01 00 04 00 00 00 00 00 ]",
            "DATA0 [ 01 00 00 00 00 00 00 00 ]",
            "DATA0 [ 00 00 00 00 00 00 00 00 ]",
        ]
        self.assertEqual(self.feed_all(lines), "[Ctrl+a]")

    def test_modifiers_preserved_on_special_keys(self):
        lines = [
            "DATA0 [ 04 00 3d 00 00 00 00 00 ]",  # Alt+F4
            "DATA0 [ 00 00 00 00 00 00 00 00 ]",
            "DATA0 [ 02 00 2b 00 00 00 00 00 ]",  # Shift+Tab
            "DATA0 [ 00 00 00 00 00 00 00 00 ]",
            "DATA0 [ 01 00 28 00 00 00 00 00 ]",  # Ctrl+Enter
            "DATA0 [ 00 00 00 00 00 00 00 00 ]",
            "DATA0 [ 03 00 04 00 00 00 00 00 ]",  # Ctrl+Shift+A
            "DATA0 [ 00 00 00 00 00 00 00 00 ]",
            "DATA0 [ 01 00 2c 00 00 00 00 00 ]",  # Ctrl+Space
        ]
        self.assertEqual(
            self.feed_all(lines),
            "[Alt+F4][Shift+Tab][Ctrl+Enter][Ctrl+Shift+A][Ctrl+Space]",
        )

    def test_error_rollover_preserves_previous_keys(self):
        lines = [
            "DATA0 [ 00 00 04 05 06 07 08 09 ]",
            "DATA0 [ 00 00 01 01 01 01 01 01 ]",
            "DATA0 [ 00 00 04 05 06 07 08 09 ]",
        ]
        self.assertEqual(self.feed_all(lines), "abcdef")

    def test_capslock_toggles_letters_only(self):
        lines = [
            "DATA0 [ 00 00 39 00 00 00 00 00 ]",  # CapsLock on
            "DATA0 [ 00 00 00 00 00 00 00 00 ]",
            "DATA0 [ 00 00 04 00 00 00 00 00 ]",  # A
            "DATA0 [ 00 00 00 00 00 00 00 00 ]",
            "DATA0 [ 00 00 1e 00 00 00 00 00 ]",  # 1 (not !)
            "DATA0 [ 00 00 00 00 00 00 00 00 ]",
            "DATA0 [ 02 00 04 00 00 00 00 00 ]",  # Shift+CapsLock -> a
            "DATA0 [ 00 00 00 00 00 00 00 00 ]",
            "DATA0 [ 00 00 39 00 00 00 00 00 ]",  # CapsLock off
            "DATA0 [ 00 00 00 00 00 00 00 00 ]",
            "DATA0 [ 00 00 04 00 00 00 00 00 ]",  # a
        ]
        self.assertEqual(self.feed_all(lines), "[CapsLock]A1a[CapsLock]a")

    def test_case_and_whitespace_insensitive_dedup(self):
        lines = [
            "DATA0 [ 00 00 0a 00 00 00 00 00 ]",
            "DATA0 [ 00  00 0A 00 00 00 00 00 ]",
        ]
        self.assertEqual(
            self.feed_all(lines, show_raw=True),
            "Raw: [00 00 0a 00 00 00 00 00] --> Decoded: g\n",
        )

    def test_contiguous_hex_bytes_supported(self):
        self.assertEqual(parse_hex_bytes("0000040000000000"), (0, 0, 4, 0, 0, 0, 0, 0))
        self.assertEqual(self.feed_all(["DATA0 [ 0000040000000000 ]"]), "a")

    def test_ignores_setup_out_and_corrupted_packets(self):
        lines = [
            "usb_packet-1: SETUP ADDR 37 EP 0",
            "usb_packet-1: DATA0 [ 80 06 04 05 00 00 40 00 ]",
            "usb_packet-1: ACK",
            "usb_packet-1: IN ADDR 37 EP 1",
            "usb_packet-1: CRC16 ERROR: 0x1234",
            "usb_packet-1: DATA0 [ 00 00 05 00 00 00 00 00 ]",
            "usb_packet-1: IN ADDR 37 EP 1",
            "usb_packet-1: SYNC ERROR: 00000010",
            "usb_packet-1: DATA1 [ 00 00 06 00 00 00 00 00 ]",
            "usb_packet-1: IN ADDR 37 EP 1",
            "usb_packet-1: DATA0 [ 00 00 04 00 00 00 00 00 ]",
            "usb_packet-1: ACK",
        ]
        self.assertEqual(self.feed_all(lines), "a")

    def test_per_endpoint_state_and_filtering(self):
        lines = [
            "usb_packet-1: IN ADDR 37 EP 1",
            "usb_packet-1: DATA0 [ 00 00 04 00 00 00 00 00 ]",  # a on EP 1
            "usb_packet-1: ACK",
            "usb_packet-1: IN ADDR 37 EP 2",
            "usb_packet-1: DATA0 [ 00 00 05 00 00 00 00 00 ]",  # b on EP 2
            "usb_packet-1: ACK",
            "usb_packet-1: IN ADDR 37 EP 1",
            "usb_packet-1: DATA1 [ 00 00 04 00 00 00 00 00 ]",  # duplicate a on EP 1
            "usb_packet-1: ACK",
        ]
        self.assertEqual(self.feed_all(lines), "ab")
        self.assertEqual(self.feed_all(lines, target_addr=37, target_ep=1), "a")

    def test_raw_mode_includes_shift_and_endpoint(self):
        lines = [
            "usb_packet-1: IN ADDR 37 EP 1",
            "usb_packet-1: DATA0 [ 02 00 04 00 00 00 00 00 ]",
        ]
        self.assertEqual(
            self.feed_all(lines, show_raw=True),
            "ADDR 37 EP 1 | Raw: [02 00 04 00 00 00 00 00] --> Decoded: Shift+A\n",
        )

    def test_backspace_non_tty(self):
        lines = ["DATA0 [ 00 00 2a 00 00 00 00 00 ]"]
        self.assertEqual(self.feed_all(lines, backspace_rewrite=False), "[Backspace]")
        self.assertEqual(self.feed_all(lines, backspace_rewrite=True), "\b \b")

    def test_single_byte_field_line_does_not_clobber_token(self):
        lines = [
            "usb_packet-1: IN ADDR 37 EP 1",
            "usb_packet-1: Data: 00",
            "usb_packet-1: DATA0 [ 00 00 04 00 00 00 00 00 ]",
        ]
        self.assertEqual(self.feed_all(lines), "a")

    def test_derive_dp_dm(self):
        self.assertEqual(derive_dp_dm("D0=DP,D1=DM"), ("DP", "DM"))
        self.assertEqual(derive_dp_dm("D2=DPLUS,D3=DMINUS"), ("DPLUS", "DMINUS"))
        self.assertEqual(derive_dp_dm("D0,D1"), ("DP", "DM"))

    def test_parse_args_rejects_unknown_flags(self):
        with self.assertRaises(SystemExit):
            parse_args(["--bogus-flag"])
        args = parse_args(["--raw", "--addr=37", "--ep=1", "--reconnect"])
        self.assertTrue(args.show_raw)
        self.assertEqual(args.addr, 37)
        self.assertEqual(args.ep, 1)
        self.assertTrue(args.reconnect)

    def test_reset_packet_state_clears_inflight_error_without_losing_caps(self):
        decoder = HidStreamDecoder()
        decoder.feed_line("usb_packet-1: IN ADDR 1 EP 1")
        decoder.feed_line("DATA0 [ 00 00 39 00 00 00 00 00 ]")  # CapsLock on
        decoder.feed_line("usb_packet-1: IN ADDR 1 EP 1")
        decoder.feed_line("DATA0 [ 00 00 00 00 00 00 00 00 ]")
        decoder.feed_line("usb_packet-1: IN ADDR 1 EP 1")
        decoder.feed_line("usb_packet-1: CRC16 ERROR: 0x1234")
        decoder.reset_packet_state()
        decoder.feed_line("usb_packet-1: IN ADDR 1 EP 1")
        out = decoder.feed_line("DATA0 [ 00 00 04 00 00 00 00 00 ]")
        self.assertEqual(out, "A")

    def test_terminate_proc_kills_session_group(self):
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(10)"],
            stdout=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        terminate_proc(proc)
        self.assertIsNotNone(proc.poll())

    def test_single_sigint_stops_reconnect_loop(self):
        fake_proc = mock.MagicMock()
        fake_proc.poll.return_value = 0
        fake_proc.returncode = 0

        def fake_stdout():
            yield "usb_packet-1: IN ADDR 1 EP 1\n"
            os.kill(os.getpid(), signal.SIGINT)

        fake_proc.stdout = fake_stdout()

        with (
            mock.patch.object(sys.stdin, "isatty", return_value=True),
            mock.patch.object(hid_cli.shutil, "which", return_value="/usr/bin/sigrok-cli"),
            mock.patch.object(hid_cli.subprocess, "Popen", return_value=fake_proc) as popen_mock,
            mock.patch.object(hid_cli.time, "sleep") as sleep_mock,
        ):
            rc = hid_cli.main(["--reconnect"])

        self.assertEqual(rc, 0)
        self.assertEqual(popen_mock.call_count, 1)
        sleep_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
