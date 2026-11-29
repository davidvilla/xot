#!/usr/bin/env python3
"""xot: tray icon to capture a screen region (X11, GNOME/Cinnamon).

Click the tray icon, drag to select a region, adjust it with the mouse
(move it or drag its handles) and press ENTER. The capture is saved as PNG
in the pictures directory and copied to the clipboard. ESC cancels.

Running `xot.py` again while it is running triggers a new capture, so it
can be bound to a keyboard shortcut.
"""

import configparser
import os
import sys
from datetime import datetime
from pathlib import Path

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk  # noqa: E402

APP_ID = "org.xot.Xot"
APP_NAME = "xot"
HERE = Path(__file__).resolve().parent
ICON_FILE = HERE / "data" / "xot.svg"
CONFIG_FILE = Path(GLib.get_user_config_dir()) / "xot" / "config.ini"

HANDLE = 8          # handle half-size, in logical pixels
MIN_SIZE = 2        # minimum selection side to allow a capture


# ---------------------------------------------------------------- config

def load_config():
    pictures = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES)
    cfg = configparser.ConfigParser(interpolation=None)
    cfg["xot"] = {
        "save_dir": pictures or str(Path.home() / "Pictures"),
        "filename": "captura-%Y-%m-%d-%H%M%S.png",
        "notify": "yes",
        "delay_ms": "250",
    }
    if CONFIG_FILE.exists():
        cfg.read(CONFIG_FILE)
    else:
        CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(CONFIG_TEMPLATE)
    return cfg["xot"]


CONFIG_TEMPLATE = """\
# Configuración de xot. Descomenta y cambia lo que necesites.
[xot]
# Directorio de las capturas (por defecto, el directorio XDG de imágenes)
# save_dir = ~/Imágenes/Capturas

# Nombre del fichero, en formato strftime
# filename = captura-%Y-%m-%d-%H%M%S.png

# Mostrar una notificación tras cada captura (yes/no)
# notify = yes

# Espera (ms) antes de congelar la pantalla, para que se cierre el menú
# delay_ms = 250
"""


# ---------------------------------------------------------------- geometry

class Rect:
    def __init__(self, x=0, y=0, w=0, h=0):
        self.x, self.y, self.w, self.h = x, y, w, h

    @classmethod
    def from_points(cls, x0, y0, x1, y1):
        return cls(min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0))

    def contains(self, px, py):
        return self.x <= px <= self.x + self.w and self.y <= py <= self.y + self.h

    def edges(self):
        return self.x, self.y, self.x + self.w, self.y + self.h

    def clamp(self, maxw, maxh):
        self.w = min(self.w, maxw)
        self.h = min(self.h, maxh)
        self.x = max(0, min(self.x, maxw - self.w))
        self.y = max(0, min(self.y, maxh - self.h))

    def copy(self):
        return Rect(self.x, self.y, self.w, self.h)

    @property
    def empty(self):
        return self.w < MIN_SIZE or self.h < MIN_SIZE


# handle name -> (which horizontal edge, which vertical edge, cursor)
HANDLES = {
    "nw": ("l", "t", "nw-resize"),
    "n":  (None, "t", "n-resize"),
    "ne": ("r", "t", "ne-resize"),
    "e":  ("r", None, "e-resize"),
    "se": ("r", "b", "se-resize"),
    "s":  (None, "b", "s-resize"),
    "sw": ("l", "b", "sw-resize"),
    "w":  ("l", None, "w-resize"),
}


def handle_positions(r):
    x0, y0, x1, y1 = r.edges()
    xm, ym = (x0 + x1) / 2, (y0 + y1) / 2
    return {
        "nw": (x0, y0), "n": (xm, y0), "ne": (x1, y0), "e": (x1, ym),
        "se": (x1, y1), "s": (xm, y1), "sw": (x0, y1), "w": (x0, ym),
    }


# ---------------------------------------------------------------- overlay

def make_cursor(name):
    display = Gdk.Display.get_default()
    try:
        return Gdk.Cursor.new_from_name(display, name)
    except TypeError:          # name not provided by the cursor theme
        return Gdk.Cursor.new_for_display(display, Gdk.CursorType.CROSSHAIR)


