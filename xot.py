#!/usr/bin/env python3
"""xot: tray icon to capture a screen region (GNOME/Cinnamon, X11/Wayland).

Click the tray icon and choose "Capturar región" (or middle-click it), drag
to select a region, adjust it with the mouse (move it or drag its handles)
and press ENTER. The capture is saved as PNG in the pictures directory and
copied to the clipboard. ESC cancels.

Running `xot` again while it is running triggers a new capture, so it can
be bound to a keyboard shortcut.

On X11 the screen is read directly from the root window. On Wayland it is
requested from the xdg-desktop-portal Screenshot interface.
"""

import configparser
import os
import re
import secrets
import subprocess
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
ICON_NAME = "xot"
HERE = Path(__file__).resolve().parent
# running from a source checkout: use the icon in ./data
LOCAL_ICON_DIR = HERE / "data"
LOCAL_ICON = LOCAL_ICON_DIR / f"{ICON_NAME}.svg"
CONFIG_FILE = Path(GLib.get_user_config_dir()) / "xot" / "config.ini"

HANDLE = 8          # handle size, in logical pixels
MIN_SIZE = 2        # minimum selection side to allow a capture


def icon_ref():
    """Icon file path when running from source, else the themed name."""
    return str(LOCAL_ICON) if LOCAL_ICON.exists() else ICON_NAME


def is_wayland_session():
    return os.environ.get("XDG_SESSION_TYPE") == "wayland" \
        or "WaylandDisplay" in type(Gdk.Display.get_default()).__name__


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


def desktop_layout():
    """Monitor geometries in logical pixels, relative to the top-left
    corner of the whole desktop, plus the desktop size."""
    display = Gdk.Display.get_default()
    geoms = [display.get_monitor(i).get_geometry()
             for i in range(display.get_n_monitors())]
    x0 = min(g.x for g in geoms)
    y0 = min(g.y for g in geoms)
    W = max(g.x + g.width for g in geoms) - x0
    H = max(g.y + g.height for g in geoms) - y0
    monitors = [(i, Rect(g.x - x0, g.y - y0, g.width, g.height))
                for i, g in enumerate(geoms)]
    return monitors, W, H


# ---------------------------------------------------------------- screen

def grab_x11():
    root = Gdk.get_default_root_window()
    return Gdk.pixbuf_get_from_window(
        root, 0, 0, root.get_width(), root.get_height())


def grab_portal(callback):
    """Ask xdg-desktop-portal for a full screenshot.
    Calls callback(pixbuf or None, error message or None)."""
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    token = "xot" + secrets.token_hex(6)
    sender = bus.get_unique_name()[1:].replace(".", "_")
    path = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"

    def on_response(_conn, _sender, _path, _iface, _signal, params):
        bus.signal_unsubscribe(sub)
        response, results = params.unpack()
        if response != 0:
            callback(None, None if response == 1 else "el portal lo rechazó")
            return
        gfile = Gio.File.new_for_uri(results["uri"])
        try:
            pixbuf = GdkPixbuf.Pixbuf.new_from_file(gfile.get_path())
        except GLib.Error as e:
            callback(None, e.message)
            return
        finally:
            # the portal leaves the full screenshot as a file: drop it
            try:
                gfile.delete(None)
            except GLib.Error:
                pass
        callback(pixbuf, None)

    sub = bus.signal_subscribe(
        "org.freedesktop.portal.Desktop", "org.freedesktop.portal.Request",
        "Response", path, None, Gio.DBusSignalFlags.NO_MATCH_RULE,
        on_response)
    options = {"handle_token": GLib.Variant("s", token),
               "interactive": GLib.Variant("b", False)}

    def on_called(conn, res):
        try:
            conn.call_finish(res)
        except GLib.Error as e:
            bus.signal_unsubscribe(sub)
            callback(None, e.message)

    bus.call("org.freedesktop.portal.Desktop",
             "/org/freedesktop/portal/desktop",
             "org.freedesktop.portal.Screenshot", "Screenshot",
             GLib.Variant("(sa{sv})", ("", options)),
             GLib.VariantType("(o)"), Gio.DBusCallFlags.NONE, -1, None,
             on_called)


