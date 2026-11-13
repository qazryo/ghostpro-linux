from __future__ import annotations

import errno
import os
import re
import select
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from .errors import (
    DeviceDisconnectedError,
    DeviceNotFoundError,
    DeviceStatusError,
    DeviceTimeoutError,
    PermissionDeniedError,
)
from .protocol import CMD_READ_FLASH, CMD_WRITE_FLASH, Reply, build_request, parse_reply

VENDOR_ID = 0x3554
MOUSE_PRODUCT_ID = 0xF511
RECEIVER_PRODUCT_ID = 0xF512
SUPPORTED_PRODUCT_IDS = (MOUSE_PRODUCT_ID, RECEIVER_PRODUCT_ID)
CONFIG_USAGE_PAGE = 0xFF02
CONFIG_REPORT_ID = 0x08
CONFIG_REPORT_COUNT = 16
DEVICE_NAME = "Pusat Ghost Pro"
SYSFS_HIDRAW = Path("/sys/class/hidraw")


@dataclass(frozen=True)
class HidrawDevice:
    path: str
    vendor_id: int
    product_id: int
    name: str

    @property
    def is_mouse(self) -> bool:
        return self.product_id == MOUSE_PRODUCT_ID


@dataclass(frozen=True)
class ReportItem:
    kind: str
    usage_page: int
    report_id: int
    count: int
    size: int


def parse_report_items(descriptor: bytes) -> List[ReportItem]:
    items: List[ReportItem] = []
    usage_page = report_id = count = size = 0
    stack = []
    i = 0
    while i < len(descriptor):
        prefix = descriptor[i]
        if prefix == 0xFE:
            if i + 1 >= len(descriptor):
                break
            i += 3 + descriptor[i + 1]
            continue
        data_len = 4 if (prefix & 0x03) == 3 else (prefix & 0x03)
        item_type = (prefix >> 2) & 0x03
        tag = (prefix >> 4) & 0x0F
        if i + 1 + data_len > len(descriptor):
            break
        value = int.from_bytes(descriptor[i + 1:i + 1 + data_len], "little") if data_len else 0
        i += 1 + data_len
        if item_type == 1:
            if tag == 0x0:
                usage_page = value
            elif tag == 0x7:
                size = value
            elif tag == 0x8:
                report_id = value
            elif tag == 0x9:
                count = value
            elif tag == 0xA:
                stack.append((usage_page, report_id, count, size))
            elif tag == 0xB and stack:
                usage_page, report_id, count, size = stack.pop()
        elif item_type == 0 and tag in (0x8, 0x9, 0xB):
            kind = {0x8: "input", 0x9: "output", 0xB: "feature"}[tag]
            items.append(ReportItem(kind, usage_page, report_id, count, size))
    return items


def has_config_channel(descriptor: bytes) -> bool:
    return any(
        item.kind in ("input", "output")
        and item.usage_page == CONFIG_USAGE_PAGE
        and item.report_id == CONFIG_REPORT_ID
        and item.count == CONFIG_REPORT_COUNT
        for item in parse_report_items(descriptor)
    )


def _read_uevent(path: Path) -> dict:
    props = {}
    for line in path.read_text(errors="replace").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            props[key.strip()] = value.strip()
    return props


def _natural_key(path: Path) -> int:
    match = re.search(r"(\d+)$", path.name)
    return int(match.group(1)) if match else 0


def find_devices(sysfs: Path = SYSFS_HIDRAW) -> List[HidrawDevice]:
    found: List[HidrawDevice] = []
    if not sysfs.is_dir():
        return found
    for node in sorted(sysfs.glob("hidraw*"), key=_natural_key):
        device_dir = node / "device"
        try:
            props = _read_uevent(device_dir / "uevent")
            descriptor = (device_dir / "report_descriptor").read_bytes()
        except OSError:
            continue
        parts = props.get("HID_ID", "").split(":")
        if len(parts) != 3:
            continue
        try:
            vendor = int(parts[1], 16)
            product = int(parts[2], 16)
        except ValueError:
            continue
        if vendor != VENDOR_ID or product not in SUPPORTED_PRODUCT_IDS:
            continue
        if not has_config_channel(descriptor):
            continue
        found.append(HidrawDevice(
            path=f"/dev/{node.name}",
            vendor_id=vendor,
            product_id=product,
            name=props.get("HID_NAME") or DEVICE_NAME,
        ))
    found.sort(key=lambda device: not device.is_mouse)
    return found


class HidrawTransport:
    def __init__(self, path: str, timeout: float = 1.0) -> None:
        self.path = path
        self.timeout = timeout
        self._fd: Optional[int] = None
        self._lock = threading.RLock()

    @classmethod
    def attach(cls, fd: int, timeout: float = 1.0) -> "HidrawTransport":
        transport = cls("<fd>", timeout)
        transport._fd = fd
        return transport

    @property
    def is_open(self) -> bool:
        return self._fd is not None

    def open(self) -> None:
        with self._lock:
            if self._fd is not None:
                return
            try:
                self._fd = os.open(self.path, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
            except PermissionError as exc:
                raise PermissionDeniedError(
                    f"{self.path} için erişim izni yok. Önce udev kuralını kurun: "
                    "sudo ./scripts/install-udev-rule.sh (ardından fareyi yeniden takın)."
                ) from exc
            except FileNotFoundError as exc:
                raise DeviceNotFoundError(f"{self.path} bulunamadı.") from exc

    def close(self) -> None:
        with self._lock:
            if self._fd is not None:
                try:
                    os.close(self._fd)
                finally:
                    self._fd = None

    def request(self, command: int, address: int = 0, length: int = 0,
                data: bytes = b"", timeout: Optional[float] = None) -> Reply:
        frame = build_request(command, address, length, data)
        wait = self.timeout if timeout is None else timeout
        with self._lock:
            self.open()
            self._drain()
            self._send(frame)
            deadline = time.monotonic() + wait
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise DeviceTimeoutError(
                        "Cihaz yanıt vermedi. Fare uyuyor olabilir; fareyi oynatıp tekrar deneyin."
                    )
                raw = self._receive(remaining)
                if raw is None:
                    continue
                reply = parse_reply(raw)
                if reply is None or reply.command != command:
                    continue
                if command in (CMD_READ_FLASH, CMD_WRITE_FLASH) and reply.address != address:
                    continue
                if reply.status != 0:
                    raise DeviceStatusError(command, reply.status)
                return reply

    def _send(self, frame: bytes) -> None:
        for _ in range(50):
            try:
                written = os.write(self._fd, frame)
            except BlockingIOError:
                time.sleep(0.005)
                continue
            except OSError as exc:
                if exc.errno in (errno.ENODEV, errno.EIO, errno.ENXIO):
                    self.close()
                    raise DeviceDisconnectedError("Cihaz bağlantısı koptu.") from exc
                raise
            if written == len(frame):
                return
        raise DeviceTimeoutError("Cihaza komut gönderilemedi.")

    def _receive(self, timeout: float) -> Optional[bytes]:
        if self._fd is None:
            return None
        ready, _, _ = select.select([self._fd], [], [], max(timeout, 0.0))
        if not ready:
            return None
        try:
            return os.read(self._fd, 64)
        except BlockingIOError:
            return None
        except OSError as exc:
            if exc.errno in (errno.ENODEV, errno.EIO, errno.ENXIO):
                self.close()
                raise DeviceDisconnectedError("Cihaz bağlantısı koptu.") from exc
            raise

    def _drain(self) -> None:
        for _ in range(64):
            if self._receive(0) is None:
                break
