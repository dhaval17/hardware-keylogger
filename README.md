# Hardware Keylogger

A Python tool that decodes USB HID keyboard packets captured by a hardware logic analyzer using Sigrok. This project demonstrates real-time keylogging at the hardware level by analyzing USB protocol output from a logic analyzer and translating HID reports into human-readable text.

## Overview

This tool reads raw USB HID keyboard reports either by launching `sigrok-cli` itself (live capture mode) or by reading piped sigrok output. It decodes the HID report payloads in real time via a CLI decoder (`hid_decode.py`) or a PyQt6 desktop monitor (`hid_gui.py`).

## Requirements

### Hardware
- **USB Logic Analyzer**: Any 8-channel logic analyzer compatible with Sigrok (tested with cheap 24MHz 8CH clones)
- **Target Keyboard**: Any USB keyboard (tested with ZEBRONICS K20 Wired Keyboard)

### Software

#### Quick Setup (Recommended)
Run the included setup script on Ubuntu / Debian-based Linux:

```bash
./setup.sh
```

#### Manual Installation
Or install the required packages manually:

```bash
sudo apt install python3 python3-pyqt6 sigrok-cli sigrok-firmware-fx2lafw
```

**What these packages provide:**
- `python3`: Runs `hid_decode.py` (standard library only)
- `python3-pyqt6`: Runs the optional desktop GUI (`hid_gui.py`)
- `sigrok-cli`: Command-line interface for capturing and decoding USB protocol data (pulls in `libsigrokdecode`)
- `sigrok-firmware-fx2lafw`: Firmware for common FX2-based logic analyzers

#### Optional Editable Install (venv)
To install the `hid-decode` and `hid-gui` console commands inside a virtual environment:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[gui]"
```

## Project Structure

```text
hardware-keylogger/
├── docs/
│   ├── hardware-setup.md        # Pinout, wiring, and host setup notes
│   ├── wiring-diagram.svg       # Complete end-to-end wiring diagram
│   └── xy-usb4-module.png       # XY-USB4 pass-through breakout module photo
├── src/hid_monitor/
│   ├── __init__.py
│   ├── decoder.py               # Pure USB HID report & usb_packet parser
│   ├── cli.py                   # CLI decoder & sigrok-cli subprocess runner
│   └── gui.py                   # PyQt6 desktop monitor
├── tests/
│   ├── test_decoder.py
│   └── test_gui.py
├── hid_decode.py                # Convenience launcher for hid_monitor.cli
├── hid_gui.py                   # Convenience launcher for hid_monitor.gui
├── pyproject.toml
├── setup.sh
└── LICENSE
```

## Usage

`hid_decode.py` supports two capture modes:

1) Automatic Live Capture Mode (recommended when running directly on a machine with the logic analyzer attached). The script will auto-launch `sigrok-cli` as a background subprocess and decode its output:

```bash
# Run the decoder which will automatically launch sigrok-cli
python3 hid_decode.py
```

You can customize sigrok options when running the script:

```bash
python3 hid_decode.py --driver=fx2lafw --samplerate=12m --channels="D0=DP,D1=DM"
```

2) Piped Input Mode (useful when you want to manually control sigrok-cli or replay logs). Pipe the sigrok-cli output into the decoder:

```bash
stdbuf -oL sigrok-cli --driver fx2lafw --continuous --config samplerate=6m \
    --channels "D0=DP,D1=DM" --protocol-decoders usb_signalling:dp=DP:dm=DM,usb_packet \
    --protocol-decoder-annotations usb_packet | python3 hid_decode.py
