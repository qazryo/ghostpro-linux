"""GTK 3 arayüzü ve sistem tepsisi simgesi (AyatanaAppIndicator).

GTK widget'ları yalnızca ana iş parçacığında okunup yazılır; cihaz işlemleri
arka plan iş parçacığında yapılır ve sonuçlar GLib.idle_add ile ana iş parçacığına döner.
"""

from __future__ import annotations

import threading
from typing import Callable, Dict, List, Optional

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

try:
    gi.require_version("AyatanaAppIndicator3", "0.1")
    from gi.repository import AyatanaAppIndicator3 as AppIndicator  # noqa: E402
except (ImportError, ValueError):
    AppIndicator = None

from . import protocol as p  # noqa: E402
from .backup import ensure_daily_backup  # noqa: E402
from .device import DeviceState, GhostPro  # noqa: E402
from .errors import DeviceDisconnectedError  # noqa: E402

REFRESH_SECONDS = 60
APP_TITLE = "Pusat Ghost Pro"
ICON = "input-mouse"


def _rgb_of(button: Gtk.ColorButton) -> p.Rgb:
    rgba = button.get_rgba()
    return (round(rgba.red * 255), round(rgba.green * 255), round(rgba.blue * 255))


def _set_rgb(button: Gtk.ColorButton, rgb: p.Rgb) -> None:
    button.set_rgba(Gdk.RGBA(rgb[0] / 255, rgb[1] / 255, rgb[2] / 255, 1.0))


def _level_scale(low: int, high: int) -> Gtk.Scale:
    scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, low, high, 1)
    scale.set_digits(0)
    scale.set_value_pos(Gtk.PositionType.RIGHT)
    scale.set_hexpand(True)
    return scale


def _frame(title: str, child: Gtk.Widget) -> Gtk.Frame:
    frame = Gtk.Frame(label=title)
    child.set_border_width(10)
    frame.add(child)
    return frame


def _battery_icon(battery: p.Battery) -> str:
    if battery.percent >= 80:
        base = "battery-full"
    elif battery.percent >= 40:
        base = "battery-good"
    elif battery.percent >= 15:
        base = "battery-low"
    else:
        base = "battery-caution"
    return base + ("-charging" if battery.charging else "")


class GhostApp:
    def __init__(self) -> None:
        self._device: Optional[GhostPro] = None
        self._device_lock = threading.Lock()
        self._timers: Dict[str, int] = {}
        self._backup_checked = False
        self.window = MainWindow(self)
        self.tray: Optional[Tray] = Tray(self) if AppIndicator is not None else None
        GLib.timeout_add_seconds(REFRESH_SECONDS, self._on_timer)

    def start(self) -> None:
        self.show_window()
        self.refresh()

    def show_window(self) -> None:
        self.window.show_all()
        self.window.present()

    def quit(self) -> None:
        with self._device_lock:
            if self._device is not None:
                self._device.close()
                self._device = None
        Gtk.main_quit()

    def _run(self, task: Callable[[], object], on_done: Callable[[object], bool]) -> None:
        def worker() -> None:
            try:
                result = task()
            except Exception as exc:  # hata arayüzde gösterilir
                GLib.idle_add(self._on_error, exc)
                return
            GLib.idle_add(on_done, result)

        threading.Thread(target=worker, daemon=True).start()

    def _with_device(self, action: Callable[[GhostPro], object]) -> object:
        with self._device_lock:
            if self._device is None:
                self._device = GhostPro.open()
            try:
                return action(self._device)
            except DeviceDisconnectedError:
                self._device.close()
                self._device = None
                raise

    def _on_error(self, exc: Exception) -> bool:
        message = str(exc) or exc.__class__.__name__
        self.window.set_status(message, error=True)
        if self.tray is not None:
            self.tray.set_offline()
        return False

    def _on_timer(self) -> bool:
        self.refresh_battery()
        return True

    def refresh(self) -> None:
        self.window.set_status("Okunuyor…")
        self._run(lambda: self._with_device(lambda d: d.read_state()), self._on_state)

    def _on_state(self, state: object) -> bool:
        assert isinstance(state, DeviceState)
        self.window.show_state(state)
        if self.tray is not None:
            self.tray.update(state.battery)
        self.window.set_status("Güncel")
        if not self._backup_checked:
            self._backup_checked = True
            self._run(lambda: self._with_device(ensure_daily_backup), self._on_backup)
        return False

    def _on_backup(self, path: object) -> bool:
        if path is not None:
            self.window.set_status(f"Flash yedeği alındı: {path.name}")  # type: ignore[attr-defined]
        return False

    def refresh_battery(self) -> None:
        self._run(lambda: self._with_device(lambda d: d.battery()), self._on_battery)

    def _on_battery(self, battery: object) -> bool:
        assert isinstance(battery, p.Battery)
        self.window.show_battery(battery)
        if self.tray is not None:
            self.tray.update(battery)
        return False

    def write(self, description: str, action: Callable[[GhostPro], object]) -> None:
        self.window.set_status(f"{description} yazılıyor…")

        def action_with_backup(device: GhostPro) -> object:
            ensure_daily_backup(device)
            return action(device)

        self._run(lambda: self._with_device(action_with_backup),
                  lambda _result: self._on_written(description))

    def _on_written(self, description: str) -> bool:
        self.window.set_status(f"{description} kaydedildi")
        return False

    def debounce(self, key: str, delay_ms: int, callback: Callable[[], None]) -> None:
        previous = self._timers.pop(key, None)
        if previous is not None:
            GLib.source_remove(previous)

        def fire() -> bool:
            self._timers.pop(key, None)
            callback()
            return False

        self._timers[key] = GLib.timeout_add(delay_ms, fire)


