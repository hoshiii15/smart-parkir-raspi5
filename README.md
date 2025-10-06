# Dual RC522 RFID reader

This repository contains a small Python script to read two RC522 RFID readers
connected to the same SPI bus on a Raspberry Pi. The two readers share SCLK,
MOSI, and MISO lines, with separate chip-select (SDA/CS) pins and separate
reset pins.

Wiring (BCM numbering):

- SCLK: GPIO11 (Pin 23)
- MOSI: GPIO10 (Pin 19)
- MISO: GPIO9  (Pin 21)
- SDA (CS) RFID1: CE0 -> GPIO8  (Pin 24)
- SDA (CS) RFID2: CE1 -> GPIO7  (Pin 26)
- RST RFID1: use GPIO25 (Pin 22)
- RST RFID2: use GPIO1  (Pin 28)

Notes:
- Enable SPI on your Raspberry Pi using `raspi-config` (Interfacing Options -> SPI).

Using a virtual environment (recommended):

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Run the script (may require sudo for GPIO/spidev access):

```bash
sudo .venv/bin/python dual_rc522_reader.py
```

If you prefer to install system-wide, you can `pip3 install -r requirements.txt`,
but system-managed Python may block pip installs on some OS images. Using the
venv avoids that.

The script will print the UID of any tag tapped on either reader. It's a
minimal demo to validate hardware and read tags. For production use (e.g., as
entry/exit gates for a parking system) you'll want to add debouncing, storage
of known UIDs, logging, and secure communication.
