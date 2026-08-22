# Hardware Keylogger

A Python tool that decodes USB HID keyboard packets captured by a hardware logic analyzer using Sigrok. This project demonstrates real-time keylogging at the hardware level by analyzing USB protocol data.

## Overview

This tool reads raw USB HID keyboard reports piped from `sigrok-cli` and decodes them into human-readable text in real time. It captures keyboard input by analyzing the physical USB data signals without any kernel-level drivers or software hooks on the target system.

## Requirements

### Hardware
- **USB Logic Analyzer**: Any 8-channel logic analyzer compatible with Sigrok (tested with cheap 24MHz 8CH clones)
- **Target Keyboard**: Any USB keyboard (tested with ZEBRONICS K20 Wired Keyboard)

### Software

#### Installation
Install the required tools on Ubuntu 26 (or any Debian-based Linux):

```bash
sudo apt install sigrok-cli
sudo apt install libsigrokdecode-dev sigrok-firmware-fx2lafw
```

**What these packages provide:**
- `sigrok-cli`: Command-line interface for capturing USB protocol data
- `libsigrokdecode-dev`: USB protocol decoding libraries
- `sigrok-firmware-fx2lafw`: Firmware for common FX2-based logic analyzers

## Usage

### Basic Setup

Connect your USB logic analyzer to:
- **USB D+** line → Logic Analyzer Channel D0 (DP)
- **USB D-** line → Logic Analyzer Channel D1 (DM)

### Standard Mode (Human-Readable Text Output)

Stream captured keyboard input as if typing in a text editor:

```bash
stdbuf -oL sigrok-cli --driver fx2lafw --continuous --config samplerate=6m \
    --channels "D0=DP,D1=DM" --protocol-decoders usb_signalling:dp=DP:dm=DM,usb_packet \
    --protocol-decoder-annotations usb_packet | python3 hid_decode.py
```

**Output Example:**
```
Listening for sigrok USB HID data...
Hello World
[Enter]
test123
```

### Debug Mode (Raw Hex + Decoded Keys)

View raw 8-byte USB HID reports alongside decoded keycodes:

```bash
stdbuf -oL sigrok-cli --driver fx2lafw --continuous --config samplerate=6m \
    --channels "D0=DP,D1=DM" --protocol-decoders usb_signalling:dp=DP:dm=DM,usb_packet \
    --protocol-decoder-annotations usb_packet | python3 hid_decode.py --raw=true
```

**Output Example:**
```
Listening for sigrok USB HID data...
Raw: [00 00 04 00 00 00 00 00] --> Decoded: a
Raw: [00 00 05 00 00 00 00 00] --> Decoded: b
Raw: [02 00 04 00 00 00 00 00] --> Decoded: Shift+A
Raw: [00 00 28 00 00 00 00 00] --> Decoded: <Enter>
```

### Command Line Arguments

`hid_decode.py` supports the following options:

- `--raw [true|false]` : Enable or disable raw hex report debugging (default: `false`)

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
- **Letters & Numbers**: Direct character output (A-Z, 0-9)
- **Symbols**: Shifted and unshifted variants (!@#$%^&*)
- **Function Keys**: F1-F12 displayed as `[F1]`, `[F2]`, etc.
- **Navigation**: Arrow keys, Home, End displayed as `[Up]`, `[Down]`, etc.
- **Control Keys**: 
  - `<Enter>` → newline
  - `<Backspace>` → backspace behavior
  - `<Tab>` → tab character
  - `[Shift+Key]` → shifted keys (requires two modifiers)

## Testing Environment

This tool has been tested with:
- **Logic Analyzer**: USB Logic Analyzer 24M 8CH (budget/non-original variant)
- **Operating System**: Ubuntu 26
- **Target Keyboard**: ZEBRONICS K20 Wired Keyboard

## Technical Notes

- The tool filters USB polling noise by skipping duplicate consecutive reports
- Handles USB 6-key rollover (6KRO) by tracking newly pressed keys per packet
- Uses line-buffering to ensure real-time output without buffering delays
- Supports both `sigrok-cli` output formats (DATA0, DATA1, and DATA: prefixes)

## Troubleshooting

**No output?**
- Verify the logic analyzer is properly connected to USB D+/D- lines
- Check that `sigrok-cli` is detecting the analyzer: `sigrok-cli --driver fx2lafw --scan`
- Ensure the keyboard is actively typing while the capture is running

**Garbled characters?**
- Run in debug mode (`--raw=true`) to inspect the raw HID reports
- Verify the keyboard is a standard USB HID device
- Check that D+ and D- channels are correctly identified

**Sigrok installation issues?**
- Use Ubuntu 26 or a Debian-based distribution
- Install firmware explicitly: `sudo apt install sigrok-firmware-fx2lafw`
- Run `sudo udevadm control --reload` after installing if device isn't detected

## Disclaimer

This tool is for educational and authorized security testing purposes only. Unauthorized interception of keyboard input is illegal in most jurisdictions.
