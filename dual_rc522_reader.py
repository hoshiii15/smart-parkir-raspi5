#!/usr/bin/env python3
"""
dual_rc522_reader.py

Reads two RC522 RFID readers over the same SPI bus using two chip-select pins
and separate reset pins. Prints UID when a card/tag is detected on either reader.

Wiring (BCM numbering):
 - SCLK: GPIO11 (Pin 23)
 - MOSI: GPIO10 (Pin 19)
 - MISO: GPIO9  (Pin 21)
 - SDA (CS) RFID1: GPIO8  (Pin 24) -> CE0
 - SDA (CS) RFID2: GPIO7  (Pin 26) -> CE1
 - RST RFID1: GPIO25 (Pin 22)  (user said use free GPIO)
 - RST RFID2: GPIO1  (Pin 28)  (user said use free GPIO)

This script uses the 'mfrc522' library which supports selecting SPI device via
the bus and device numbers. On Raspberry Pi the devices are usually /dev/spidev0.0
and /dev/spidev0.1 (CE0 and CE1).
"""

import sys
import time
import signal
import os
import platform
import subprocess
import shutil

# Workaround for Raspberry Pi 5 / newer SOC where RPi.GPIO can't determine
# peripheral base address. If running on Raspberry Pi 5 and BCM_PERI_BASE is
# not set, set it to the correct base for BCM2712/BCM2711 on Pi 5.
if 'BCM_PERI_BASE' not in os.environ:
    try:
        with open('/proc/device-tree/model', 'r') as f:
            model = f.read()
    except Exception:
        model = platform.uname().machine or ''
    if 'Raspberry Pi 5' in model or 'BCM2712' in platform.uname().release:
        os.environ['BCM_PERI_BASE'] = '0xFE000000'

# Pins provided by user (BCM numbering)
PIN_RST_1 = 25  # Pin 22
PIN_RST_2 = 1   # Pin 28

# RST control: try RPi.GPIO, otherwise fallback to sysfs GPIO (works with sudo)
use_rpigpio = False
use_sysfs = False
use_gpioset = False
try:
    import RPi.GPIO as GPIO
    try:
        GPIO.setmode(GPIO.BCM)
    except Exception:
        pass
    try:
        GPIO.setup(PIN_RST_1, GPIO.OUT)
        GPIO.setup(PIN_RST_2, GPIO.OUT)
        GPIO.output(PIN_RST_1, GPIO.HIGH)
        GPIO.output(PIN_RST_2, GPIO.HIGH)
        use_rpigpio = True
        print(f'RST pins set HIGH via RPi.GPIO: {PIN_RST_1}, {PIN_RST_2}')
    except Exception as e:
        print(f'RPi.GPIO present but failed to drive RST pins: {e}')
except Exception as e:
    print(f'RPi.GPIO not available or failed: {e}')


# Detect whether 'gpioset' (libgpiod-tools) is available as a fallback
if shutil.which('gpioset'):
    use_gpioset = True
    # note: gpioset uses gpiochip names (gpiochip0) and offsets
    print('gpioset available: will use libgpiod gpioset for RST control if needed')


def sysfs_export(pin):
    path = f'/sys/class/gpio/gpio{pin}'
    if not os.path.exists(path):
        try:
            with open('/sys/class/gpio/export', 'w') as f:
                f.write(str(pin))
        except Exception:
            pass


def sysfs_unexport(pin):
    path = f'/sys/class/gpio/gpio{pin}'
    if os.path.exists(path):
        try:
            with open('/sys/class/gpio/unexport', 'w') as f:
                f.write(str(pin))
        except Exception:
            pass


def sysfs_set_dir(pin, direction='out'):
    path = f'/sys/class/gpio/gpio{pin}/direction'
    try:
        with open(path, 'w') as f:
            f.write(direction)
    except Exception:
        pass


