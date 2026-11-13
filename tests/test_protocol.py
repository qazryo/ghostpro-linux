import unittest

from ghostpro import protocol as p
from ghostpro.errors import ProtocolError


class ChecksumAndFrameTests(unittest.TestCase):
    def test_battery_request_matches_known_frame(self):
        frame = p.build_request(p.CMD_BATTERY)
        self.assertEqual(frame.hex(), "08040000000000000000000000000000" + "49")

    def test_frame_sums_to_0x55(self):
        frame = p.build_request(p.CMD_WRITE_FLASH, 160, 9, bytes(range(9)))
        self.assertEqual(sum(frame) & 0xFF, 0x55)

    def test_parse_reply_round_trip(self):
        raw = bytearray(17)
        raw[0] = 0x08
        raw[1] = p.CMD_READ_FLASH
        raw[3], raw[4], raw[5] = 0x00, 0xA0, 3
        raw[6:9] = bytes((1, 2, 3))
        raw[16] = p.checksum(raw[:16])
        reply = p.parse_reply(bytes(raw))
        self.assertIsNotNone(reply)
        self.assertEqual(reply.address, 160)
        self.assertEqual(reply.data[:3], bytes((1, 2, 3)))

    def test_parse_reply_rejects_bad_checksum(self):
        raw = bytearray(p.build_request(p.CMD_BATTERY))
        raw[16] ^= 0xFF
        self.assertIsNone(p.parse_reply(bytes(raw)))

    def test_parse_reply_accepts_stripped_report_id(self):
        frame = p.build_request(p.CMD_BATTERY)
        self.assertIsNotNone(p.parse_reply(frame[1:]) if frame[1] == p.CMD_BATTERY else None)

    def test_request_rejects_oversized_payload(self):
        with self.assertRaises(ValueError):
            p.build_request(p.CMD_WRITE_FLASH, 0, 11, bytes(11))


class BatteryTests(unittest.TestCase):
    def test_decode_battery(self):
        raw = bytearray(17)
        raw[0], raw[1], raw[5] = 0x08, p.CMD_BATTERY, 2
        raw[6], raw[7], raw[8], raw[9] = 84, 1, 0x0F, 0xAC
        raw[16] = p.checksum(raw[:16])
        battery = p.decode_battery(p.parse_reply(bytes(raw)))
        self.assertEqual(battery.percent, 84)
        self.assertTrue(battery.charging)
        self.assertEqual(battery.millivolts, 0x0FAC)

    def test_decode_battery_rejects_invalid_percent(self):
        raw = bytearray(17)
        raw[0], raw[1], raw[6] = 0x08, p.CMD_BATTERY, 150
        raw[16] = p.checksum(raw[:16])
        with self.assertRaises(ProtocolError):
            p.decode_battery(p.parse_reply(bytes(raw)))


class LedEncodingTests(unittest.TestCase):
    def test_default_led_bar_vector(self):
        data = p.encode_led_bar(p.LedBar(mode=1, color=(255, 255, 255), speed=8, brightness=9, enabled=True))
        self.assertEqual(data.hex(), "01ffffff0809" + "46" + "01" + "54")

    def test_led_bar_round_trip(self):
        led = p.LedBar(mode=2, color=(255, 136, 0), speed=5, brightness=7, enabled=True)
        self.assertEqual(p.decode_led_bar(p.encode_led_bar(led)), led)

    def test_led_bar_bad_checksum_returns_none(self):
        data = bytearray(p.encode_led_bar(p.LedBar()))
        data[6] ^= 0x01
        self.assertIsNone(p.decode_led_bar(bytes(data)))

    def test_led_bar_rejects_out_of_range_values(self):
        with self.assertRaises(ValueError):
            p.encode_led_bar(p.LedBar(mode=9))
        with self.assertRaises(ValueError):
            p.encode_led_bar(p.LedBar(brightness=10))

    def test_default_dpi_led_vector(self):
        data = p.encode_dpi_led(p.DpiLed(effect=2, brightness=5, speed=3))
        self.assertEqual(data.hex(), "025380d503520154")

    def test_dpi_led_round_trip(self):
        led = p.DpiLed(effect=1, brightness=10, speed=2)
        decoded = p.decode_dpi_led(p.encode_dpi_led(led))
        self.assertEqual(decoded.effect, 1)
        self.assertEqual(decoded.brightness, 10)

    def test_dpi_off_clears_enable_flag(self):
        decoded = p.decode_dpi_led(p.encode_dpi_led(p.DpiLed(effect=0, brightness=3, speed=1)))
        self.assertEqual(decoded.effect, 0)


class DpiAndColorTests(unittest.TestCase):
    def test_rgb_record_vector(self):
        self.assertEqual(p.encode_rgb_record((255, 0, 0)).hex(), "ff000056")
        self.assertEqual(p.decode_rgb_record(bytes.fromhex("ff000056")), (255, 0, 0))

    def test_dpi_record_400_and_26000(self):
        self.assertEqual(p.decode_dpi_record(bytes.fromhex("07070047")), 400)
        self.assertEqual(p.decode_dpi_record(bytes.fromhex("0707" + "88" + "bf")), 26000)

    def test_color_parsing(self):
        self.assertEqual(p.parse_color("#ff8800"), (255, 136, 0))
        self.assertEqual(p.format_color((255, 136, 0)), "#ff8800")
        with self.assertRaises(ValueError):
            p.parse_color("#xyz")


if __name__ == "__main__":
    unittest.main()