# ---------------------------------------------------------------- selection

def make_cursor(name):
    display = Gdk.Display.get_default()
    try:
        return Gdk.Cursor.new_from_name(display, name)
    except TypeError:          # name not provided by the cursor theme
        return Gdk.Cursor.new_for_display(display, Gdk.CursorType.CROSSHAIR)


class Selector:
    """Selection state over a frozen screenshot of the whole desktop.

    Coordinates are logical pixels relative to the desktop's top-left
    corner. One OverlayWindow per monitor (Wayland) or a single one
    covering the whole desktop (X11) show it and forward input here."""

    def __init__(self, shot, W, H, on_done):
        self.shot = shot
        self.W, self.H = W, H
        self.scale = shot.get_width() / W   # device px per logical px
        self.on_done = on_done              # callback(pixbuf or None)
        self.sel = None
        self.mode = None                    # "new", "move" or a handle name
        self.press = (0, 0)
        self.orig = None
        self.windows = []
        names = {name: cur for name, (_, _, cur) in HANDLES.items()}
        names.update(move="move", new="crosshair")
        self.cursors = {name: make_cursor(cur) for name, cur in names.items()}

    def redraw(self):
        for w in self.windows:
            w.area.queue_draw()

    def finish(self, pixbuf):
        # deliver before destroying the windows: on Wayland the clipboard
        # can only be set while we still have keyboard focus
        self.on_done(pixbuf)
        for w in self.windows:
            w.close_overlay()
        self.windows = []

    def hit(self, x, y):
        if not self.sel:
            return "new"
        for name, (hx, hy) in handle_positions(self.sel).items():
            if abs(x - hx) <= HANDLE and abs(y - hy) <= HANDLE:
                return name
        if self.sel.contains(x, y):
            return "move"
        return "new"

    # -- input (global coordinates) ------------------------------------

    def press_at(self, x, y, button, double):
        if button == 3:
            self.finish(None)
            return
        if button != 1:
            return
        if double and self.sel and self.sel.contains(x, y):
            self.capture()
            return
        self.mode = self.hit(x, y)
        self.press = (x, y)
        self.orig = self.sel.copy() if self.sel else None
        if self.mode == "new":
            self.sel = Rect(x, y, 0, 0)

    def motion_at(self, x, y):
        """Returns the cursor name to show."""
        x = max(0, min(x, self.W))
        y = max(0, min(y, self.H))
        if self.mode is None:
            return self.hit(x, y)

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
        self.redraw()
        return self.mode

    def release(self, button):
        if button == 1:
            self.mode = None
            if self.sel and self.sel.empty:
                self.sel = None
            self.redraw()

    def key(self, keyval, state):
        if keyval == Gdk.KEY_Escape:
            self.finish(None)
        elif keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self.capture()
        elif self.sel and keyval in (Gdk.KEY_Left, Gdk.KEY_Right,
                                     Gdk.KEY_Up, Gdk.KEY_Down):
            step = 10 if state & Gdk.ModifierType.CONTROL_MASK else 1
            dx = {Gdk.KEY_Left: -step, Gdk.KEY_Right: step}.get(keyval, 0)
            dy = {Gdk.KEY_Up: -step, Gdk.KEY_Down: step}.get(keyval, 0)
            if state & Gdk.ModifierType.SHIFT_MASK:      # resize
                self.sel.w = max(MIN_SIZE, self.sel.w + dx)
                self.sel.h = max(MIN_SIZE, self.sel.h + dy)
            else:                                        # move
                self.sel.x += dx
                self.sel.y += dy
            self.sel.clamp(self.W, self.H)
            self.redraw()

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

    # -- drawing -------------------------------------------------------

    def draw(self, cr, view):
        """Draw onto a window showing the desktop area `view` (Rect)."""
        cr.translate(-view.x, -view.y)
        cr.save()
        cr.scale(1 / self.scale, 1 / self.scale)
        Gdk.cairo_set_source_pixbuf(cr, self.shot, 0, 0)
        cr.paint()
        cr.restore()

        # dim everything outside the selection
        cr.set_source_rgba(0, 0, 0, 0.45)
        cr.rectangle(view.x, view.y, view.w, view.h)
        if self.sel:
            cr.rectangle(self.sel.x, self.sel.y, self.sel.w, self.sel.h)
        cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)   # selection is a hole
        cr.fill()

        if not self.sel:
            self.draw_hint(cr, view, "Arrastra para seleccionar · ESC cancela",
                           view.x + view.w / 2, view.y + view.h / 2,
                           center=True)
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
        self.draw_hint(cr, view, label, s.x, ty)

    def draw_hint(self, cr, view, text, x, y, center=False):
        cr.select_font_face("Sans", 0, 1)
        cr.set_font_size(13)
        ext = cr.text_extents(text)
        if center:
            x -= ext.width / 2
        x = max(view.x + 4, min(x, view.x + view.w - ext.width - 12))
        cr.set_source_rgba(0, 0, 0, 0.75)
        cr.rectangle(x - 6, y - ext.height - 6, ext.width + 12, ext.height + 12)
        cr.fill()
        cr.set_source_rgb(1, 1, 1)
        cr.move_to(x, y)
        cr.show_text(text)