class SelectionOverlay(Gtk.Window):
    """Full-screen window showing a frozen screenshot with a selection."""

    def __init__(self, shot, scale, on_done):
        super().__init__(type=Gtk.WindowType.POPUP)
        self.shot = shot            # GdkPixbuf of the whole screen
        self.scale = scale          # device pixels per logical pixel
        self.on_done = on_done      # callback(pixbuf or None)
        self.sel = None             # Rect in logical coords
        self.mode = None            # "new", "move", or a handle name
        self.press = (0, 0)
        self.orig = None
        self.seat = None
        self.grab_tries = 0

        screen = Gdk.Screen.get_default()
        root = screen.get_root_window()
        self.W, self.H = root.get_width(), root.get_height()
        self.move(0, 0)
        self.set_size_request(self.W, self.H)
        self.set_app_paintable(True)

        self.area = Gtk.DrawingArea()
        self.area.set_can_focus(True)
        self.area.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.KEY_PRESS_MASK
        )
        self.area.connect("draw", self.on_draw)
        self.area.connect("button-press-event", self.on_press)
        self.area.connect("button-release-event", self.on_release)
        self.area.connect("motion-notify-event", self.on_motion)
        self.connect("key-press-event", self.on_key)
        self.connect("map-event", self.on_map)
        self.add(self.area)

        names = {name: cur for name, (_, _, cur) in HANDLES.items()}
        names.update(move="move", new="crosshair")
        self.cursors = {name: make_cursor(cur) for name, cur in names.items()}

    # -- grab ----------------------------------------------------------

    def on_map(self, *_):
        GLib.idle_add(self.grab)

    def grab(self):
        gdkwin = self.get_window()
        gdkwin.set_cursor(self.cursors["new"])
        self.seat = Gdk.Display.get_default().get_default_seat()
        status = self.seat.grab(
            gdkwin, Gdk.SeatCapabilities.ALL, True,
            self.cursors["new"], None, None, None)
        if status != Gdk.GrabStatus.SUCCESS and self.grab_tries < 20:
            self.grab_tries += 1
            GLib.timeout_add(50, self.grab)
            return False
        self.area.grab_focus()
        return False

    def finish(self, pixbuf):
        if self.seat:
            self.seat.ungrab()
        self.destroy()
        self.on_done(pixbuf)

    # -- drawing -------------------------------------------------------

    def on_draw(self, _widget, cr):
        cr.save()
        cr.scale(1 / self.scale, 1 / self.scale)
        Gdk.cairo_set_source_pixbuf(cr, self.shot, 0, 0)
        cr.paint()
        cr.restore()

        # dim everything outside the selection
        cr.set_source_rgba(0, 0, 0, 0.45)
        cr.rectangle(0, 0, self.W, self.H)
        if self.sel:
            cr.rectangle(self.sel.x, self.sel.y, self.sel.w, self.sel.h)
        cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)   # selection is a hole
        cr.fill()

        if not self.sel:
            self.draw_hint(cr, "Arrastra para seleccionar · ESC cancela",
                           self.W / 2, self.H / 2, center=True)
            return

        s = self.sel
        cr.set_line_width(1)
        cr.set_source_rgb(0.21, 0.52, 0.89)
        cr.rectangle(s.x + 0.5, s.y + 0.5, s.w - 1, s.h - 1)
        cr.stroke()

        for hx, hy in handle_positions(s).values():
            cr.rectangle(hx - HANDLE / 2, hy - HANDLE / 2, HANDLE, HANDLE)
            cr.set_source_rgb(1, 1, 1)
            cr.fill_preserve()
            cr.set_source_rgb(0.21, 0.52, 0.89)
            cr.stroke()

        pw, ph = round(s.w * self.scale), round(s.h * self.scale)
        label = f"{pw} × {ph}   ENTER captura · ESC cancela"
        ty = s.y - 10 if s.y > 30 else s.y + s.h + 22
        if ty > self.H - 5:
            ty = s.y + 22
        self.draw_hint(cr, label, s.x, ty)

    def draw_hint(self, cr, text, x, y, center=False):
        cr.select_font_face("Sans", 0, 1)
        cr.set_font_size(13)
        ext = cr.text_extents(text)
        if center:
            x -= ext.width / 2
        x = max(4, min(x, self.W - ext.width - 12))
        cr.set_source_rgba(0, 0, 0, 0.75)
        cr.rectangle(x - 6, y - ext.height - 6, ext.width + 12, ext.height + 12)
        cr.fill()
        cr.set_source_rgb(1, 1, 1)
        cr.move_to(x, y)
        cr.show_text(text)

    # -- mouse ---------------------------------------------------------

    def hit(self, x, y):
        if not self.sel:
            return "new"
        for name, (hx, hy) in handle_positions(self.sel).items():
            if abs(x - hx) <= HANDLE and abs(y - hy) <= HANDLE:
                return name
        if self.sel.contains(x, y):
            return "move"
        return "new"

    def on_press(self, _w, ev):
        if ev.button == 3:
            self.finish(None)
            return True
        if ev.button != 1:
            return False
        if ev.type == Gdk.EventType._2BUTTON_PRESS and self.sel \
                and self.sel.contains(ev.x, ev.y):
            self.capture()
            return True
        self.mode = self.hit(ev.x, ev.y)
        self.press = (ev.x, ev.y)
        self.orig = self.sel.copy() if self.sel else None
        if self.mode == "new":
            self.sel = Rect(ev.x, ev.y, 0, 0)
        return True

    def on_motion(self, _w, ev):
        x = max(0, min(ev.x, self.W))
        y = max(0, min(ev.y, self.H))
        if self.mode is None:
            self.get_window().set_cursor(self.cursors[self.hit(x, y)])
            return True

        dx, dy = x - self.press[0], y - self.press[1]
        if self.mode == "new":
            self.sel = Rect.from_points(self.press[0], self.press[1], x, y)
        elif self.mode == "move":
            self.sel = Rect(self.orig.x + dx, self.orig.y + dy,
                            self.orig.w, self.orig.h)
            self.sel.clamp(self.W, self.H)
        else:
            hedge, vedge, _ = HANDLES[self.mode]
            x0, y0, x1, y1 = self.orig.edges()
            if hedge == "l":
                x0 += dx
            elif hedge == "r":
                x1 += dx
            if vedge == "t":
                y0 += dy
            elif vedge == "b":
                y1 += dy
            self.sel = Rect.from_points(x0, y0, x1, y1)
        self.area.queue_draw()
        return True

    def on_release(self, _w, ev):
        if ev.button == 1:
            self.mode = None
            if self.sel and self.sel.empty:
                self.sel = None
            self.area.queue_draw()
        return True

    # -- keyboard ------------------------------------------------------

    def on_key(self, _w, ev):
        key = ev.keyval
        if key == Gdk.KEY_Escape:
            self.finish(None)
        elif key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self.capture()
        elif self.sel and key in (Gdk.KEY_Left, Gdk.KEY_Right,
                                  Gdk.KEY_Up, Gdk.KEY_Down):
            step = 10 if ev.state & Gdk.ModifierType.CONTROL_MASK else 1
            dx = {Gdk.KEY_Left: -step, Gdk.KEY_Right: step}.get(key, 0)
            dy = {Gdk.KEY_Up: -step, Gdk.KEY_Down: step}.get(key, 0)
            if ev.state & Gdk.ModifierType.SHIFT_MASK:   # resize
                self.sel.w = max(MIN_SIZE, self.sel.w + dx)
                self.sel.h = max(MIN_SIZE, self.sel.h + dy)
            else:                                        # move
                self.sel.x += dx
                self.sel.y += dy
            self.sel.clamp(self.W, self.H)
            self.area.queue_draw()
        return True

    def capture(self):
        if not self.sel or self.sel.empty:
            return
        s = self.sel
        px = max(0, round(s.x * self.scale))
        py = max(0, round(s.y * self.scale))
        pw = min(round(s.w * self.scale), self.shot.get_width() - px)
        ph = min(round(s.h * self.scale), self.shot.get_height() - py)
        crop = self.shot.new_subpixbuf(px, py, pw, ph).copy()
        self.finish(crop)