```

### Desktop GUI Monitor

To launch the PyQt6 desktop GUI:

1. Ensure dependencies are installed (run `./setup.sh` or `sudo apt install python3-pyqt6 sigrok-cli sigrok-firmware-fx2lafw`).
2. Start the monitor:

```bash
python3 hid_gui.py
```

3. On launch, the GUI runs a non-blocking device scan (or click **Scan** to refresh) and displays the detected analyzer in the status bar.
4. Adjust **Rate**, **Channels**, optional **Addr**/**EP** filters, and **Auto-reconnect** if needed, then click **Start Capture**.

You can also pre-fill toolbar settings from the command line:

```bash
python3 hid_gui.py --driver=fx2lafw --samplerate=12m --channels="D0=DP,D1=DM" --addr=1 --ep=1
```

The GUI includes:
- Color-highlighted special/modifier tokens (`[Ctrl+a]`, `[CapsLock]`, `[Backspace]`, `[F1]`, arrows)
- Retroactive **Apply Backspace** (unchecked by default; skips non-printing tokens like `[F11]` and `[CapsLock]` when enabled), **Show Special Keys**, and **Hide `[CapsLock]`** view toggles
- Tabbed bottom inspector with separate **Raw HID Reports** (timestamped) and **Events** (scan, status, reconnect, and error logs)
- **Scan** button (`sigrok-cli --scan`) to verify analyzer detection before starting
- Smart auto-scroll (pauses when you scroll up to inspect earlier lines)
- Live `Reports`, `Last Key`, `Endpoint`, and `CapsLock` badges, **Auto-reconnect**, **Copy**, **Clear**, and **Save...** export to `.txt`, `.csv`, or `.jsonl`

### Raw / Debug Mode

Show the raw 8-byte HID reports alongside decoded keys:

```bash
# When piping
stdbuf -oL sigrok-cli ... | python3 hid_decode.py --raw=true

