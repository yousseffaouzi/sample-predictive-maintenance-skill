# ESP32 low-voltage ADC validation kit

This optional lab example connects actual ADC acquisition to the upstream
sensor diagnostics. **No physical validation results are included.**
Firmware emits raw data only; the host can replay that data unchanged or
apply explicitly labeled software injections. A file alone cannot prove
hardware provenance.

## Equipment and safe wiring

- Classic ESP32 DevKitC / ESP32-WROOM-32 development board (not S2/S3/C3).
- USB data cable and computer; use USB as the only power supply.
- Breadboard, 10 kOhm linear potentiometer, 4.7 kOhm and 1 kOhm resistors,
  jumper wires, and a multimeter.

Disconnect USB before wiring. Connect the 3V3 pin through the 4.7 kOhm
resistor to one outer terminal of the potentiometer, its other outer
terminal to GND, and the wiper through the 1 kOhm resistor to GPIO34.
All grounds are common. With nominal components the wiper maximum is
about 2.24 V; measure it with a multimeter before connecting GPIO34.
Use only this board's 3.3 V supply. Never connect mains, 5 V logic,
industrial 24 V or a current-loop transmitter directly to this input.
No actual 4-20 mA, voltage/current power or industrial load is tested here.

```text
3V3 --- 4.7k --- potentiometer (10k) --- GND
                        |
                      wiper
                        |
                       1k
                        |
                     GPIO34 (ADC1)
```

GPIO34 is ADC1_CH6 on classic ESP32. The sketch uses 12-bit raw readings
(0-4095) and the Arduino core's ADC_11db attenuation. Raw codes are not
calibrated voltage; ADC nonlinearity, noise, tolerances and endpoint
behavior vary. The upper rail need not be reachable in this safe circuit.
Do not increase voltage to force it.

References: [ESP32 DevKitC V4 pinout](https://docs.espressif.com/projects/esp-dev-kits/en/latest/esp32/esp32-devkitc/user_guide.html)
and [Arduino ESP32 ADC API](https://docs.espressif.com/projects/arduino-esp32/en/latest/api/adc.html).

## 1. Firmware and acquisition

Install the Espressif Arduino ESP32 board package in Arduino IDE, select
ESP32 Dev Module for the classic board, open
`firmware/adc_capture/adc_capture.ino`, compile and upload. Record the
board and Arduino core version used. The firmware emits one JSON object
per line at 115200 baud, nominally every 100 ms. Sequence and device
uptime are included; this is not a calibrated sample clock.

From the repository root, install the locked project environment with
`uv sync`. For live capture only, install optional pyserial separately
in a local virtual environment (not a project dependency), e.g.
`uv run --with pyserial python -m examples.esp32_adc_validation.capture
--port COM3 --output normal.jsonl --samples 120`. On Linux substitute
the actual serial device (e.g. /dev/ttyUSB0). Close other serial monitors
before capture. Slowly vary the potentiometer while recording.

The capture utility ignores startup boot text until the first complete
valid record. Thereafter it rejects malformed records, lost or duplicate
sequence values, resets, and gaps over 500 ms. It never overwrites an
existing file; a failed capture may leave a partial file. Start a new
capture after a reboot or counter wrap. Do not concatenate recordings.

## 2. Offline evaluation

```bash
uv run python -m examples.esp32_adc_validation.analyze normal.jsonl
uv run python -m examples.esp32_adc_validation.analyze normal.jsonl --inject stuck_at
uv run python -m examples.esp32_adc_validation.analyze normal.jsonl --inject lower_rail
uv run python -m examples.esp32_adc_validation.analyze normal.jsonl --inject upper_rail
uv run python -m examples.esp32_adc_validation.analyze normal.jsonl --inject intermittent_dropout
uv run python -m examples.esp32_adc_validation.analyze normal.jsonl --inject sustained_dropout
```

The analyzer replays capture uptime, not host receipt time, through
EdgeSensorMonitor. The rolling window is 32 samples, warm-up is five
and a report is evaluated every accepted sample. Explicit null values
are introduced only into a host-side copy. The original file is never
changed. Reports are strict JSON written to stdout; redirect to a new
file if needed. The default injection begins at zero-based position 10,
lasts eight samples and requires a subsequent recovery sample.

A software injection is counted as detected without a control alert
only when the target first alerts at/after onset and never alerts on
the original recording. Latency is in sample positions, not seconds or
CPU execution time. A steady potentiometer may legitimately trigger
flatline detection; a low endpoint may trigger rail detection.
Such a control alert is not evidence of a broken sensor. No threshold
is asserted to be an appropriate hardware limit.

## 3. Manual physical test protocol (not yet executed)

| Run | Procedure | Evidence to retain |
|---|---|---|
| Normal | Slowly vary potentiometer within verified safe range | Raw capture, multimeter observations, all diagnostic results |
| Steady input | Hold the potentiometer steady | Raw code range and any flatline alerts; noise may prevent exact flatline |
| Low endpoint | Move to ground end of potentiometer | Raw code range and rail result; do not expect an exact endpoint on every board |
| Software injections | Replay the normal capture with each host injection | Paired reports, control alerts, injected detection and latency |
| Transport interruption | Stop capture or disconnect USB | Capture error/partial-file evidence; no reconstructed missing ADC samples |

Record board model, core version, wiring, measured wiper range, date,
firmware revision, capture filenames, SHA-256 hashes, operator observations
and unexpected outcomes. Keep actual physical observations separate from
software-injected results. A run with control alerts or missing evidence
must not be presented as a clean hardware qualification.

Only ADC flatline, raw rail occupancy and dropout behavior are exercised
by this fixture. Availability, physical plausibility and actual current-loop
testing need independent calibrated measurements or dedicated instrumentation.
No hardware, AWS resources, Greengrass runtime or safety system is modified
by the host tools. Automated tests use generated JSONL and mocked serial input;
they do not establish hardware accuracy or successful firmware upload.