def sysfs_set_value(pin, value):
    path = f'/sys/class/gpio/gpio{pin}/value'
    try:
        with open(path, 'w') as f:
            f.write('1' if value else '0')
        return True
    except Exception:
        return False


def gpioset_value(pin, value):
    """Set a GPIO line using gpioset (libgpiod tools). Returns True on success."""
    if not use_gpioset:
        return False
    # gpioset syntax: gpioset gpiochip0 <offset>=<value>
    try:
        subprocess.run(['gpioset', 'gpiochip0', f'{pin}={1 if value else 0}'], check=True, timeout=1)
        return True
    except Exception:
        return False

# If RPi.GPIO couldn't be used, try sysfs now to ensure RST pins are high.
if not use_rpigpio:
    try:
        sysfs_export(PIN_RST_1)
        sysfs_export(PIN_RST_2)
        sysfs_set_dir(PIN_RST_1, 'out')
        sysfs_set_dir(PIN_RST_2, 'out')
        ok1 = sysfs_set_value(PIN_RST_1, True)
        ok2 = sysfs_set_value(PIN_RST_2, True)
        if ok1 or ok2:
            use_sysfs = True
            print(f'RST pins set HIGH via sysfs: {PIN_RST_1}, {PIN_RST_2}')
        else:
            print('Warning: could not set RST pins via sysfs; ensure RST tied high for testing')
    except Exception as e:
        print(f'Warning: sysfs RST setup failed: {e}')

try:
    # use mfrc522 (installed in the virtualenv)
    from mfrc522 import MFRC522
except Exception as e:
    print("Required library 'mfrc522' is not installed or failed to import.")
    print("Install it with: pip3 install mfrc522")
    raise


class DualRC522:
    """Manage two RC522 readers on the same SPI bus (CE0 and CE1).

    Contract:
    - Inputs: none (reads tags from hardware)
    - Outputs: prints 'reader1' or 'reader2' with UID when tag detected
    - Error modes: prints helpful messages on import/hardware errors
    - Success: continuously prints detected UIDs
    """

    def __init__(self,
                 bus=0,
                 device0=0, rst0=25,
                 device1=1, rst1=1):
        # Create two MFRC522 instances bound to spidev bus/device numbers.
        # MFRC522(bus=0, device=0, pin_rst=-1) -> device selects CE0 or CE1
        self.readers = []
        # reader1 on CE0 (we'll do our own reset; pass pin_rst=-1 to MFRC522)
        # perform reset sequence for reader1
        try:
            if use_rpigpio:
                GPIO.output(PIN_RST_1, GPIO.LOW)
                time.sleep(0.05)
                GPIO.output(PIN_RST_1, GPIO.HIGH)
                time.sleep(0.05)
            elif use_sysfs:
                sysfs_set_value(PIN_RST_1, False)
                time.sleep(0.05)
                sysfs_set_value(PIN_RST_1, True)
                time.sleep(0.05)
        except Exception:
            pass
        self.r1 = MFRC522(bus=bus, device=device0, pin_rst=-1)
        self.readers.append(("reader1", self.r1))

        # reader2 on CE1
        try:
            if use_rpigpio:
                GPIO.output(PIN_RST_2, GPIO.LOW)
                time.sleep(0.05)
                GPIO.output(PIN_RST_2, GPIO.HIGH)
                time.sleep(0.05)
            elif use_sysfs:
                sysfs_set_value(PIN_RST_2, False)
                time.sleep(0.05)
                sysfs_set_value(PIN_RST_2, True)
                time.sleep(0.05)
        except Exception:
            pass
        self.r2 = MFRC522(bus=bus, device=device1, pin_rst=-1)
        self.readers.append(("reader2", self.r2))

        self.running = False
        # debounce: map reader -> (last_uid_str, last_time)
        self.last_seen = {"reader1": (None, 0), "reader2": (None, 0)}

    def cleanup(self):
        for name, r in self.readers:
            try:
                r.cleanup()
            except Exception:
                pass

    def run(self, verbose=False, only_on_success=False):
        # only_on_success: when True, suppress per-loop debug output and
        # only print when a UID is successfully detected.
        print("Starting dual RC522 reader. Press Ctrl+C to exit.")
        if only_on_success:
            print("Mode: only print when a card is detected")
        self.running = True
        try:
            while self.running:
                for name, r in self.readers:
                    try:
                        status, TagType = r.MFRC522_Request(r.PICC_REQIDL)
                        # print verbose logs only when verbose requested and
                        # not in only_on_success mode
                        if verbose and not only_on_success:
                            print(f"{name} Request status={status}, TagType={TagType}")
                        if status == r.MI_OK:
                            status, uid = r.MFRC522_Anticoll()
                            if verbose and not only_on_success:
                                print(f"{name} Anticoll status={status}, uid={uid}")
                            if status == r.MI_OK and uid:
                                # uid is list of ints, format as hex
                                uid_str = ''.join([f"{x:02X}" for x in uid])
                                now = time.time()
                                last_uid, last_time = self.last_seen.get(name, (None, 0))
                                # debounce: ignore same UID within 1 second
                                if uid_str != last_uid or (now - last_time) > 1.0:
                                    print(f"{name} detected UID: {uid_str}")
                                    self.last_seen[name] = (uid_str, now)
                                # stop crypto
                                r.MFRC522_StopCrypto1()
                    except Exception as e:
                        print(f"{name} read error: {e}")
                time.sleep(0.1)
        except KeyboardInterrupt:
            print("Interrupted by user")
        finally:
            self.cleanup()
            print("Cleaned up and exiting")