class MainWindow(Gtk.Window):
    def __init__(self, app: GhostApp) -> None:
        super().__init__(title=APP_TITLE)
        self.app = app
        self._updating = False
        self._stage_labels: List[Gtk.Label] = []
        self._stage_buttons: List[Gtk.ColorButton] = []
        self.set_default_size(520, 720)
        self.set_icon_name(ICON)

        header = Gtk.HeaderBar()
        header.set_show_close_button(True)
        header.set_title(APP_TITLE)
        header.set_subtitle("Pil ve RGB")
        refresh = Gtk.Button.new_from_icon_name("view-refresh-symbolic", Gtk.IconSize.BUTTON)
        refresh.set_tooltip_text("Yenile")
        refresh.connect("clicked", lambda _button: app.refresh())
        header.pack_end(refresh)
        self.set_titlebar(header)
        self.connect("delete-event", self._on_delete)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.set_border_width(12)
        content.pack_start(self._battery_frame(), False, False, 0)
        content.pack_start(self._led_frame(), False, False, 0)
        content.pack_start(self._dpi_frame(), False, False, 0)
        content.pack_start(self._stage_frame(), False, False, 0)
        content.pack_start(self._misc_frame(), False, False, 0)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.add(content)

        self._status = Gtk.Label(xalign=0)
        self._status.set_line_wrap(True)
        self._status.set_margin_start(12)
        self._status.set_margin_bottom(8)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        root.pack_start(scroller, True, True, 0)
        root.pack_end(self._status, False, False, 0)
        self.add(root)

    def _battery_frame(self) -> Gtk.Frame:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._percent = Gtk.Label(xalign=0)
        self._level = Gtk.LevelBar()
        self._level.set_min_value(0)
        self._level.set_max_value(100)
        self._charging = Gtk.Label(xalign=0)
        self._voltage = Gtk.Label(xalign=0)
        self._firmware = Gtk.Label(xalign=0)
        for widget in (self._percent, self._level, self._charging, self._voltage, self._firmware):
            box.pack_start(widget, False, False, 0)
        return _frame("Pil", box)

    def _led_frame(self) -> Gtk.Frame:
        grid = Gtk.Grid(column_spacing=12, row_spacing=8)
        self._led_mode = Gtk.ComboBoxText()
        for value, name in p.LED_MODES.items():
            self._led_mode.append(str(value), name)
        self._led_color = Gtk.ColorButton()
        self._led_color.set_use_alpha(False)
        self._led_color.set_hexpand(True)
        self._led_brightness = _level_scale(0, p.LED_LEVEL_MAX)
        self._led_speed = _level_scale(0, p.LED_LEVEL_MAX)
        self._led_mode.set_hexpand(True)
        rows = (("Mod", self._led_mode), ("Renk", self._led_color),
                ("Parlaklık", self._led_brightness), ("Hız", self._led_speed))
        for row, (text, widget) in enumerate(rows):
            grid.attach(Gtk.Label(label=text, xalign=0), 0, row, 1, 1)
            grid.attach(widget, 1, row, 1, 1)
        self._led_mode.connect("changed", self._on_led_mode)
        self._led_color.connect("color-set", self._on_led_color)
        self._led_brightness.connect("value-changed", self._on_led_slider)
        self._led_speed.connect("value-changed", self._on_led_slider)
        return _frame("RGB ışık (şerit / logo)", grid)

    def _dpi_frame(self) -> Gtk.Frame:
        grid = Gtk.Grid(column_spacing=12, row_spacing=8)
        self._dpi_effect = Gtk.ComboBoxText()
        for value, name in p.DPI_EFFECTS.items():
            self._dpi_effect.append(str(value), name)
        self._dpi_effect.set_hexpand(True)
        self._dpi_brightness = _level_scale(1, 10)
        self._dpi_speed = _level_scale(1, 5)
        rows = (("Efekt", self._dpi_effect), ("Parlaklık", self._dpi_brightness), ("Hız", self._dpi_speed))
        for row, (text, widget) in enumerate(rows):
            grid.attach(Gtk.Label(label=text, xalign=0), 0, row, 1, 1)
            grid.attach(widget, 1, row, 1, 1)
        self._dpi_effect.connect("changed", self._on_dpi_effect)
        self._dpi_brightness.connect("value-changed", self._on_dpi_slider)
        self._dpi_speed.connect("value-changed", self._on_dpi_slider)
        return _frame("DPI göstergesi", grid)

    def _stage_frame(self) -> Gtk.Frame:
        grid = Gtk.Grid(column_spacing=12, row_spacing=6)
        for index in range(1, p.DPI_STAGE_COUNT + 1):
            label = Gtk.Label(label=f"Kademe {index}", xalign=0)
            button = Gtk.ColorButton()
            button.set_use_alpha(False)
            button.set_hexpand(True)
            button.connect("color-set", self._make_stage_handler(index))
            grid.attach(label, 0, index - 1, 1, 1)
            grid.attach(button, 1, index - 1, 1, 1)
            self._stage_labels.append(label)
            self._stage_buttons.append(button)
        return _frame("DPI kademe renkleri", grid)

    def _misc_frame(self) -> Gtk.Frame:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._move_off = Gtk.CheckButton.new_with_label("Hareket edince LED'leri kapat")
        self._move_off.connect("toggled", self._on_move_off)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        row.pack_start(Gtk.Label(label="Hareketsizlikte LED kapanma süresi", xalign=0), False, False, 0)
        self._idle = Gtk.ComboBoxText()
        for units, text in p.LED_OFF_OPTIONS:
            self._idle.append(str(units), text)
        self._idle.connect("changed", self._on_idle)
        row.pack_start(self._idle, True, True, 0)
        box.pack_start(self._move_off, False, False, 0)
        box.pack_start(row, False, False, 0)
        return _frame("Genel", box)

    def _make_stage_handler(self, index: int) -> Callable[[Gtk.ColorButton], None]:
        def handler(button: Gtk.ColorButton) -> None:
            if self._updating:
                return
            rgb = _rgb_of(button)
            self.app.write(f"Kademe {index} rengi", lambda d: d.set_dpi_color(index, rgb))

        return handler

    def _on_led_mode(self, _combo: Gtk.ComboBoxText) -> None:
        if not self._updating:
            self._update_led_sensitivity()
            self._send_led()

    def _on_led_color(self, _button: Gtk.ColorButton) -> None:
        if not self._updating:
            self._send_led()

    def _on_led_slider(self, _scale: Gtk.Scale) -> None:
        if not self._updating:
            self.app.debounce("led", 400, self._send_led)

    def _send_led(self) -> None:
        mode = int(self._led_mode.get_active_id() or 0)
        led = p.LedBar(
            mode=mode,
            color=_rgb_of(self._led_color),
            speed=int(round(self._led_speed.get_value())),
            brightness=int(round(self._led_brightness.get_value())),
            enabled=mode != 0,
        )
        self.app.write("RGB ışık", lambda d: d.set_led_bar(led))

    def _on_dpi_effect(self, _combo: Gtk.ComboBoxText) -> None:
        if not self._updating:
            self._update_dpi_sensitivity()
            self._send_dpi()

    def _on_dpi_slider(self, _scale: Gtk.Scale) -> None:
        if not self._updating:
            self.app.debounce("dpi", 400, self._send_dpi)

    def _send_dpi(self) -> None:
        led = p.DpiLed(
            effect=int(self._dpi_effect.get_active_id() or 0),
            brightness=int(round(self._dpi_brightness.get_value())),
            speed=int(round(self._dpi_speed.get_value())),
        )
        self.app.write("DPI göstergesi", lambda d: d.set_dpi_led(led))

    def _on_move_off(self, button: Gtk.CheckButton) -> None:
        if self._updating:
            return
        enabled = button.get_active()
        self.app.write("Hareket LED ayarı", lambda d: d.set_move_off_led(enabled))

    def _on_idle(self, combo: Gtk.ComboBoxText) -> None:
        if self._updating or combo.get_active_id() is None:
            return
        units = int(combo.get_active_id())
        self.app.write("LED kapanma süresi", lambda d: d.set_led_off_units(units))

    def _update_led_sensitivity(self) -> None:
        mode = int(self._led_mode.get_active_id() or 0)
        controls = p.LED_MODE_CONTROLS.get(mode, frozenset())
        self._led_color.set_sensitive("color" in controls)
        self._led_brightness.set_sensitive("brightness" in controls)
        self._led_speed.set_sensitive("speed" in controls)

    def _update_dpi_sensitivity(self) -> None:
        effect = int(self._dpi_effect.get_active_id() or 0)
        controls = p.DPI_EFFECT_CONTROLS.get(effect, frozenset())
        self._dpi_brightness.set_sensitive("brightness" in controls)
        self._dpi_speed.set_sensitive("speed" in controls)

    def show_battery(self, battery: p.Battery) -> None:
        self._percent.set_markup(f"<span size='xx-large' weight='bold'>%{battery.percent}</span>")
        self._level.set_value(battery.percent)
        self._charging.set_text("Şarj oluyor" if battery.charging else "Pilde")
        self._voltage.set_text(f"Gerilim: {battery.millivolts / 1000:.3f} V")

    def show_state(self, state: DeviceState) -> None:
        self._updating = True
        try:
            self.show_battery(state.battery)
            self._firmware.set_text(f"Fare yazılımı: {state.firmware or 'bilinmiyor'}")
            led = state.led_bar or p.LedBar()
            self._led_mode.set_active_id(str(led.mode if led.enabled else 0))
            _set_rgb(self._led_color, led.color)
            self._led_speed.set_value(led.speed)
            self._led_brightness.set_value(led.brightness)
            dpi = state.dpi_led or p.DpiLed()
            self._dpi_effect.set_active_id(str(dpi.effect))
            self._dpi_brightness.set_value(dpi.brightness)
            self._dpi_speed.set_value(dpi.speed)
            for stage in state.stages:
                row = stage.index - 1
                text = f"Kademe {stage.index}"
                if stage.dpi is not None:
                    text += f" · {stage.dpi} DPI"
                self._stage_labels[row].set_text(text)
                if stage.color is not None:
                    _set_rgb(self._stage_buttons[row], stage.color)
                self._stage_buttons[row].set_sensitive(stage.index <= state.enabled_stages)
            self._move_off.set_active(bool(state.move_off_led))
            if state.led_off_units is not None:
                self._idle.set_active_id(str(state.led_off_units))
        finally:
            self._updating = False
        self._update_led_sensitivity()
        self._update_dpi_sensitivity()

    def set_status(self, text: str, error: bool = False) -> None:
        escaped = GLib.markup_escape_text(text)
        if error:
            self._status.set_markup(f"<span foreground='#e01b24'>{escaped}</span>")
        else:
            self._status.set_markup(escaped)

    def _on_delete(self, _window: Gtk.Window, _event: object) -> bool:
        if self.app.tray is not None:
            self.hide()
            return True
        self.app.quit()
        return False