# When running the script directly (it will launch sigrok-cli for you)
python3 hid_decode.py --raw=true
```

### Environment Debugging

Set the `SIGROK_DEBUG` environment variable to `1` to enable extra debug output from the Python decoder (prints every input line from sigrok):

```bash
SIGROK_DEBUG=1 python3 hid_decode.py
```

### Command Line Options

- `--raw [true|false]` : Display raw 8-byte HID reports with decoded key labels (also accepts bare `--raw`; default: `false`)
- `--samplerate` : Sigrok sample rate config (default: `6m`; `8m`–`12m` is recommended for reliable Low-Speed 1.5 Mbps USB decoding)
- `--driver` : Sigrok hardware driver (default: `fx2lafw`)
- `--channels` : Sigrok channel mapping (default: `D0=DP,D1=DM`; label names are automatically passed to `usb_signalling`)
- `--addr` : Optional USB device address filter (only decode `IN` packets for this address)
- `--ep` : Optional USB endpoint filter (useful for keyboards that poll multiple endpoints, e.g. `EP 1` and `EP 2`)
- `--reconnect` : Automatically restart `sigrok-cli` if the live capture stream stops unexpectedly

## Output Examples

Standard Mode (human-readable text):

```
Reading sigrok USB HID data from stdin...
Hello World
test123
```

Raw Mode (raw hex + decoded keys):

```
Reading sigrok USB HID data from stdin...
Raw: [00 00 04 00 00 00 00 00] --> Decoded: a
Raw: [00 00 05 00 00 00 00 00] --> Decoded: b
Raw: [02 00 04 00 00 00 00 00] --> Decoded: Shift+A
Raw: [00 00 28 00 00 00 00 00] --> Decoded: <Enter>
```

When `usb_packet` token lines (`IN ADDR ... EP ...`) are present, Raw Mode prefixes each line with `ADDR <n> EP <m> | `.

## How It Works

### USB HID Keyboard Report Format

The tool decodes standard USB HID keyboard reports (8 bytes):

| Byte | Purpose | Details |
|------|---------|---------|
| 0 | Modifier Keys | Bit flags for Ctrl, Shift, Alt, GUI |
| 1 | Reserved | OEM/Vendor specific (unused) |
| 2-7 | Keycodes | Up to 6 simultaneous keypresses (6KRO rollover) |

### Decoding Process

1. **Capture**: `sigrok-cli` captures USB D+/D- signals from the logic analyzer
2. **Decode Protocol**: Sigrok decodes the USB packets and extracts HID payloads
3. **Parse HID**: `hid_decode.py` extracts modifier flags and keycodes
4. **Translate**: Keycodes are mapped to characters using the USB HID keycode table
5. **Output**: Characters are printed in real-time to stdout

### Special Key Handling

The decoder recognizes and displays:
- **Letters & Numbers**: Direct character output (`a`–`z`, `A`–`Z`, `0`–`9`, numpad, and shifted symbols)
- **Function Keys**: F1–F12 displayed as `[F1]`, `[F2]`, etc. in Standard Mode (`<F1>` in Raw Mode)
- **Navigation & Editing**: Arrows, Insert, Delete, Home, End, PageUp, PageDown displayed as `[Up]`, `[Delete]`, etc.
- **Control Keys**:
  - `Enter` → newline (or `[Ctrl+Enter]`, etc. when combined with modifiers)
  - `Backspace` → destructive terminal erase on a TTY, or `[Backspace]` when redirected/piped
  - `Tab` → tab character (or `[Shift+Tab]`, `[Ctrl+Tab]`, etc. when combined with modifiers)
  - `CapsLock` → best-effort case toggle for letters (toggled on key-down)
  - Left & Right `Ctrl`, `Shift`, `Alt`, `GUI` modifiers are all supported (e.g., `[Ctrl+a]`, `[Alt+F4]`, `[Ctrl+Shift+A]`)

## Testing Environment

This tool has been tested with:
- **Logic Analyzer**: USB Logic Analyzer 24M 8CH (budget/non-original variant)
- **Operating System**: Ubuntu 26
- **Target Keyboard**: ZEBRONICS K20 Wired Keyboard

See [docs/hardware-setup.md](docs/hardware-setup.md) for the `D0=DP`, `D1=DM`, `GND` wiring table and host setup notes.

### Wiring Diagram

![Complete USB HID Capture Wiring Diagram](docs/wiring-diagram.svg)

### Capture Module

I use the following **XY-USB4** USB pass-through breakout board to tap keyboard traffic while it's connected to a computer; the keyboard needs to be initialized by connecting it to a computer prior to capturing any data from it.

<img width="400" height="366" alt="XY-USB4 USB pass-through breakout module" src="docs/xy-usb4-module.png" />

## Technical Notes

- Filters USB polling noise by skipping duplicate consecutive reports (case- and whitespace-independent)
- Tracks `IN ADDR ... EP ...` token context and maintains per-endpoint state so `SETUP`/`OUT` packets are ignored and multi-endpoint keyboards do not overwrite each other's state
- Drops packets flagged with `SYNC ERROR` or `CRC16 ERROR` by Sigrok's `usb_packet` decoder
- Handles USB 6-key rollover (6KRO) by tracking newly pressed keys per packet and ignoring `ErrorRollOver` (`0x01`) without clearing held keys
- Uses line-buffering for real-time output and supports `DATA0`/`DATA1`/`DATA2`/`MDATA`/`DATA:` formats (space-separated or contiguous hex)
- Budget 24 MHz analyzers work best with Low-Speed USB (1.5 Mbps) keyboards at `--samplerate=8m` or `12m`; Full-Speed (12 Mbps) keyboards exceed the reliable edge resolution of 24 MHz clones

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

Released under the [MIT License](LICENSE).

## Troubleshooting

**Stream stops or exits as soon as you type?**
- Connect the target keyboard to a **separate host machine** rather than the same machine running the logic analyzer. Sharing the same host/USB bus can cause early `sigrok-cli` disconnects (exit code `0`) due to USB or ground contention.
- Pass `--reconnect` to have `hid_decode.py` automatically restart `sigrok-cli` if the capture stream drops unexpectedly.

**No output?**
- Verify the logic analyzer is properly connected to USB D+/D- lines
- Check that `sigrok-cli` is detecting the analyzer: `sigrok-cli --driver fx2lafw --scan`
- Ensure the keyboard is actively typing while the capture is running

**Garbled characters?**
- Run in debug/raw mode (`--raw=true`) to inspect the raw HID reports
- Verify the keyboard is a standard USB HID device
- Check that D+ and D- channels are correctly identified

**Sigrok installation issues?**
- Use Ubuntu 26 or a Debian-based distribution
- Install firmware explicitly: `sudo apt install sigrok-firmware-fx2lafw`
- Run `sudo udevadm control --reload` after installing if device isn't detected

## Disclaimer

This tool is for educational and authorized security testing purposes only. Unauthorized interception of keyboard input is illegal in most jurisdictions.
