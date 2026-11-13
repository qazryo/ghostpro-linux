from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import List, Optional

from . import protocol as p
from .backup import ensure_daily_backup, save_image, timestamped_backup_path
from .device import DeviceState, GhostPro
from .errors import GhostProError
from .hidraw import find_devices

LED_MODE_BY_NAME = {
    "off": 0,
    "rainbow-moving": 1,
    "single": 2,
    "rainbow-fixed": 3,
    "neon": 4,
    "rainbow-flicker": 5,
}
DPI_EFFECT_BY_NAME = {"off": 0, "fixed": 1, "breathing": 2}


def _battery_text(battery: p.Battery) -> str:
    state = "şarj oluyor" if battery.charging else "pilde"
    return f"Pil: %{battery.percent} ({state}), {battery.millivolts / 1000:.3f} V"


def _print_state(state: DeviceState) -> None:
    print(f"Cihaz: {state.device.name} ({state.device.path})")
    print(f"Fare yazılımı: {state.firmware or 'bilinmiyor'}")
    print(_battery_text(state.battery))
    led = state.led_bar
    if led is None:
        print("RGB: okunamadı (sağlama hatası)")
    else:
        mode = p.LED_MODES.get(led.mode, str(led.mode)) if led.enabled else p.LED_MODES[0]
        print(
            f"RGB: {mode}, renk {p.format_color(led.color)}, "
            f"parlaklık {led.brightness}/{p.LED_LEVEL_MAX}, hız {led.speed}/{p.LED_LEVEL_MAX}"
        )
    dpi = state.dpi_led
    if dpi is None:
        print("DPI ışığı: okunamadı (sağlama hatası)")
    else:
        print(f"DPI ışığı: {p.DPI_EFFECTS[dpi.effect]}, parlaklık {dpi.brightness}/10, hız {dpi.speed}/5")
    print(f"Aktif DPI kademe sayısı: {state.enabled_stages}")
    for stage in state.stages:
        if stage.index > state.enabled_stages:
            continue
        dpi_text = f"{stage.dpi} DPI" if stage.dpi is not None else "DPI okunamadı"
        color_text = p.format_color(stage.color) if stage.color is not None else "renk okunamadı"
        marker = " (aktif)" if stage.index == state.current_stage else ""
        print(f"  Kademe {stage.index}: {dpi_text}, {color_text}{marker}")
    if state.led_off_units is not None:
        seconds = state.led_off_units * 10
        print(f"LED kapanma süresi: {seconds} saniye")
    if state.move_off_led is not None:
        print(f"Hareket edince LED kapat: {'evet' if state.move_off_led else 'hayır'}")


def _ensure_backup(device: GhostPro) -> None:
    path = ensure_daily_backup(device)
    if path is not None:
        print(f"Günlük flash yedeği alındı: {path}")


def cmd_devices(_args: argparse.Namespace) -> int:
    devices = find_devices()
    if not devices:
        print("Desteklenen cihaz bulunamadı (3554:f511 veya 3554:f512).")
        return 1
    for device in devices:
        print(f"{device.path}  {device.vendor_id:04x}:{device.product_id:04x}  {device.name}")
    return 0


def cmd_battery(args: argparse.Namespace) -> int:
    device = GhostPro.open()
    try:
        while True:
            print(_battery_text(device.battery()), flush=True)
            if not args.watch:
                return 0
            time.sleep(args.watch)
    except KeyboardInterrupt:
        return 0
    finally:
        device.close()


def cmd_status(_args: argparse.Namespace) -> int:
    device = GhostPro.open()
    try:
        _print_state(device.read_state())
    finally:
        device.close()
    return 0


def cmd_rgb(args: argparse.Namespace) -> int:
    device = GhostPro.open()
    try:
        current = device.led_bar() or p.LedBar()
        if args.mode is None and args.color is None and args.brightness is None and args.speed is None:
            mode = p.LED_MODES.get(current.mode, str(current.mode)) if current.enabled else p.LED_MODES[0]
            print(f"RGB: {mode}, renk {p.format_color(current.color)}, "
                  f"parlaklık {current.brightness}, hız {current.speed}")
            return 0
        mode = current.mode
        enabled = current.enabled
        if args.mode is not None:
            mode = LED_MODE_BY_NAME[args.mode]
            enabled = mode != 0
        color = p.parse_color(args.color) if args.color else current.color
        led = p.LedBar(
            mode=mode,
            color=color,
            speed=args.speed if args.speed is not None else current.speed,
            brightness=args.brightness if args.brightness is not None else current.brightness,
            enabled=enabled,
        )
        _ensure_backup(device)
        device.set_led_bar(led)
        print("RGB ayarı kaydedildi.")
    finally:
        device.close()
    return 0


def cmd_dpi_light(args: argparse.Namespace) -> int:
    device = GhostPro.open()
    try:
        current = device.dpi_led() or p.DpiLed()
        effect = DPI_EFFECT_BY_NAME[args.effect] if args.effect is not None else current.effect
        led = p.DpiLed(
            effect=effect,
            brightness=args.brightness if args.brightness is not None else current.brightness,
            speed=args.speed if args.speed is not None else current.speed,
        )
        _ensure_backup(device)
        device.set_dpi_led(led)
        print(f"DPI ışığı kaydedildi: {p.DPI_EFFECTS[led.effect]}, "
              f"parlaklık {led.brightness}, hız {led.speed}")
    finally:
        device.close()
    return 0


def cmd_dpi_color(args: argparse.Namespace) -> int:
    rgb = p.parse_color(args.color)
    device = GhostPro.open()
    try:
        _ensure_backup(device)
        device.set_dpi_color(args.stage, rgb)
        print(f"Kademe {args.stage} rengi {p.format_color(rgb)} olarak kaydedildi.")
    finally:
        device.close()
    return 0