class OverlayWindow(Gtk.Window):
    """Shows the part `view` of the desktop and forwards input to the
    selector. On X11 it is an override-redirect popup with an input grab;
    on Wayland a fullscreen toplevel on monitor `monitor`."""

    def __init__(self, selector, view, monitor=None):
        wayland = monitor is not None
        super().__init__(type=Gtk.WindowType.TOPLEVEL if wayland
                         else Gtk.WindowType.POPUP)
        self.selector = selector
        self.view = view
        self.seat = None
        self.grab_tries = 0
        self.set_app_paintable(True)

        if wayland:
            self.set_decorated(False)
            self.set_skip_taskbar_hint(True)
            self.fullscreen_on_monitor(Gdk.Screen.get_default(), monitor)
        else:
            self.move(view.x, view.y)
            self.set_size_request(view.w, view.h)
            self.connect("map-event", lambda *_: GLib.idle_add(self.grab))

        self.area = Gtk.DrawingArea()
        self.area.set_can_focus(True)
        self.area.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.KEY_PRESS_MASK
        )
        self.area.connect("draw", lambda _w, cr: selector.draw(cr, self.view))
        self.area.connect("button-press-event", self.on_press)
        self.area.connect("button-release-event", self.on_release)
        self.area.connect("motion-notify-event", self.on_motion)
        self.area.connect("realize", lambda w: w.get_window().set_cursor(
            selector.cursors["new"]))
        self.connect("key-press-event", self.on_key)
        self.add(self.area)

    def grab(self):
        self.seat = Gdk.Display.get_default().get_default_seat()
        status = self.seat.grab(
            self.get_window(), Gdk.SeatCapabilities.ALL, True,
            self.selector.cursors["new"], None, None, None)
        if status != Gdk.GrabStatus.SUCCESS and self.grab_tries < 20:
            self.grab_tries += 1
            GLib.timeout_add(50, self.grab)
            return False
        self.area.grab_focus()
        return False

    def close_overlay(self):
        if self.seat:
            self.seat.ungrab()
        self.destroy()

    def on_press(self, _w, ev):
        double = ev.type == Gdk.EventType._2BUTTON_PRESS
        self.selector.press_at(ev.x + self.view.x, ev.y + self.view.y,
                               ev.button, double)
        return True

    def on_motion(self, _w, ev):
        cursor = self.selector.motion_at(ev.x + self.view.x,
                                         ev.y + self.view.y)
        gdkwin = self.area.get_window()
        if cursor and gdkwin:
            gdkwin.set_cursor(self.selector.cursors[cursor])
        return True

    def on_release(self, _w, ev):
        self.selector.release(ev.button)
        return True

    def on_key(self, _w, ev):
        self.selector.key(ev.keyval, ev.state)
        return True


