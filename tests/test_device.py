import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path

from ghostpro import protocol as p
from ghostpro.device import GhostPro
from ghostpro.errors import DeviceStatusError, DeviceTimeoutError
from ghostpro.hidraw import HidrawDevice, HidrawTransport, find_devices, has_config_channel


def make_reply(command, status=0, address=0, length=0, data=b"", report_id=0x08):
    raw = bytearray(17)
    raw[0] = report_id
    raw[1] = command
    raw[2] = status
    raw[3] = address >> 8
    raw[4] = address & 0xFF
    raw[5] = length
    raw[6:6 + len(data)] = data
    raw[16] = p.checksum(raw[:16])
    return bytes(raw)


class FakeMouse:
    """Gerçek cihazın yerine geçen, socketpair üzerinden konuşan sahte fare."""

    def __init__(self, status_for=None, silent=False, noise=False):
        self.flash = bytearray(p.FLASH_SIZE)
        self.flash[0:16] = bytes(16)
        self.status_for = status_for
        self.silent = silent
        self.noise = noise
        self.host, self.device = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while True:
            try:
                raw = self.device.recv(64)
            except OSError:
                return
            if not raw:
                return
            if self.silent:
                continue
            if self.noise:
                self.device.send(make_reply(0x10, report_id=0x10, data=b"\x01\x02"))
            command = raw[1]
            address = (raw[3] << 8) | raw[4]
            length = raw[5]
            if self.status_for == command:
                self.device.send(make_reply(command, status=0x01, address=address, length=length))
                continue
            if command == p.CMD_BATTERY:
                reply = make_reply(command, length=2, data=bytes((84, 1, 0x0F, 0xAC)))
            elif command == p.CMD_READ_FLASH:
                reply = make_reply(command, address=address, length=length,
                                   data=bytes(self.flash[address:address + length]))
            elif command == p.CMD_WRITE_FLASH:
                self.flash[address:address + length] = raw[6:6 + length]
                reply = make_reply(command, address=address, length=length)
            elif command == p.CMD_READ_VERSION:
                reply = make_reply(command, data=bytes((1, 0x24)))
            else:
                reply = make_reply(command, length=length)
            self.device.send(reply)

    def close(self):
        self.host.close()
        self.device.close()

    def ghost(self):
        info = HidrawDevice("/dev/fake", 0x3554, 0xF511, "Fake")
        return GhostPro(info, HidrawTransport.attach(os.dup(self.host.fileno()), timeout=0.5))


class GhostProTests(unittest.TestCase):
    def setUp(self):
        self.mouse = FakeMouse()
        self.ghost = self.mouse.ghost()

    def tearDown(self):
        self.ghost.close()
        self.mouse.close()

    def test_battery(self):
        battery = self.ghost.battery()
        self.assertEqual((battery.percent, battery.charging, battery.millivolts), (84, True, 4012))

    def test_led_bar_write_and_read_back(self):
        led = p.LedBar(mode=2, color=(255, 136, 0), speed=5, brightness=7, enabled=True)
        self.ghost.set_led_bar(led)
        self.assertEqual(bytes(self.mouse.flash[160:169]), p.encode_led_bar(led))
        self.assertEqual(self.ghost.led_bar(), led)

    def test_dpi_led_and_colors(self):
        self.ghost.set_dpi_led(p.DpiLed(effect=1, brightness=4, speed=2))
        self.assertEqual(self.ghost.dpi_led().brightness, 4)
        self.ghost.set_dpi_color(3, (0, 255, 0))
        self.assertEqual(bytes(self.mouse.flash[44 + 8:44 + 12]), p.encode_rgb_record((0, 255, 0)))

    def test_move_off_and_idle_timer(self):
        self.ghost.set_move_off_led(True)
        self.assertTrue(self.ghost.move_off_led())
        self.ghost.set_led_off_units(30)
        self.assertEqual(self.ghost.led_off_units(), 30)

    def test_dump_flash_returns_full_image(self):
        image = self.ghost.dump_flash()
        self.assertEqual(len(image), p.FLASH_SIZE)

    def test_read_state_collects_all_sections(self):
        self.ghost.set_led_bar(p.LedBar(mode=5, color=(1, 2, 3), speed=4, brightness=6, enabled=True))
        state = self.ghost.read_state()
        self.assertEqual(state.battery.percent, 84)
        self.assertEqual(state.led_bar.mode, 5)
        self.assertEqual(len(state.stages), p.DPI_STAGE_COUNT)
        self.assertEqual(state.firmware, "v1.24")


class TransportErrorTests(unittest.TestCase):
    def test_unrelated_reports_are_skipped(self):
        mouse = FakeMouse(noise=True)
        try:
            self.assertEqual(mouse.ghost().battery().percent, 84)
        finally:
            mouse.close()

    def test_device_status_error(self):
        mouse = FakeMouse(status_for=p.CMD_BATTERY)
        ghost = mouse.ghost()
        try:
            with self.assertRaises(DeviceStatusError):
                ghost.battery()
        finally:
            ghost.close()
            mouse.close()

    def test_timeout_when_device_silent(self):
        mouse = FakeMouse(silent=True)
        ghost = mouse.ghost()
        try:
            with self.assertRaises(DeviceTimeoutError):
                ghost.battery()
        finally:
            ghost.close()
            mouse.close()


class DiscoveryTests(unittest.TestCase):
    CONFIG_DESCRIPTOR = bytes.fromhex(
        "06 02 ff 09 02 a1 01 85 08 15 00 26 ff 00 75 08 95 10 81 02 91 02 c0"
    ).replace(b" ", b"")

    def test_config_channel_detection(self):
        self.assertTrue(has_config_channel(bytes.fromhex("06 02 ff 09 02 a1 01 85 08 15 00 26 ff 00 75 08 95 10 81 02 c0".replace(" ", ""))))
        self.assertFalse(has_config_channel(bytes.fromhex("05 01 09 06 a1 01 c0")))

    def test_find_devices_filters_by_vid_pid_and_descriptor(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            layout = {
                "hidraw1": ("0003:00003554:0000F512", "Compx GHOST PRO Wireless gaming mouse", True),
                "hidraw2": ("0003:00003554:0000F999", "Other", True),
                "hidraw3": ("0003:00003554:0000F511", "Compx GHOST PRO gaming mouse", False),
            }
            for name, (hid_id, hid_name, has_config) in layout.items():
                device_dir = root / name / "device"
                device_dir.mkdir(parents=True)
                (device_dir / "uevent").write_text(f"HID_ID={hid_id}\nHID_NAME={hid_name}\n")
                descriptor = self.CONFIG_DESCRIPTOR if has_config else bytes.fromhex("05010906a101c0")
                (device_dir / "report_descriptor").write_bytes(descriptor)
            devices = find_devices(root)
            self.assertEqual([d.path for d in devices], ["/dev/hidraw1"])
            self.assertEqual(devices[0].product_id, 0xF512)


if __name__ == "__main__":
    unittest.main()