class Tray:
    def __init__(self, app: GhostApp) -> None:
        self._indicator = AppIndicator.Indicator.new(
            "ghostpro-linux", ICON, AppIndicator.IndicatorCategory.HARDWARE
        )
        self._indicator.set_status(AppIndicator.IndicatorStatus.ACTIVE)
        menu = Gtk.Menu()
        self._info = Gtk.MenuItem.new_with_label("Pusat Ghost Pro: bağlanıyor…")
        self._info.set_sensitive(False)
        menu.append(self._info)
        menu.append(Gtk.SeparatorMenuItem())
        for text, callback in (
            ("Pencereyi aç", lambda _item: app.show_window()),
            ("Yenile", lambda _item: app.refresh()),
            ("Çıkış", lambda _item: app.quit()),
        ):
            item = Gtk.MenuItem.new_with_label(text)
            item.connect("activate", callback)
            menu.append(item)
        menu.show_all()
        self._indicator.set_menu(menu)

    def update(self, battery: p.Battery) -> None:
        state = "şarj oluyor" if battery.charging else "pilde"
        self._indicator.set_icon_full(_battery_icon(battery), f"%{battery.percent} {state}")
        self._indicator.set_label(f"%{battery.percent}", "%100")
        self._info.set_label(f"Pil: %{battery.percent} ({state})")

    def set_offline(self) -> None:
        self._indicator.set_icon_full(ICON, "Bağlı değil")
        self._indicator.set_label("", "")
        self._info.set_label("Bağlı değil")


def main() -> int:
    app = GhostApp()
    app.start()
    Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