def main():
    import argparse

    parser = argparse.ArgumentParser(description='Dual RC522 reader')
    parser.add_argument('--verbose', action='store_true', help='Show per-loop debug logs')
    parser.add_argument('--only-on-success', action='store_true', help='Only print when a tag is detected')
    args = parser.parse_args()

    dr = DualRC522()

    def sigint_handler(signum, frame):
        dr.running = False

    signal.signal(signal.SIGINT, sigint_handler)
    signal.signal(signal.SIGTERM, sigint_handler)

    dr.run(verbose=args.verbose, only_on_success=args.only_on_success)


if __name__ == '__main__':
    main()
#!/usr/bin/env python3
"""
dual_rc522_reader.py

Reads two RC522 RFID readers over the same SPI bus using two chip-select pins
and separate reset pins. Prints UID when a card/tag is detected on either reader.

Wiring (BCM numbering):
 - SCLK: GPIO11 (Pin 23)
 - MOSI: GPIO10 (Pin 19)
 - MISO: GPIO9  (Pin 21)
 - SDA (CS) RFID1: GPIO8  (Pin 24) -> CE0
 - SDA (CS) RFID2: GPIO7  (Pin 26) -> CE1
 - RST RFID1: GPIO25 (Pin 22)  (user said use free GPIO)
 - RST RFID2: GPIO1  (Pin 28)  (user said use free GPIO)

This script uses the 'pi-rc522' library which supports selecting SPI device via
the bus and device numbers. On Raspberry Pi the devices are usually /dev/spidev0.0
and /dev/spidev0.1 (CE0 and CE1).

NOTE: This environment can't access hardware. Test this on a Raspberry Pi with
SPI enabled (raspi-config -> Interfacing Options -> SPI).
"""

import sys
import time
import signal
import os
import platform

# Workaround for Raspberry Pi 5 / newer SOC where RPi.GPIO can't determine
# peripheral base address. If running on Raspberry Pi 5 and BCM_PERI_BASE is
# not set, set it to the correct base for BCM2712/BCM2711 on Pi 5.
if 'BCM_PERI_BASE' not in os.environ:
    try:
        with open('/proc/device-tree/model', 'r') as f:
            model = f.read()
    except Exception:
        model = platform.uname().machine or ''
    if 'Raspberry Pi 5' in model or 'BCM2712' in platform.uname().release:
        os.environ['BCM_PERI_BASE'] = '0xFE000000'

