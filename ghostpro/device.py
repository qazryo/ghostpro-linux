from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

from . import protocol as p
from .errors import (
    DeviceStatusError,
    GhostProError,
    PermissionDeniedError,
    ProtocolError,
    VerificationError,
)
from .hidraw import (
    DEVICE_NAME,
    MOUSE_PRODUCT_ID,
    VENDOR_ID,
    HidrawDevice,
    HidrawTransport,
    find_devices,
)

Progress = Optional[Callable[[int, int], None]]
WRITE_SETTLE_SECONDS = 0.03


@dataclass(frozen=True)
class DpiStage:
    index: int
    dpi: Optional[int]
    color: Optional[p.Rgb]


@dataclass(frozen=True)
class DeviceState:
    device: HidrawDevice
    firmware: Optional[str]
    battery: p.Battery
    led_bar: Optional[p.LedBar]
    dpi_led: Optional[p.DpiLed]
    stages: Tuple[DpiStage, ...]
    enabled_stages: int
    current_stage: Optional[int]
    led_off_units: Optional[int]
    move_off_led: Optional[bool]


@dataclass(frozen=True)
class RestoreResult:
    written: int
    failed_addresses: Tuple[int, ...]


class GhostPro:
    def __init__(self, info: HidrawDevice, transport: HidrawTransport) -> None:
        self.info = info
        self._transport = transport

    @classmethod
    def open(cls, path: Optional[str] = None, timeout: float = 1.0) -> "GhostPro":
        if path is not None:
            candidates = [HidrawDevice(path, VENDOR_ID, MOUSE_PRODUCT_ID, DEVICE_NAME)]
        else:
            candidates = find_devices()
        if not candidates:
            raise GhostProError(
                "Pusat Ghost Pro bulunamadı. Fareyi USB ile bağlayın veya 2.4G alıcıyı takın."
            )
        last_error: Optional[GhostProError] = None
        for info in candidates:
            device = cls(info, HidrawTransport(info.path, timeout=timeout))
            try:
                device.battery()
            except PermissionDeniedError:
                device.close()
                raise
            except GhostProError as exc:
                device.close()
                last_error = exc
                continue
            return device
        assert last_error is not None
        raise last_error

    def close(self) -> None:
        self._transport.close()

    def battery(self) -> p.Battery:
        return p.decode_battery(self._transport.request(p.CMD_BATTERY))

    def firmware(self) -> str:
        return p.decode_firmware(self._transport.request(p.CMD_READ_VERSION))

    def set_pc_driver_status(self, active: bool) -> None:
        self._transport.request(p.CMD_PC_DRIVER_STATUS, 0, 1, bytes([1 if active else 0]))

    def read_flash(self, address: int, length: int) -> bytes:
        if length <= 0 or address < 0 or address + length > p.FLASH_SIZE:
            raise ValueError("flash okuma aralığı geçersiz")
        out = bytearray()
        while len(out) < length:
            chunk = min(p.PAYLOAD_LENGTH, length - len(out))
            position = address + len(out)
            reply = self._transport.request(p.CMD_READ_FLASH, position, chunk)
            if reply.length != chunk:
                raise ProtocolError(f"adres {position}: {chunk} bayt bekleniyordu, {reply.length} geldi")
            out.extend(reply.data[:chunk])
        return bytes(out)

    def write_flash(self, address: int, data: bytes) -> None:
        if not 0 < len(data) <= p.PAYLOAD_LENGTH:
            raise ValueError(f"tek seferde 1-{p.PAYLOAD_LENGTH} bayt yazılabilir")
        if address < 0 or address + len(data) > p.FLASH_SIZE:
            raise ValueError("flash yazma adresi geçersiz")
        payload = bytes(data)
        self._transport.request(p.CMD_WRITE_FLASH, address, len(payload), payload)
        time.sleep(WRITE_SETTLE_SECONDS)
        if self.read_flash(address, len(payload)) != payload:
            raise VerificationError(f"adres {address}: yazılan veri doğrulanamadı")

    def dump_flash(self, progress: Progress = None) -> bytes:
        image = bytearray()
        for offset in range(0, p.FLASH_SIZE, p.PAYLOAD_LENGTH):
            size = min(p.PAYLOAD_LENGTH, p.FLASH_SIZE - offset)
            image.extend(self.read_flash(offset, size))
            if progress is not None:
                progress(len(image), p.FLASH_SIZE)
        return bytes(image)

    def restore_flash(self, image: bytes, progress: Progress = None) -> RestoreResult:
        if len(image) != p.FLASH_SIZE:
            raise ValueError(f"yedek dosyası {p.FLASH_SIZE} bayt olmalı")
        written = 0
        failed = []
        for offset in range(0, p.FLASH_SIZE, p.PAYLOAD_LENGTH):
            size = min(p.PAYLOAD_LENGTH, p.FLASH_SIZE - offset)
            target = image[offset:offset + size]
            if self.read_flash(offset, size) != target:
                try:
                    self.write_flash(offset, target)
                    written += 1
                except (VerificationError, DeviceStatusError):
                    failed.append(offset)
            if progress is not None:
                progress(offset + size, p.FLASH_SIZE)
        return RestoreResult(written=written, failed_addresses=tuple(failed))

    def led_bar(self) -> Optional[p.LedBar]:
        return p.decode_led_bar(self.read_flash(p.ADDR_LED_BAR, 9))

    def set_led_bar(self, led: p.LedBar) -> None:
        self.write_flash(p.ADDR_LED_BAR, p.encode_led_bar(led))

    def dpi_led(self) -> Optional[p.DpiLed]:
        return p.decode_dpi_led(self.read_flash(p.ADDR_DPI_LED, 8))

    def set_dpi_led(self, led: p.DpiLed) -> None:
        self.write_flash(p.ADDR_DPI_LED, p.encode_dpi_led(led))

    def dpi_stages(self) -> Tuple[DpiStage, ...]:
        records = self.read_flash(p.ADDR_DPI_RECORDS, 4 * p.DPI_STAGE_COUNT)
        colors = self.read_flash(p.ADDR_DPI_COLORS, 4 * p.DPI_STAGE_COUNT)
        stages = []
        for i in range(p.DPI_STAGE_COUNT):
            stages.append(DpiStage(
                index=i + 1,
                dpi=p.decode_dpi_record(records[4 * i:4 * i + 4]),
                color=p.decode_rgb_record(colors[4 * i:4 * i + 4]),
            ))
        return tuple(stages)

    def set_dpi_color(self, stage: int, rgb: p.Rgb) -> None:
        if not 1 <= stage <= p.DPI_STAGE_COUNT:
            raise ValueError(f"kademe 1-{p.DPI_STAGE_COUNT} arasında olmalı")
        self.write_flash(p.ADDR_DPI_COLORS + 4 * (stage - 1), p.encode_rgb_record(rgb))

    def enabled_stages(self) -> int:
        value = p.decode_scalar(self.read_flash(p.ADDR_MAX_DPI_STAGE, 2))
        if value is None:
            return p.DPI_STAGE_COUNT
        return min(max(value, 1), p.DPI_STAGE_COUNT)

    def current_stage(self) -> Optional[int]:
        value = p.decode_scalar(self.read_flash(p.ADDR_CURRENT_DPI_STAGE, 2))
        if value is None or value >= p.DPI_STAGE_COUNT:
            return None
        return value + 1

    def led_off_units(self) -> Optional[int]:
        return p.decode_scalar(self.read_flash(p.ADDR_LED_OFF_TIMER, 2))

    def set_led_off_units(self, units: int) -> None:
        self.write_flash(p.ADDR_LED_OFF_TIMER, p.encode_scalar(units))

    def move_off_led(self) -> Optional[bool]:
        value = p.decode_scalar(self.read_flash(p.ADDR_MOVE_OFF_LED, 2))
        return None if value is None else value != 0

    def set_move_off_led(self, enabled: bool) -> None:
        self.write_flash(p.ADDR_MOVE_OFF_LED, p.encode_scalar(1 if enabled else 0))

    def read_state(self) -> DeviceState:
        battery = self.battery()
        try:
            firmware: Optional[str] = self.firmware()
        except (ProtocolError, DeviceStatusError):
            firmware = None
        return DeviceState(
            device=self.info,
            firmware=firmware,
            battery=battery,
            led_bar=self.led_bar(),
            dpi_led=self.dpi_led(),
            stages=self.dpi_stages(),
            enabled_stages=self.enabled_stages(),
            current_stage=self.current_stage(),
            led_off_units=self.led_off_units(),
            move_off_led=self.move_off_led(),
        )
