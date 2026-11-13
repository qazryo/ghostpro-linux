from __future__ import annotations

import datetime as dt
import os
from pathlib import Path
from typing import Optional

from . import protocol as p


def data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "ghostpro"


def backup_dir() -> Path:
    return data_dir() / "backups"


def daily_backup_path(day: Optional[dt.date] = None) -> Path:
    stamp = (day or dt.date.today()).strftime("%Y%m%d")
    return backup_dir() / f"flash-{stamp}.bin"


def timestamped_backup_path() -> Path:
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    return backup_dir() / f"flash-{stamp}.bin"


def save_image(image: bytes, path: Path) -> Path:
    if len(image) != p.FLASH_SIZE:
        raise ValueError(f"yedek {p.FLASH_SIZE} bayt olmalı")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(image)
    temporary.replace(path)
    return path


def ensure_daily_backup(device) -> Optional[Path]:
    path = daily_backup_path()
    if path.exists():
        return None
    return save_image(device.dump_flash(), path)