# Pins provided by user (BCM numbering)
PIN_RST_1 = 25  # Pin 22
PIN_RST_2 = 1   # Pin 28

# RST control: try RPi.GPIO, otherwise fallback to sysfs GPIO (works with sudo)
use_rpigpio = False
use_sysfs = False
try:
    import RPi.GPIO as GPIO
    try:
        GPIO.setmode(GPIO.BCM)
    except Exception:
        pass
    try:
        GPIO.setup(PIN_RST_1, GPIO.OUT)
        GPIO.setup(PIN_RST_2, GPIO.OUT)
        GPIO.output(PIN_RST_1, GPIO.HIGH)
        GPIO.output(PIN_RST_2, GPIO.HIGH)
        use_rpigpio = True
        print(f'RST pins set HIGH via RPi.GPIO: {PIN_RST_1}, {PIN_RST_2}')
    except Exception as e:
        print(f'RPi.GPIO present but failed to drive RST pins: {e}')
except Exception as e:
    print(f'RPi.GPIO not available or failed: {e}')

def sysfs_export(pin):
    path = f'/sys/class/gpio/gpio{pin}'
    if not os.path.exists(path):
        try:
            with open('/sys/class/gpio/export', 'w') as f:
                f.write(str(pin))
        except Exception:
            pass

def sysfs_unexport(pin):
    path = f'/sys/class/gpio/gpio{pin}'
    if os.path.exists(path):
        try:
            with open('/sys/class/gpio/unexport', 'w') as f:
                f.write(str(pin))
        except Exception:
            pass

def sysfs_set_dir(pin, direction='out'):
    path = f'/sys/class/gpio/gpio{pin}/direction'
    try:
        with open(path, 'w') as f:
            f.write(direction)
    except Exception:
        pass

def sysfs_set_value(pin, value):
    path = f'/sys/class/gpio/gpio{pin}/value'
    try:
        with open(path, 'w') as f:
            f.write('1' if value else '0')
        return True
    except Exception:
        return False

# If RPi.GPIO couldn't be used, try sysfs now to ensure RST pins are high.
if not use_rpigpio:
    try:
        sysfs_export(PIN_RST_1)
        sysfs_export(PIN_RST_2)
        sysfs_set_dir(PIN_RST_1, 'out')
        sysfs_set_dir(PIN_RST_2, 'out')
        ok1 = sysfs_set_value(PIN_RST_1, True)
        ok2 = sysfs_set_value(PIN_RST_2, True)
        if ok1 or ok2:
            use_sysfs = True
            print(f'RST pins set HIGH via sysfs: {PIN_RST_1}, {PIN_RST_2}')
        else:
            print('Warning: could not set RST pins via sysfs; ensure RST tied high for testing')
    except Exception as e:
        print(f'Warning: sysfs RST setup failed: {e}')

try:
    # use mfrc522 (installed in the virtualenv)
    from mfrc522 import MFRC522
except Exception as e:
    print("Required library 'mfrc522' is not installed or failed to import.")
    print("Install it with: pip3 install mfrc522")
    raise