# ---------------------------------------------------------------- tray

class Tray:
    """Tray icon. Same behaviour on every desktop (it is what AppIndicator,
    used by GNOME, allows): left click opens the menu, middle click starts
    a capture.

    Backends: XApp.StatusIcon (Cinnamon), AppIndicator (GNOME with the
    AppIndicator extension) and Gtk.StatusIcon (X11 fallback)."""

    TOOLTIP = "xot: capturar región"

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
        if "Cinnamon" not in desktop and not XApp.StatusIcon.any_monitors():
            return False
        icon = XApp.StatusIcon()
        icon.set_name(APP_NAME)
        icon.set_icon_name(icon_ref())
        icon.set_tooltip_text(self.TOOLTIP)
        icon.set_primary_menu(self.menu)
        icon.set_secondary_menu(self.menu)
        icon.connect("activate", self._xapp_activate)
        icon.set_visible(True)
        self.impl = icon
        return True

    def _xapp_activate(self, _icon, button, _time):
        if button == 2:
            self.on_capture()

    def _appindicator(self):
        try:
            gi.require_version("AyatanaAppIndicator3", "0.1")
            from gi.repository import AyatanaAppIndicator3 as AI
        except ValueError:
            gi.require_version("AppIndicator3", "0.1")
            from gi.repository import AppIndicator3 as AI
        ind = AI.Indicator.new(APP_NAME, ICON_NAME,
                               AI.IndicatorCategory.APPLICATION_STATUS)
        if LOCAL_ICON.exists():
            ind.set_icon_theme_path(str(LOCAL_ICON_DIR))
        ind.set_icon_full(ICON_NAME, "xot")
        ind.set_title("xot")
        ind.set_status(AI.IndicatorStatus.ACTIVE)
        ind.set_menu(self.menu)
        ind.set_secondary_activate_target(self.menu.get_children()[0])
        self.impl = ind
        return True

    def _gtk(self):
        if is_wayland_session():
            return False
        ref = icon_ref()
        icon = Gtk.StatusIcon.new_from_file(ref) if "/" in ref \
            else Gtk.StatusIcon.new_from_icon_name(ref)
        icon.set_tooltip_text(self.TOOLTIP)

        def popup(i, button, time):
            self.menu.popup(None, None, Gtk.StatusIcon.position_menu,
                            i, button, time)

        def press(i, ev):
            if ev.button == 2:
                self.on_capture()
                return True
            return False

        icon.connect("activate", lambda i: popup(
            i, 1, Gtk.get_current_event_time()))
        icon.connect("popup-menu", popup)
        icon.connect("button-press-event", press)
        self.impl = icon
        return True


# ---------------------------------------------------------------- app

