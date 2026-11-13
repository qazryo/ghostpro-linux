"""Pusat Ghost Pro (USB 3554:f511 / alıcı 3554:f512) HID protokolü.

Cihaz 0xFF02 kullanım sayfasındaki arayüz üzerinden 17 baytlık raporlarla konuşur:

    [0]     0x08      rapor kimliği
    [1]     komut
    [2]     durum     (yanıtta 0 = başarılı)
    [3..4]  adres     (büyük endian)
    [5]     uzunluk   (okumada istenen, yazmada gönderilen bayt sayısı)
    [6..15] veri      (en fazla 10 bayt)
    [16]    sağlama   (17 baytın toplamı 0x55 olacak şekilde)

Ayarlar flash belleğinde tutulur. Değerler genellikle yanındaki sağlama baytıyla
birlikte saklanır: sağlama = (0x55 - değerlerin toplamı) mod 256.
Adres haritası üretici sürücüsünün (Mouse Drive Beta) yerel veri ayrıştırıcısından
çıkarıldı.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional, Tuple

from .errors import ProtocolError

REPORT_ID = 0x08
FRAME_LENGTH = 17
PAYLOAD_LENGTH = 10
CHECKSUM_TOTAL = 0x55

CMD_PC_DRIVER_STATUS = 0x02
CMD_BATTERY = 0x04
CMD_WRITE_FLASH = 0x07
CMD_READ_FLASH = 0x08
CMD_READ_VERSION = 0x12

FLASH_SIZE = 6912
DPI_STAGE_COUNT = 8

ADDR_MAX_DPI_STAGE = 2
ADDR_CURRENT_DPI_STAGE = 4
ADDR_DPI_RECORDS = 12
ADDR_DPI_COLORS = 44
ADDR_DPI_LED = 76
ADDR_LED_BAR = 160
ADDR_LED_OFF_TIMER = 173
ADDR_MOVE_OFF_LED = 179

Rgb = Tuple[int, int, int]

LED_MODES = {
    0: "Kapalı",
    1: "Gökkuşağı (hareketli)",
    2: "Tek renk",
    3: "Gökkuşağı (sabit)",
    4: "Neon",
    5: "Gökkuşağı (yanıp sönen)",
}
LED_MODE_CONTROLS = {
    0: frozenset(),
    1: frozenset({"brightness", "speed"}),
    2: frozenset({"brightness", "speed", "color"}),
    3: frozenset({"brightness", "color"}),
    4: frozenset({"brightness", "speed"}),
    5: frozenset({"brightness", "speed"}),
}
LED_LEVEL_MAX = 9

DPI_EFFECTS = {0: "Kapalı", 1: "Sabit", 2: "Nefes"}
DPI_EFFECT_CONTROLS = {
    0: frozenset(),
    1: frozenset({"brightness"}),
    2: frozenset({"speed"}),
}
DPI_BRIGHTNESS_BYTES = {
    1: 0x10, 2: 0x1E, 3: 0x3C, 4: 0x5A, 5: 0x80,
    6: 0x96, 7: 0xB4, 8: 0xD2, 9: 0xE6, 10: 0xFF,
}

LED_OFF_OPTIONS = (
    (1, "10 saniye"), (3, "30 saniye"), (6, "1 dakika"), (30, "5 dakika"),
    (60, "10 dakika"), (90, "15 dakika"), (120, "20 dakika"), (150, "25 dakika"),
    (180, "30 dakika"), (210, "35 dakika"), (240, "40 dakika"),
)  # değer 10 saniyelik birimdir


def checksum(values: Iterable[int]) -> int:
    return (CHECKSUM_TOTAL - sum(values)) & 0xFF


def _check_byte(value: int, label: str) -> int:
    if not 0 <= value <= 0xFF:
        raise ValueError(f"{label} 0-255 aralığında olmalı")
    return value


def _check_range(value: int, low: int, high: int, label: str) -> int:
    if not low <= value <= high:
        raise ValueError(f"{label} {low}-{high} aralığında olmalı")
    return value


@dataclass(frozen=True)
class Reply:
    command: int
    status: int
    address: int
    length: int
    data: bytes


def build_request(command: int, address: int = 0, length: int = 0, data: bytes = b"") -> bytes:
    _check_byte(command, "komut")
    _check_range(address, 0, 0xFFFF, "adres")
    _check_byte(length, "uzunluk")
    if len(data) > PAYLOAD_LENGTH:
        raise ValueError(f"en fazla {PAYLOAD_LENGTH} bayt veri gönderilebilir")
    frame = bytearray(FRAME_LENGTH)
    frame[0] = REPORT_ID
    frame[1] = command
    frame[3] = address >> 8
    frame[4] = address & 0xFF
    frame[5] = length
    frame[6:6 + len(data)] = data
    frame[16] = checksum(frame[:16])
    return bytes(frame)


def parse_reply(raw: bytes) -> Optional[Reply]:
    raw = bytes(raw)
    if len(raw) == FRAME_LENGTH - 1:
        raw = bytes([REPORT_ID]) + raw
    if len(raw) != FRAME_LENGTH or raw[0] != REPORT_ID:
        return None
    if sum(raw) & 0xFF != CHECKSUM_TOTAL:
        return None
    return Reply(
        command=raw[1],
        status=raw[2],
        address=(raw[3] << 8) | raw[4],
        length=raw[5],
        data=raw[6:16],
    )


@dataclass(frozen=True)
class Battery:
    percent: int
    charging: bool
    millivolts: int


def decode_battery(reply: Reply) -> Battery:
    percent = reply.data[0]
    if percent > 100:
        raise ProtocolError(f"geçersiz pil değeri: %{percent}")
    return Battery(
        percent=percent,
        charging=reply.data[1] == 1,
        millivolts=(reply.data[2] << 8) | reply.data[3],
    )


def decode_firmware(reply: Reply) -> str:
    return f"v{reply.data[0]}.{reply.data[1]:02x}"


def encode_scalar(value: int) -> bytes:
    _check_byte(value, "değer")
    return bytes((value, checksum((value,))))


def decode_scalar(data: bytes) -> Optional[int]:
    value, check = data[0], data[1]
    return value if checksum((value,)) == check else None


@dataclass(frozen=True)
class LedBar:
    mode: int = 1
    color: Rgb = (255, 255, 255)
    speed: int = 8
    brightness: int = 9
    enabled: bool = True


def encode_led_bar(led: LedBar) -> bytes:
    _check_range(led.mode, 0, max(LED_MODES), "LED modu")
    _check_range(led.speed, 0, LED_LEVEL_MAX, "LED hızı")
    _check_range(led.brightness, 0, LED_LEVEL_MAX, "LED parlaklığı")
    for channel in led.color:
        _check_byte(channel, "renk")
    body = bytes((led.mode, *led.color, led.speed, led.brightness))
    enable = 1 if led.enabled else 0
    return body + bytes((checksum(body), enable, checksum((enable,))))


def decode_led_bar(data: bytes) -> Optional[LedBar]:
    if len(data) != 9:
        raise ValueError("LED bloğu 9 bayt olmalı")
    if checksum(data[:6]) != data[6] or checksum(data[7:8]) != data[8]:
        return None
    return LedBar(
        mode=data[0],
        color=(data[1], data[2], data[3]),
        speed=data[4],
        brightness=data[5],
        enabled=data[7] != 0,
    )


@dataclass(frozen=True)
class DpiLed:
    effect: int = 0
    brightness: int = 5
    speed: int = 3


def dpi_brightness_level(value: int) -> int:
    if value % 30 == 0:
        return value // 30 + 1
    return {16: 1, 128: 5, 230: 9, 255: 10}.get(value, 5)


def encode_dpi_led(led: DpiLed) -> bytes:
    _check_range(led.effect, 0, max(DPI_EFFECTS), "DPI efekti")
    _check_range(led.brightness, 1, 10, "DPI parlaklığı")
    _check_range(led.speed, 1, 5, "DPI hızı")
    enable = 0 if led.effect == 0 else 1
    out = bytearray()
    for value in (led.effect, DPI_BRIGHTNESS_BYTES[led.brightness], led.speed, enable):
        out += bytes((value, checksum((value,))))
    return bytes(out)


def decode_dpi_led(data: bytes) -> Optional[DpiLed]:
    if len(data) != 8:
        raise ValueError("DPI ışık bloğu 8 bayt olmalı")
    values = []
    for i in range(0, 8, 2):
        if checksum((data[i],)) != data[i + 1]:
            return None
        values.append(data[i])
    mode, brightness_byte, speed, enable = values
    effect = mode if enable and mode in (1, 2) else 0
    return DpiLed(effect=effect, brightness=dpi_brightness_level(brightness_byte), speed=speed)


def encode_rgb_record(rgb: Rgb) -> bytes:
    values = tuple(_check_byte(channel, "renk") for channel in rgb)
    return bytes(values + (checksum(values),))


def decode_rgb_record(data: bytes) -> Optional[Rgb]:
    if checksum(data[:3]) != data[3]:
        return None
    return (data[0], data[1], data[2])


def decode_dpi_record(data: bytes) -> Optional[int]:
    x, y, flags, check = data[0], data[1], data[2], data[3]
    if checksum((x, y, flags)) != check:
        return None
    raw = x | (((flags >> 2) & 0x03) << 8)
    return (raw + 1) * 50


def parse_color(text: str) -> Rgb:
    cleaned = text.strip().lstrip("#")
    if len(cleaned) != 6 or any(c not in "0123456789abcdefABCDEF" for c in cleaned):
        raise ValueError(f"geçersiz renk: {text} (örnek: #ff8800)")
    return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))


def format_color(rgb: Rgb) -> str:
    return "#%02x%02x%02x" % rgb