# ---------------------------------------------------------------- tray

class Tray:
    """Tray icon: XApp.StatusIcon (Cinnamon), AppIndicator (GNOME) or
    Gtk.StatusIcon as a last resort."""

    def __init__(self, on_capture, menu):
        self.on_capture = on_capture
        self.menu = menu
        self.impl = None
        for setup in (self._xapp, self._appindicator, self._gtk):
            try:
                if setup():
                    return
            except (ValueError, ImportError, AttributeError):
                continue
        print("xot: no hay área de notificaciones disponible", file=sys.stderr)

    def _xapp(self):
        gi.require_version("XApp", "1.0")
        from gi.repository import XApp
        desktop = os.environ.get("XDG_CURRENT_DESKTOP", "")
        if "Cinnamon" not in desktop and "X-Cinnamon" not in desktop \
                and not XApp.StatusIcon.any_monitors():
            return False
        icon = XApp.StatusIcon()
        icon.set_name(APP_NAME)
        icon.set_icon_name(str(ICON_FILE))
        icon.set_tooltip_text("xot: capturar región")
        icon.set_secondary_menu(self.menu)
        icon.connect("activate", lambda *a: self.on_capture())
        icon.set_visible(True)
        self.impl = icon
        return True

    def _appindicator(self):
        try:
            gi.require_version("AyatanaAppIndicator3", "0.1")
            from gi.repository import AyatanaAppIndicator3 as AI
        except ValueError:
            gi.require_version("AppIndicator3", "0.1")
            from gi.repository import AppIndicator3 as AI
        ind = AI.Indicator.new(APP_NAME, "xot",
                               AI.IndicatorCategory.APPLICATION_STATUS)
        ind.set_icon_theme_path(str(ICON_FILE.parent))
        ind.set_icon_full("xot", "xot")
        ind.set_title("xot")
        ind.set_status(AI.IndicatorStatus.ACTIVE)
        # AppIndicator always opens the menu on left click; middle click
        # captures directly.
        ind.set_menu(self.menu)
        ind.set_secondary_activate_target(self.menu.get_children()[0])
        self.impl = ind
        return True

    def _gtk(self):
        icon = Gtk.StatusIcon.new_from_file(str(ICON_FILE))
        icon.set_tooltip_text("xot: capturar región")
        icon.connect("activate", lambda *a: self.on_capture())
        icon.connect("popup-menu", lambda i, b, t: self.menu.popup(
            None, None, Gtk.StatusIcon.position_menu, i, b, t))
        self.impl = icon
        return True