class XotApp(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID,
                         flags=Gio.ApplicationFlags.FLAGS_NONE)
        self.tray = None
        self.busy = False
        self.selector = None
        self.cfg = None
        self.notify = None
        self.activated = False
        self.last_capture = None
        self.notifications = set()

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
        if self.activated:
            self.start_capture()
        self.activated = True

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

    def latest_capture(self):
        """The last capture: the one made in this session or, after a
        restart, the newest file in the save dir matching `filename`."""
        if self.last_capture and self.last_capture.exists():
            return self.last_capture
        pattern = re.sub(r"%.", "*", self.cfg["filename"])
        files = [f for f in self.save_dir().glob(pattern) if f.is_file()]
        return max(files, key=lambda f: f.stat().st_mtime, default=None)

    def open_dir(self):
        """Open the captures folder with the last capture selected."""
        latest = self.latest_capture()
        if latest:
            try:
                Gio.bus_get_sync(Gio.BusType.SESSION).call_sync(
                    "org.freedesktop.FileManager1",
                    "/org/freedesktop/FileManager1",
                    "org.freedesktop.FileManager1", "ShowItems",
                    GLib.Variant("(ass)", ([latest.as_uri()], "")),
                    None, Gio.DBusCallFlags.NONE, 5000, None)
                return
            except GLib.Error:
                pass       # no file manager implements it: open the folder
        Gio.AppInfo.launch_default_for_uri(self.save_dir().as_uri(), None)

    def start_capture(self):
        if self.busy:
            return
        self.busy = True
        # give the tray menu time to disappear before grabbing the screen
        GLib.timeout_add(self.cfg.getint("delay_ms", 250), self.grab_screen)

    def grab_screen(self):
        if is_wayland_session():
            grab_portal(self.show_selector)
        else:
            shot = grab_x11()
            self.show_selector(shot, None if shot else "error de X11")
        return False

    def show_selector(self, shot, error):
        if shot is None:
            self.busy = False
            if error:
                self.message("No se pudo capturar la pantalla", error)
            return

        monitors, W, H = desktop_layout()
        self.selector = Selector(shot, W, H, self.capture_done)
        if "WaylandDisplay" in type(Gdk.Display.get_default()).__name__:
            windows = [OverlayWindow(self.selector, geom, monitor=i)
                       for i, geom in monitors]
        else:
            windows = [OverlayWindow(self.selector, Rect(0, 0, W, H))]
        self.selector.windows = windows
        for w in windows:
            w.show_all()
            w.present()

    def capture_done(self, pixbuf):
        self.busy = False
        self.selector = None
        if pixbuf is None:
            return
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        clipboard.set_image(pixbuf)
        clipboard.store()
        name = datetime.now().strftime(self.cfg["filename"])
        path = self.save_dir() / name
        try:
            pixbuf.savev(str(path), "png", [], [])
        except GLib.Error as e:
            self.message("Copiada al portapapeles, pero no se pudo guardar",
                         e.message)
            return
        self.last_capture = path
        self.message("Captura guardada y copiada al portapapeles",
                     str(path), str(path), on_click=self.open_dir)

    def message(self, summary, body="", icon=None, on_click=None):
        print(f"xot: {summary} {body}".strip())
        if not self.notify:
            return
        n = self.notify.Notification.new(summary, body, icon or icon_ref())
        if on_click:
            # "default" is the action run when the notification is clicked
            n.add_action("default", "Mostrar en la carpeta",
                         lambda *_: on_click())
            # keep it alive until closed, or the action is never delivered
            self.notifications.add(n)
            n.connect("closed", self.notifications.discard)
        try:
            n.show()
        except GLib.Error:
            self.notifications.discard(n)


def detach(argv):
    """Run again in the background, in a new session and without the
    terminal, so the shell that launched us is released at once. Output
    goes to a log file."""
    log_dir = Path(GLib.get_user_cache_dir()) / "xot"
    log_dir.mkdir(parents=True, exist_ok=True)
    with open(os.devnull, "rb") as devnull, \
            open(log_dir / "xot.log", "ab") as log:
        subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "--foreground",
             *argv[1:]],
            stdin=devnull, stdout=log, stderr=log, start_new_session=True)


def main():
    argv = list(sys.argv)
    foreground = False
    for opt in ("-f", "--foreground"):
        while opt in argv:
            argv.remove(opt)
            foreground = True
    if not foreground:
        detach(argv)
        return 0
    app = XotApp()
    return app.run(argv)


if __name__ == "__main__":
    sys.exit(main())