def cmd_idle_off(args: argparse.Namespace) -> int:
    units_wanted = max(1, round(args.seconds / 10))
    units, label = min(p.LED_OFF_OPTIONS, key=lambda option: abs(option[0] - units_wanted))
    device = GhostPro.open()
    try:
        _ensure_backup(device)
        device.set_led_off_units(units)
        print(f"LED kapanma süresi: {label}")
    finally:
        device.close()
    return 0


def cmd_move_off(args: argparse.Namespace) -> int:
    device = GhostPro.open()
    try:
        _ensure_backup(device)
        device.set_move_off_led(args.state == "on")
        print(f"Hareket edince LED kapat: {'evet' if args.state == 'on' else 'hayır'}")
    finally:
        device.close()
    return 0


def _progress(done: int, total: int) -> None:
    if done == total or done % (total // 10) < p.PAYLOAD_LENGTH:
        print(f"  {done * 100 // total}%", file=sys.stderr, flush=True)


def cmd_backup(args: argparse.Namespace) -> int:
    device = GhostPro.open()
    try:
        image = device.dump_flash(progress=_progress)
    finally:
        device.close()
    path = save_image(image, Path(args.file) if args.file else timestamped_backup_path())
    print(f"Flash yedeği kaydedildi: {path}")
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    with open(args.file, "rb") as handle:
        image = handle.read()
    if len(image) != p.FLASH_SIZE:
        print(f"Hata: yedek dosyası {p.FLASH_SIZE} bayt olmalı.", file=sys.stderr)
        return 2
    if not args.yes:
        print("Bu işlem fare belleğinin farklı olan bölümlerini yedekteki değerlerle değiştirir.")
        print("Devam etmek için --yes ekleyin.")
        return 2
    device = GhostPro.open()
    try:
        result = device.restore_flash(image, progress=_progress)
    finally:
        device.close()
    print(f"Geri yükleme tamamlandı: {result.written} parça yazıldı.")
    if result.failed_addresses:
        addresses = ", ".join(str(address) for address in result.failed_addresses)
        print(f"Yazılamayan adresler: {addresses}", file=sys.stderr)
        return 1
    return 0


def cmd_gui(_args: argparse.Namespace) -> int:
    from .gui import main as gui_main

    return gui_main()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ghostpro", description="Pusat Ghost Pro pil ve RGB kontrolü")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("devices", help="bulunan cihazları listele").set_defaults(func=cmd_devices)

    battery = sub.add_parser("battery", help="pil durumunu göster")
    battery.add_argument("--watch", type=float, metavar="SANIYE", help="belirtilen aralıkla sürekli göster")
    battery.set_defaults(func=cmd_battery)

    sub.add_parser("status", help="tüm ayarları göster").set_defaults(func=cmd_status)

    rgb = sub.add_parser("rgb", help="ana RGB ışığını ayarla (argümansız: mevcut durumu göster)")
    rgb.add_argument("--mode", choices=sorted(LED_MODE_BY_NAME))
    rgb.add_argument("--color", metavar="#RRGGBB")
    rgb.add_argument("--brightness", type=int, choices=range(0, p.LED_LEVEL_MAX + 1), metavar="0-9")
    rgb.add_argument("--speed", type=int, choices=range(0, p.LED_LEVEL_MAX + 1), metavar="0-9")
    rgb.set_defaults(func=cmd_rgb)

    dpi_light = sub.add_parser("dpi-light", help="DPI göstergesinin efektini ayarla")
    dpi_light.add_argument("--effect", choices=sorted(DPI_EFFECT_BY_NAME))
    dpi_light.add_argument("--brightness", type=int, choices=range(1, 11), metavar="1-10")
    dpi_light.add_argument("--speed", type=int, choices=range(1, 6), metavar="1-5")
    dpi_light.set_defaults(func=cmd_dpi_light)

    dpi_color = sub.add_parser("dpi-color", help="bir DPI kademesinin rengini ayarla")
    dpi_color.add_argument("--stage", type=int, required=True, choices=range(1, p.DPI_STAGE_COUNT + 1), metavar="1-8")
    dpi_color.add_argument("--color", required=True, metavar="#RRGGBB")
    dpi_color.set_defaults(func=cmd_dpi_color)

    idle = sub.add_parser("idle-off", help="hareketsizlikte LED'lerin kapanma süresini ayarla")
    idle.add_argument("--seconds", type=int, required=True, help="en yakın seçenek kullanılır (10 sn - 40 dk)")
    idle.set_defaults(func=cmd_idle_off)

    move = sub.add_parser("move-off", help="hareket edince LED'leri kapat")
    move.add_argument("state", choices=("on", "off"))
    move.set_defaults(func=cmd_move_off)

    backup = sub.add_parser("backup", help="tüm flash belleğini dosyaya yedekle")
    backup.add_argument("file", nargs="?", help="çıktı dosyası (varsayılan: ~/.local/share/ghostpro/backups)")
    backup.set_defaults(func=cmd_backup)

    restore = sub.add_parser("restore", help="yedekten geri yükle (dikkatli kullanın)")
    restore.add_argument("file")
    restore.add_argument("--yes", action="store_true", help="onay: farklı bölümleri yedekteki değerlerle yazar")
    restore.set_defaults(func=cmd_restore)

    sub.add_parser("gui", help="grafik arayüzü başlat").set_defaults(func=cmd_gui)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "func", None) is None:
        parser.print_help()
        return 0
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130
    except GhostProError as exc:
        print(f"Hata: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"Hata: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
