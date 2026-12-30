# Hardware Setup

## Complete Wiring Diagram

![USB HID Capture Wiring Diagram](wiring-diagram.svg)

## XY-USB4 Breakout Module

Connect the target host PC to the **USB-A Male** plug and the target keyboard to the **USB-A Female** port on the XY-USB4 board. Tap the 4-pin breakout header (`VCC`, `D-`, `D+`, `GND`) with jumper wires to the logic analyzer.

<img width="360" alt="XY-USB4 USB pass-through breakout module" src="xy-usb4-module.png" />

## Wiring Table (USB Logic Analyzer)

Connect the logic analyzer in parallel with the USB data lines using the default channel mapping (`D0=DP,D1=DM`):

| USB Line | Standard Wire Color | Logic Analyzer Pin |
| --- | --- | --- |
| **D+** (`DP`) | Green | **CH0 (`D0`)** |
| **D−** (`DM`) | White | **CH1 (`D1`)** |
| **GND** | Black | **GND** *(required for a common reference)* |

> Leave **5V / VBUS** (Red) disconnected from logic analyzer data channels.

## Host Setup Notes

- Keep the keyboard connected to a host computer so it enumerates and stays powered before capturing traffic.
- For reliable continuous capture, connect the target keyboard to a **separate host machine** rather than the same computer running the logic analyzer. Sharing the same host/USB bus can cause early `sigrok-cli` disconnects (exit code `0`) from USB or ground contention.
- Default `--samplerate=6m` works for Low-Speed USB (1.5 Mbps), though `8m`–`12m` gives better edge margin. Full-Speed (12 Mbps) keyboards exceed the reliable resolution of budget 24 MHz FX2 clones.
- Verify the analyzer is visible before launching the decoder or GUI:

```bash
sigrok-cli --driver fx2lafw --scan
```