# ---------------------------------------------------------------- app

class XotApp(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID,
                         flags=Gio.ApplicationFlags.FLAGS_NONE)
        self.tray = None
        self.overlay = None
        self.cfg = None
        self.notify = None

    def do_startup(self):
        Gtk.Application.do_startup(self)
        self.cfg = load_config()
        if self.cfg.getboolean("notify", True):
            try:
                gi.require_version("Notify", "0.7")
                from gi.repository import Notify
                Notify.init(APP_NAME)
                self.notify = Notify
            except (ValueError, ImportError):
                pass
        self.tray = Tray(self.start_capture, self.build_menu())
        self.hold()

    def do_activate(self):
        # first activation just shows the tray icon; later ones (running
        # the program again) start a capture
        if getattr(self, "_activated", False):
            self.start_capture()
        self._activated = True

    def build_menu(self):
        menu = Gtk.Menu()
        for label, cb in (
            ("Capturar región", lambda *_: self.start_capture()),
            ("Abrir carpeta de capturas", lambda *_: self.open_dir()),
            (None, None),
            ("Salir", lambda *_: self.quit()),
        ):
            item = Gtk.SeparatorMenuItem() if label is None \
                else Gtk.MenuItem(label=label)
            if cb:
                item.connect("activate", cb)
            menu.append(item)
        menu.show_all()
        return menu

    def save_dir(self):
        d = Path(os.path.expanduser(os.path.expandvars(self.cfg["save_dir"])))
        d.mkdir(parents=True, exist_ok=True)
        return d

    def open_dir(self):
        Gio.AppInfo.launch_default_for_uri(self.save_dir().as_uri(), None)

    def start_capture(self):
        if self.overlay:
            return
        if os.environ.get("XDG_SESSION_TYPE") == "wayland":
            self.message("xot solo funciona en sesiones X11")
            return
        # give the tray menu time to disappear before grabbing the screen
        self.overlay = True
        GLib.timeout_add(self.cfg.getint("delay_ms", 250), self.grab_screen)

    def grab_screen(self):
        root = Gdk.get_default_root_window()
        w, h = root.get_width(), root.get_height()
        shot = Gdk.pixbuf_get_from_window(root, 0, 0, w, h)
        if shot is None:
            self.overlay = None
            self.message("No se pudo capturar la pantalla")
            return False
        scale = shot.get_width() / w
        self.overlay = SelectionOverlay(shot, scale, self.capture_done)
        self.overlay.show_all()
        return False

    def capture_done(self, pixbuf):
        self.overlay = None
        if pixbuf is None:
            return
        name = datetime.now().strftime(self.cfg["filename"])
        path = self.save_dir() / name
        try:
            pixbuf.savev(str(path), "png", [], [])
        except GLib.Error as e:
            self.message(f"Error al guardar: {e.message}")
            return
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        clipboard.set_image(pixbuf)
        clipboard.store()
        self.message("Captura guardada y copiada al portapapeles",
                     str(path), str(path))

    def message(self, summary, body="", icon=None):
        print(f"xot: {summary} {body}".strip())
        if self.notify:
            n = self.notify.Notification.new(summary, body,
                                              icon or str(ICON_FILE))
            try:
                n.show()
            except GLib.Error:
                pass


def main():
    app = XotApp()
    return app.run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