class DualRC522:
    """Manage two RC522 readers on the same SPI bus (CE0 and CE1).

    Contract:
    - Inputs: none (reads tags from hardware)
    - Outputs: prints 'reader1' or 'reader2' with UID when tag detected
    - Error modes: prints helpful messages on import/hardware errors
    - Success: continuously prints detected UIDs
    """

    def __init__(self,
                 bus=0,
                 device0=0, rst0=25,
                 device1=1, rst1=1):
        # Create two MFRC522 instances bound to spidev bus/device numbers.
        # MFRC522(bus=0, device=0, pin_rst=-1) -> device selects CE0 or CE1
        self.readers = []
        # reader1 on CE0 (we'll do our own reset; pass pin_rst=-1 to MFRC522)
        # perform reset sequence for reader1
        try:
            if use_rpigpio:
                GPIO.output(PIN_RST_1, GPIO.LOW)
                time.sleep(0.05)
                GPIO.output(PIN_RST_1, GPIO.HIGH)
                time.sleep(0.05)
            elif use_sysfs:
                sysfs_set_value(PIN_RST_1, False)
                time.sleep(0.05)
                sysfs_set_value(PIN_RST_1, True)
                time.sleep(0.05)
        except Exception:
            pass
        self.r1 = MFRC522(bus=bus, device=device0, pin_rst=-1)
        self.readers.append(("reader1", self.r1))

        # reader2 on CE1
        try:
            if use_rpigpio:
                GPIO.output(PIN_RST_2, GPIO.LOW)
                time.sleep(0.05)
                GPIO.output(PIN_RST_2, GPIO.HIGH)
                time.sleep(0.05)
            elif use_sysfs:
                sysfs_set_value(PIN_RST_2, False)
                time.sleep(0.05)
                sysfs_set_value(PIN_RST_2, True)
                time.sleep(0.05)
        except Exception:
            pass
        self.r2 = MFRC522(bus=bus, device=device1, pin_rst=-1)
        self.readers.append(("reader2", self.r2))

        self.running = False
        # debounce: map reader -> (last_uid_str, last_time)
        self.last_seen = {"reader1": (None, 0), "reader2": (None, 0)}

    def cleanup(self):
        for name, r in self.readers:
            try:
                r.cleanup()
            except Exception:
                pass

    def run(self, verbose=False, only_on_success=False):
        # only_on_success: when True, suppress per-loop debug output and
        # only print when a UID is successfully detected.
        print("Starting dual RC522 reader. Press Ctrl+C to exit.")
        if only_on_success:
            print("Mode: only print when a card is detected")
        self.running = True
        try:
            while self.running:
                for name, r in self.readers:
                    try:
                        status, TagType = r.MFRC522_Request(r.PICC_REQIDL)
                        # print verbose logs only when verbose requested and
                        # not in only_on_success mode
                        if verbose and not only_on_success:
                            print(f"{name} Request status={status}, TagType={TagType}")
                        if status == r.MI_OK:
                            status, uid = r.MFRC522_Anticoll()
                            if verbose and not only_on_success:
                                print(f"{name} Anticoll status={status}, uid={uid}")
                            if status == r.MI_OK and uid:
                                # uid is list of ints, format as hex
                                uid_str = ''.join([f"{x:02X}" for x in uid])
                                now = time.time()
                                last_uid, last_time = self.last_seen.get(name, (None, 0))
                                # debounce: ignore same UID within 1 second
                                if uid_str != last_uid or (now - last_time) > 1.0:
                                    print(f"{name} detected UID: {uid_str}")
                                    self.last_seen[name] = (uid_str, now)
                                # stop crypto
                                r.MFRC522_StopCrypto1()
                    except Exception as e:
                        print(f"{name} read error: {e}")
                time.sleep(0.1)
        except KeyboardInterrupt:
            print("Interrupted by user")
        finally:
            self.cleanup()
            print("Cleaned up and exiting")


def main():
    import argparse

    parser = argparse.ArgumentParser(description='Dual RC522 reader')
    parser.add_argument('--verbose', action='store_true', help='Show per-loop debug logs')
    parser.add_argument('--only-on-success', action='store_true', help='Only print when a tag is detected')
    args = parser.parse_args()

    dr = DualRC522()

    def sigint_handler(signum, frame):
        dr.running = False

    signal.signal(signal.SIGINT, sigint_handler)
    signal.signal(signal.SIGTERM, sigint_handler)

    dr.run(verbose=args.verbose, only_on_success=args.only_on_success)


if __name__ == '__main__':
    main()
