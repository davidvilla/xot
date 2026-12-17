#!/usr/bin/env python3
"""xot: tray icon to capture a screen region (GNOME/Cinnamon, X11/Wayland).

Click the tray icon and choose "Capturar región", drag to select a region, adjust it with the mouse (move it or drag its handles)
and press ENTER. The capture is saved as PNG in the pictures directory and
copied to the clipboard. ESC cancels. A middle click on the icon repeats
the last kind of capture made (or opens the menu if there is none yet).

Running `xot` again while it is running triggers a new capture, so it can
be bound to a keyboard shortcut.

On X11 a single window can also be captured ("Capturar ventana", or
`xot --window`): click it and it is grabbed with a margin around it, over a
plain background (white by default) put behind it for the occasion, whatever
the desktop really shows there. It can be resized to a fixed size first.

On X11 the screen is read directly from the root window. On Wayland it is
requested from the xdg-desktop-portal Screenshot interface.
"""

import array
import configparser
import ctypes
import ctypes.util
import math
import os
import re
import secrets
import shutil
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
MAX_CAPTURE_DELAY = 60       # seconds
# note on X11-only features in a Wayland session
NO_WAYLAND = "No disponible en Wayland"
# middle_click values: text in the preferences, tray tooltip and the
# AppIndicator menu entry
MIDDLE_CLICK = {
    "last": ("Repetir el último tipo de captura", "repite la última captura",
             "Repetir la última captura"),
    "region": ("Capturar región", "captura una región", "Capturar región"),
    "window": ("Capturar ventana (solo X11)", "captura una ventana",
               "Capturar ventana"),
}
LAST_REGION_FILE = Path(GLib.get_user_cache_dir()) / "xot" / "last-region"

HANDLE = 8          # handle size, in logical pixels
MIN_SIZE = 2        # minimum selection side to allow a capture


def icon_ref():
    """Icon file path when running from source, else the themed name."""
    return str(LOCAL_ICON) if LOCAL_ICON.exists() else ICON_NAME


def is_wayland_session():
    return os.environ.get("XDG_SESSION_TYPE") == "wayland" \
        or "WaylandDisplay" in type(Gdk.Display.get_default()).__name__


# ---------------------------------------------------------------- config

# key -> (default, example for the commented template, description)
def config_spec():
    pictures = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES)
    return {
        "save_dir": (pictures or str(Path.home() / "Pictures"),
                     "~/Imágenes/Capturas",
                     "Directorio de las capturas (por defecto, el directorio "
                     "XDG de imágenes)"),
        "filename": ("captura-%Y-%m-%d-%H%M%S.png", None,
                     "Nombre del fichero, en formato strftime"),
        "notify": ("yes", None,
                   "Mostrar una notificación tras cada captura (yes/no)"),
        "delay_ms": ("250", None,
                     "Espera (ms) antes de congelar la pantalla, para que se "
                     "cierre el menú"),
        "sound": ("yes", None,
                  "Sonido de captura: el evento «screen-capture» del tema de "
                  "sonidos del escritorio (yes/no)"),
        "flash": ("yes", None, "Destello al capturar (yes/no)"),
        "middle_click": ("last", None,
                         "Clic central sobre el icono: region (capturar "
                         "región), window (capturar ventana, solo X11; en "
                         "Wayland, región) o last (repetir el último tipo de "
                         "captura de la sesión; sin ninguna aún, abre el "
                         "menú)"),
        "capture_delay": ("0", None,
                          "Retardo (s) antes de capturar, con cuenta atrás, "
                          "para desplegar menús o similares; 0 = ninguno"),
        "pointer": ("no", None,
                    "Incluir el puntero del ratón en la captura (solo X11) "
                    "(yes/no)"),
        "rounded": ("no", None,
                    "Redondear las esquinas de la imagen (yes/no)"),
        "corner_radius": ("10", None, "Radio de esas esquinas (px)"),
        "shadow": ("no", None,
                   "Añadir una sombra alrededor de la imagen, sobre fondo "
                   "transparente (yes/no)"),
        "window_resize": ("no", None,
                          "Captura de ventana (solo X11): redimensionar la "
                          "ventana a window_size antes de capturarla (yes/no)"),
        "window_size": ("1100x600", None, "Tamaño, ANCHOxALTO en px"),
        "window_place": ("keep", None,
                         "Colocar la ventana antes de capturarla: keep (donde "
                         "esté), center (centrada en su monitor) o fixed (en "
                         "window_x, window_y)"),
        "window_x": ("50", None, "Posición (px) de la esquina superior "
                                 "izquierda de la ventana con fixed"),
        "window_y": ("200", None, "Ídem, coordenada vertical"),
        "window_margin": ("40", None, "Margen (px) alrededor de la ventana"),
        "window_backdrop": ("yes", None,
                            "Poner un fondo liso detrás de la ventana, tape lo "
                            "que tape en el escritorio (yes/no)"),
        "window_background": ("#ffffff", None, "Color de ese fondo"),
    }


def config_text(values=None):
    """config.ini contents: every key commented out with its example, or
    with `values` (a mapping) set."""
    lines = ["# Configuración de xot. "
             + ("Editable también desde «Preferencias»." if values else
                "Descomenta y cambia lo que necesites."),
             "[xot]"]
    for key, (default, example, doc) in config_spec().items():
        lines.append("")
        lines += [f"# {d}" for d in doc_lines(doc)]
        if values is None:
            lines.append(f"# {key} = {example or default}")
        else:
            lines.append(f"{key} = {values[key]}")
    return "\n".join(lines) + "\n"


def doc_lines(text, width=74):
    out, line = [], ""
    for word in text.split():
        if line and len(line) + 1 + len(word) > width:
            out.append(line)
            line = word
        else:
            line = f"{line} {word}" if line else word
    return out + [line]


def load_config():
    cfg = configparser.ConfigParser(interpolation=None)
    cfg["xot"] = {k: v[0] for k, v in config_spec().items()}
    if CONFIG_FILE.exists():
        cfg.read(CONFIG_FILE)
    else:
        CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(config_text())
    return cfg["xot"]


def save_config(cfg):
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(config_text(cfg))


def middle_click_action(cfg):
    """middle_click setting, valid for this session: "last", "region" or
    "window" (only X11)."""
    action = cfg.get("middle_click", "last")
    if action not in MIDDLE_CLICK:
        return "last"
    if action == "window" and is_wayland_session():
        return "region"
    return action


# ---------------------------------------------------------------- autostart

AUTOSTART_NAME = "xot.desktop"
DESKTOP_GROUP = "Desktop Entry"


def user_autostart():
    return Path(GLib.get_user_config_dir()) / "autostart" / AUTOSTART_NAME


def system_autostart():
    """The autostart entry installed for every user (the package's), or
    None."""
    for d in GLib.get_system_config_dirs():
        f = Path(d) / "autostart" / AUTOSTART_NAME
        if f.exists():
            return f
    return None


def entry_enabled(path):
    kf = GLib.KeyFile()
    try:
        kf.load_from_file(str(path), GLib.KeyFileFlags.NONE)
    except GLib.Error:
        return False

    def flag(key, default):
        try:
            return kf.get_boolean(DESKTOP_GROUP, key)
        except GLib.Error:
            return default
    return not flag("Hidden", False) and flag("X-GNOME-Autostart-enabled", True)


def autostart_enabled():
    """Whether xot starts with the user's session: the user's entry, if
    any, overrides the system one (XDG autostart spec)."""
    user = user_autostart()
    if user.exists():
        return entry_enabled(user)
    system = system_autostart()
    return bool(system) and entry_enabled(system)


def set_autostart(enabled):
    """Turn starting with the session on or off for this user, with an
    entry in ~/.config/autostart (a copy of the system one, if needed, with
    Hidden and X-GNOME-Autostart-enabled set, as the desktops' own
    "startup applications" tools do)."""
    user = user_autostart()
    if not user.exists():
        system = system_autostart()
        if enabled == bool(system and entry_enabled(system)):
            return      # already as wanted
        try:
            app = Gio.DesktopAppInfo.new(AUTOSTART_NAME)
        except TypeError:       # no such launcher installed
            app = None
        base = system or (Path(app.get_filename()) if app else None)
    else:
        base = user
    kf = GLib.KeyFile()
    flags = GLib.KeyFileFlags.KEEP_COMMENTS | GLib.KeyFileFlags.KEEP_TRANSLATIONS
    if base:
        kf.load_from_file(str(base), flags)
    else:       # not installed: run this very script
        kf.set_string(DESKTOP_GROUP, "Type", "Application")
        kf.set_string(DESKTOP_GROUP, "Name", APP_NAME)
        kf.set_string(DESKTOP_GROUP, "Exec",
                      shutil.which(APP_NAME) or str(Path(__file__).resolve()))
        kf.set_string(DESKTOP_GROUP, "Icon", icon_ref())
    kf.set_boolean(DESKTOP_GROUP, "Hidden", not enabled)
    kf.set_boolean(DESKTOP_GROUP, "X-GNOME-Autostart-enabled", enabled)
    user.parent.mkdir(parents=True, exist_ok=True)
    kf.save_to_file(str(user))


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

def grab_x11(pointer=False):
    """The whole screen (X11), with the mouse pointer drawn on it if
    `pointer`."""
    root = Gdk.get_default_root_window()
    shot = Gdk.pixbuf_get_from_window(
        root, 0, 0, root.get_width(), root.get_height())
    if shot is not None and pointer:
        draw_pointer(shot)
    return shot


class XFixesCursorImage(ctypes.Structure):
    _fields_ = [("x", ctypes.c_short), ("y", ctypes.c_short),
                ("width", ctypes.c_ushort), ("height", ctypes.c_ushort),
                ("xhot", ctypes.c_ushort), ("yhot", ctypes.c_ushort),
                ("cursor_serial", ctypes.c_ulong),
                ("pixels", ctypes.POINTER(ctypes.c_ulong)),
                ("atom", ctypes.c_ulong), ("name", ctypes.c_char_p)]


def pointer_image():
    """The current pointer image (X11, XFixes extension), as (cairo
    surface, x, y) of its top-left corner in screen device pixels; None if
    it cannot be read."""
    try:
        xlib = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
        xfixes = ctypes.CDLL(ctypes.util.find_library("Xfixes")
                             or "libXfixes.so.3")
    except OSError:
        return None
    xlib.XOpenDisplay.restype = ctypes.c_void_p
    xlib.XOpenDisplay.argtypes = [ctypes.c_char_p]
    xlib.XCloseDisplay.argtypes = [ctypes.c_void_p]
    xlib.XFree.argtypes = [ctypes.c_void_p]
    xfixes.XFixesGetCursorImage.restype = ctypes.POINTER(XFixesCursorImage)
    xfixes.XFixesGetCursorImage.argtypes = [ctypes.c_void_p]

    dpy = xlib.XOpenDisplay(Gdk.Display.get_default().get_name().encode())
    if not dpy:
        return None
    try:
        img = xfixes.XFixesGetCursorImage(dpy)
        if not img:
            return None
        try:
            c = img.contents
            # one premultiplied ARGB pixel per (long) item: cairo's ARGB32
            data = array.array("I", (v & 0xFFFFFFFF for v in
                                     c.pixels[:c.width * c.height]))
            surface = cairo.ImageSurface.create_for_data(
                data, cairo.FORMAT_ARGB32, c.width, c.height, c.width * 4)
            return surface, c.x - c.xhot, c.y - c.yhot
        finally:
            xlib.XFree(img)
    finally:
        xlib.XCloseDisplay(dpy)


def draw_pointer(shot):
    """Draw the mouse pointer on `shot` (a screenshot of the whole X11
    screen), in place."""
    cursor = pointer_image()
    if cursor is None:
        print("xot: no se pudo leer el puntero (XFixes)", file=sys.stderr)
        return
    surface, x, y = cursor
    x0, y0 = max(0, x), max(0, y)
    x1 = min(shot.get_width(), x + surface.get_width())
    y1 = min(shot.get_height(), y + surface.get_height())
    if x1 <= x0 or y1 <= y0:
        return
    # compose only the patch under the pointer
    w, h = x1 - x0, y1 - y0
    patch = cairo.ImageSurface(cairo.FORMAT_RGB24, w, h)
    cr = cairo.Context(patch)
    Gdk.cairo_set_source_pixbuf(cr, shot.new_subpixbuf(x0, y0, w, h), 0, 0)
    cr.paint()
    cr.set_source_surface(surface, x - x0, y - y0)
    cr.paint()
    patch.flush()
    Gdk.pixbuf_get_from_surface(patch, 0, 0, w, h).copy_area(
        0, 0, w, h, shot, x0, y0)


def rounded_rect(cr, x, y, w, h, r):
    r = max(0, min(r, w / 2, h / 2))
    if r == 0:
        cr.rectangle(x, y, w, h)
        return
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


SHADOW_BLUR = 20        # px the shadow spreads
SHADOW_OFFSET = 6       # px it is moved down
SHADOW_ALPHA = 0.45     # opacity next to the image


def decorate(pixbuf, radius, shadow):
    """`pixbuf` with rounded corners of `radius` px and/or a soft shadow
    around it over a transparent background."""
    if radius <= 0 and not shadow:
        return pixbuf
    w, h = pixbuf.get_width(), pixbuf.get_height()
    pad = SHADOW_BLUR + SHADOW_OFFSET if shadow else 0
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w + 2 * pad, h + 2 * pad)
    cr = cairo.Context(surface)
    if shadow:
        # nested layers, each a little larger: together they reach
        # SHADOW_ALPHA by the image and fade out SHADOW_BLUR px away
        layer = 1 - (1 - SHADOW_ALPHA) ** (1 / SHADOW_BLUR)
        cr.set_source_rgba(0, 0, 0, layer)
        for i in range(SHADOW_BLUR, 0, -1):
            rounded_rect(cr, pad - i, pad + SHADOW_OFFSET - i,
                         w + 2 * i, h + 2 * i, radius + i)
            cr.fill()
    rounded_rect(cr, pad, pad, w, h, radius)
    cr.clip()
    Gdk.cairo_set_source_pixbuf(cr, pixbuf, pad, pad)
    cr.paint()
    surface.flush()
    return Gdk.pixbuf_get_from_surface(surface, 0, 0,
                                       w + 2 * pad, h + 2 * pad)


def crop(shot, r, scale):
    """Copy of the part of `shot` under `r` (logical pixels); `scale` is
    device pixels per logical pixel."""
    px = max(0, round(r.x * scale))
    py = max(0, round(r.y * scale))
    pw = min(round(r.w * scale), shot.get_width() - px)
    ph = min(round(r.h * scale), shot.get_height() - py)
    return shot.new_subpixbuf(px, py, pw, ph).copy()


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


# ---------------------------------------------------------------- shutter

class Sound:
    """The capture sound of the desktop's sound theme: the "screen-capture"
    event of the theme set in the desktop settings, played with libcanberra
    (GSound). Without GSound, the freedesktop file with pw-play/paplay."""

    EVENT = "screen-capture"
    FALLBACK = Path("/usr/share/sounds/freedesktop/stereo/screen-capture.oga")

    def __init__(self):
        self.ctx = None
        try:
            gi.require_version("GSound", "1.0")
            from gi.repository import GSound
            ctx = GSound.Context()
            ctx.init()
            self.ctx = ctx
        except (ValueError, ImportError, GLib.Error):
            pass

    def play(self):
        if self.ctx:
            attrs = {"event.id": self.EVENT,
                     "event.description": "Captura de pantalla"}
            theme = Gtk.Settings.get_default().props.gtk_sound_theme_name
            if theme:
                attrs["canberra.xdg-theme.name"] = theme
            try:
                self.ctx.play_simple(attrs, None)
                return
            except GLib.Error as e:
                print(f"xot: sonido: {e.message}", file=sys.stderr)
        if not self.FALLBACK.exists():
            return
        for player in ("pw-play", "paplay"):
            try:
                Gio.Subprocess.new([player, str(self.FALLBACK)],
                                   Gio.SubprocessFlags.STDOUT_SILENCE
                                   | Gio.SubprocessFlags.STDERR_SILENCE)
                return
            except GLib.Error:
                continue


# shells that flash an area on request (GNOME Shell only allows it to its
# own tools, so there it usually fails)
FLASH_SERVICES = (
    ("org.Cinnamon", "/org/Cinnamon", "org.Cinnamon"),
    ("org.gnome.Shell.Screenshot", "/org/gnome/Shell/Screenshot",
     "org.gnome.Shell.Screenshot"),
)


def desktop_flash(r, scale):
    """Ask the desktop shell, over D-Bus, for its own capture flash over
    `r` (logical pixels). False if no shell does it."""
    args = GLib.Variant("(iiii)", tuple(round(v * scale)
                                        for v in (r.x, r.y, r.w, r.h)))
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    for name, path, iface in FLASH_SERVICES:
        try:
            bus.call_sync(name, path, iface, "FlashArea", args, None,
                          Gio.DBusCallFlags.NO_AUTO_START, 500, None)
            return True
        except GLib.Error:
            continue
    return False


FLASH_ALPHA = 0.8       # initial opacity of xot's own flash
FLASH_STEP = 0.07       # opacity lost every 15 ms (~170 ms in all)


class Flash(Gtk.Window):
    """xot's own flash, for when the desktop does not provide one: a white
    popup over `rect` (X11) or a fullscreen window on `monitor` (Wayland)
    that fades out and goes away."""

    def __init__(self, rect, monitor=None):
        wayland = monitor is not None
        super().__init__(type=Gtk.WindowType.TOPLEVEL if wayland
                         else Gtk.WindowType.POPUP)
        if wayland:
            self.set_decorated(False)
            self.set_accept_focus(False)
            self.set_skip_taskbar_hint(True)
            self.fullscreen_on_monitor(Gdk.Screen.get_default(), monitor)
        self.alpha = FLASH_ALPHA
        visual = self.get_screen().get_rgba_visual()
        self.translucent = visual is not None and self.get_screen().is_composited()
        if self.translucent:
            self.set_visual(visual)
        self.set_app_paintable(True)
        self.move(rect.x, rect.y)
        self.set_size_request(rect.w, rect.h)
        self.connect("draw", self.on_draw)
        self.show_all()
        GLib.timeout_add(15, self.fade)

    def on_draw(self, _w, cr):
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(1, 1, 1, self.alpha if self.translucent else 1)
        cr.paint()
        return True

    def fade(self):
        self.alpha -= FLASH_STEP
        if self.alpha <= 0:
            self.destroy()
            return False
        self.queue_draw()
        return True


def flash_screen():
    """xot's own flash over the whole desktop."""
    monitors, W, H = desktop_layout()
    if "WaylandDisplay" in type(Gdk.Display.get_default()).__name__:
        for i, geom in monitors:
            Flash(geom, monitor=i)
    else:
        Flash(Rect(0, 0, W, H))


class SecondsBox(Gtk.Window):
    """A number of seconds in a box at the bottom of the monitor with the
    pointer."""

    SIZE = 110

    def __init__(self, seconds):
        wayland = is_wayland_session()
        super().__init__(type=Gtk.WindowType.TOPLEVEL if wayland
                         else Gtk.WindowType.POPUP)
        self.left = seconds
        self.set_decorated(False)
        self.set_keep_above(True)
        self.set_accept_focus(False)
        self.set_skip_taskbar_hint(True)
        screen = self.get_screen()
        visual = screen.get_rgba_visual()
        self.translucent = visual is not None and screen.is_composited()
        if self.translucent:
            self.set_visual(visual)
        self.set_app_paintable(True)
        self.set_size_request(self.SIZE, self.SIZE)
        self.label = Gtk.Label()
        self.add(self.label)
        self.connect("draw", self.on_draw)
        if not wayland:
            display = Gdk.Display.get_default()
            _screen, px, py = display.get_default_seat().get_pointer() \
                .get_position()
            wa = display.get_monitor_at_point(px, py).get_workarea()
            self.move(wa.x + (wa.width - self.SIZE) // 2,
                      wa.y + wa.height - self.SIZE - 60)
        self.update()
        self.show_all()

    def update(self):
        self.label.set_markup(
            f"<span size='xx-large' weight='bold' foreground='white'>"
            f"<big><big>{self.left}</big></big></span>")

    def on_draw(self, _w, cr):
        w, h = self.get_allocated_width(), self.get_allocated_height()
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        rounded_rect(cr, 0, 0, w, h, 18 if self.translucent else 0)
        cr.set_source_rgba(0, 0, 0, 0.75 if self.translucent else 1)
        cr.fill()
        cr.set_operator(cairo.OPERATOR_OVER)
        return False        # then the label is drawn


class Countdown(SecondsBox):
    """Seconds left before a delayed capture. Calls on_end() once it is
    gone from the screen, so it does not show up in the capture."""

    GONE_MS = 250       # time for the compositor to drop it

    def __init__(self, seconds, on_end):
        super().__init__(seconds)
        self.on_end = on_end
        GLib.timeout_add(1000, self.tick)

    def tick(self):
        self.left -= 1
        if self.left > 0:
            self.update()
            return True
        self.destroy()
        GLib.timeout_add(self.GONE_MS, lambda: self.on_end() or False)
        return False


class DelayIndicator(SecondsBox):
    """The capture delay just set (mouse wheel over the tray icon), shown
    like the countdown for a moment."""

    SHOW_MS = 1200

    def __init__(self, seconds):
        super().__init__(seconds)
        self.timer = GLib.timeout_add(self.SHOW_MS, self.expire)

    def set_seconds(self, seconds):
        self.left = seconds
        self.update()
        GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(self.SHOW_MS, self.expire)

    def expire(self):
        self.timer = None
        self.destroy()
        return False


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

    def __init__(self, shot, W, H, on_done, on_shutter):
        self.shot = shot
        self.W, self.H = W, H
        self.scale = shot.get_width() / W   # device px per logical px
        self.on_done = on_done              # callback(pixbuf or None)
        # callback(rect) at the moment of the capture: plays the sound and
        # tells whether to flash (over the whole overlay: a flash asked to
        # the desktop would be hidden behind it)
        self.on_shutter = on_shutter
        self.flash = None                   # opacity of our own flash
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
        self.close()

    def close(self):
        for w in self.windows:
            w.close_overlay()
        self.windows = []

    def fade(self):
        self.flash -= FLASH_STEP
        if self.flash <= 0:
            self.close()
            return False
        self.redraw()
        return True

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
        if self.flash is not None:          # already captured, fading out
            return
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
        if self.flash is not None:
            return None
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
        if self.flash is not None:
            return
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
        flash = self.on_shutter(self.sel.copy())
        pixbuf = crop(self.shot, self.sel, self.scale)
        if not flash:
            self.finish(pixbuf)
            return
        self.on_done(pixbuf)
        self.flash = FLASH_ALPHA
        self.redraw()
        GLib.timeout_add(15, self.fade)

    # -- drawing -------------------------------------------------------

    def draw(self, cr, view):
        """Draw onto a window showing the desktop area `view` (Rect)."""
        cr.translate(-view.x, -view.y)
        cr.save()
        cr.scale(1 / self.scale, 1 / self.scale)
        Gdk.cairo_set_source_pixbuf(cr, self.shot, 0, 0)
        cr.paint()
        cr.restore()

        if self.flash is not None:      # captured: whole screen flash
            cr.set_source_rgba(1, 1, 1, self.flash)
            cr.paint()
            return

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


# ---------------------------------------------------------------- window (X11)

def parse_size(text):
    """'1100x600' -> (1100, 600); anything else -> None."""
    m = re.fullmatch(r"\s*(\d+)\s*[xX×]\s*(\d+)\s*", text or "")
    return (int(m[1]), int(m[2])) if m else None


def wmctrl(*args):
    """Run wmctrl; False if it fails or is not installed."""
    try:
        return subprocess.run(["wmctrl", *args],
                              capture_output=True).returncode == 0
    except FileNotFoundError:
        return False


def raise_folder_window(folder):
    """Bring to the front a window of the default file manager already
    showing `folder` (X11, found by its WM_CLASS and title), so that it is
    reused instead of opening another one. False if there is none.

    Nautilus is left out: its ShowItems already reuses the window, and
    selects the file too, which raising it cannot do."""
    if is_wayland_session():
        return False
    app = Gio.AppInfo.get_default_for_type("inode/directory", False)
    exe = Path(app.get_executable() or "").name if app else ""
    if not exe or exe == "nautilus":
        return False
    try:
        out = subprocess.run(["wmctrl", "-lx"], capture_output=True,
                             text=True).stdout
    except FileNotFoundError:
        return False
    folder = Path(folder)
    titles = {GLib.filename_display_basename(str(folder)), str(folder)}
    try:
        titles.add("~/" + str(folder.relative_to(Path.home())))
    except ValueError:
        pass
    for line in out.splitlines():
        # id, desktop, WM_CLASS "instance.Class", host, title
        fields = line.split(None, 4)
        if len(fields) < 5:
            continue
        xid, _desk, wm_class, _host, title = fields
        if wm_class.split(".")[0].lower() == exe.lower() and \
                title.strip() in titles:
            return wmctrl("-i", "-a", xid)
    return False


class KeyGrab(Gtk.Window):
    """Invisible window that takes the keyboard (X11) and calls on_escape()
    when ESC is pressed."""

    def __init__(self, on_escape):
        super().__init__(type=Gtk.WindowType.POPUP)
        self.on_escape = on_escape
        self.seat = None
        self.tries = 0
        self.move(-10, -10)
        self.set_size_request(1, 1)
        self.add_events(Gdk.EventMask.KEY_PRESS_MASK)
        self.connect("key-press-event", self.on_key)
        self.connect("map-event", lambda *_: GLib.idle_add(self.grab))
        self.show()

    def grab(self):
        if not self.get_window():
            return False
        self.seat = Gdk.Display.get_default().get_default_seat()
        status = self.seat.grab(self.get_window(),
                                Gdk.SeatCapabilities.KEYBOARD, False,
                                None, None, None, None)
        if status != Gdk.GrabStatus.SUCCESS and self.tries < 20:
            self.tries += 1
            GLib.timeout_add(50, self.grab)
        return False

    def on_key(self, _w, ev):
        if ev.keyval == Gdk.KEY_Escape:
            self.on_escape()
        return True

    def close(self):
        if self.seat:
            self.seat.ungrab()
            self.seat = None
        self.destroy()


class WindowPicker:
    """Let the user click a window (with xwininfo, which also finds the
    client window under the window manager frame); ESC cancels.
    Calls callback(X window id or None, error message or None: cancelled)."""

    def __init__(self, callback):
        self.callback = callback
        self.done = False
        self.keys = None
        try:
            self.proc = Gio.Subprocess.new(
                ["xwininfo"],
                Gio.SubprocessFlags.STDOUT_PIPE
                | Gio.SubprocessFlags.STDERR_PIPE)
        except GLib.Error as e:
            self.finish(None, f"no se pudo ejecutar xwininfo: {e.message}")
            return
        # xwininfo only grabs the pointer: take the keyboard for ESC
        self.keys = KeyGrab(self.cancel)
        self.proc.communicate_utf8_async(None, None, self.picked)

    def cancel(self):
        if not self.done:
            self.finish(None, None)
            self.proc.force_exit()

    def picked(self, proc, res):
        if self.done:
            return
        try:
            _ok, out, err = proc.communicate_utf8_finish(res)
        except GLib.Error as e:
            self.finish(None, e.message)
            return
        m = re.search(r"Window id: (0x[0-9a-fA-F]+)", out or "")
        if not proc.get_successful() or not m:
            self.finish(None, (err or "").strip()
                        or "no se eligió ninguna ventana")
            return
        xid = int(m[1], 16)
        if xid == Gdk.get_default_root_window().get_xid():
            self.finish(None, "has pulsado sobre el escritorio, no en una ventana")
            return
        self.finish(xid, None)

    def finish(self, xid, error):
        self.done = True
        if self.keys:
            self.keys.close()
            self.keys = None
        self.callback(xid, error)


class Backdrop(Gtk.Window):
    """Undecorated window of a solid colour, put just behind the window
    being captured so it shows up over that colour."""

    def __init__(self, rect, rgba):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.rgba = rgba
        self.set_decorated(False)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_accept_focus(False)
        self.set_resizable(False)
        self.set_app_paintable(True)
        self.set_size_request(rect.w, rect.h)
        self.move(rect.x, rect.y)
        self.connect("draw", self.on_draw)

    def on_draw(self, _w, cr):
        Gdk.cairo_set_source_rgba(cr, self.rgba)
        cr.paint()
        return True


class WindowCapture:
    """Capture window `xid` (X11) plus `margin` px around it, over a
    backdrop of colour `rgba` (None: no backdrop): resize it to `size` if
    given, raise it, place it (`place`: "keep", "center" or an (x, y) for
    its top-left corner), count down `delay` seconds, put the backdrop
    behind it, raise it again and grab the screen (with the pointer if
    `pointer`).
    Calls on_done(pixbuf or None, error message or None)."""

    SETTLE_MS = 400     # time for the window manager and apps to redraw

    def __init__(self, xid, size, margin, rgba, on_done, on_shutter,
                 place="keep", delay=0, pointer=False):
        gi.require_version("GdkX11", "3.0")
        from gi.repository import GdkX11
        self.xid = f"0x{xid:x}"
        self.margin = margin
        self.rgba = rgba
        self.on_done = on_done
        self.on_shutter = on_shutter    # as in Selector
        self.place_at = place
        self.delay = delay
        self.pointer = pointer
        self.backdrop = None
        self.gdkwin = GdkX11.X11Window.foreign_new_for_display(
            Gdk.Display.get_default(), xid)
        if self.gdkwin is None:
            GLib.idle_add(self.finish, None, "la ventana ya no existe")
            return
        if size:
            wmctrl("-i", "-r", self.xid, "-b",
                   "remove,maximized_vert,maximized_horz,fullscreen")
            if not wmctrl("-i", "-r", self.xid, "-e",
                          f"0,-1,-1,{size[0]},{size[1]}"):
                self.gdkwin.resize(*size)
        self.raise_target()
        GLib.timeout_add(self.SETTLE_MS, self.place)

    def raise_target(self):
        if not wmctrl("-i", "-a", self.xid):
            self.gdkwin.focus(Gdk.CURRENT_TIME)

    def place(self):
        if self.place_at == "keep":
            self.countdown()
            return False
        f = self.gdkwin.get_frame_extents()
        if self.place_at == "center":
            display = Gdk.Display.get_default()
            wa = display.get_monitor_at_point(
                f.x + f.width // 2, f.y + f.height // 2).get_workarea()
            x = wa.x + max(0, (wa.width - f.width) // 2)
            y = wa.y + max(0, (wa.height - f.height) // 2)
        else:
            x, y = self.place_at
        wmctrl("-i", "-r", self.xid, "-b",
               "remove,maximized_vert,maximized_horz,fullscreen")
        if not wmctrl("-i", "-r", self.xid, "-e", f"0,{x},{y},-1,-1"):
            self.gdkwin.move(x, y)
        GLib.timeout_add(self.SETTLE_MS, self.countdown)
        return False

    def countdown(self):
        if self.delay > 0:
            Countdown(self.delay, self.show_backdrop)
        else:
            self.show_backdrop()
        return False

    def show_backdrop(self):
        f = self.gdkwin.get_frame_extents()      # window with its decoration
        root = Gdk.get_default_root_window()
        m = self.margin
        x0, y0 = max(0, f.x - m), max(0, f.y - m)
        x1 = min(root.get_width(), f.x + f.width + m)
        y1 = min(root.get_height(), f.y + f.height + m)
        self.region = Rect(x0, y0, x1 - x0, y1 - y0)
        if self.region.empty:
            self.finish(None, "la ventana está fuera de la pantalla")
            return False
        if self.rgba is not None:
            self.backdrop = Backdrop(self.region, self.rgba)
            self.backdrop.show_all()
        # mapping the backdrop may put it on top: bring the window back
        GLib.timeout_add(100, self.raise_again)
        return False

    def raise_again(self):
        self.raise_target()
        GLib.timeout_add(self.SETTLE_MS, self.grab)
        return False

    def grab(self):
        shot = grab_x11(self.pointer)
        if shot is None:
            self.finish(None, "error de X11")
        else:
            scale = shot.get_width() / Gdk.get_default_root_window().get_width()
            pixbuf = crop(shot, self.region, scale)
            if not self.on_shutter(self.region, scale):
                Flash(self.region)
            self.finish(pixbuf, None)
        return False

    def finish(self, pixbuf, error):
        if self.backdrop:
            self.backdrop.destroy()
            self.backdrop = None
        self.on_done(pixbuf, error)
        return False


# ---------------------------------------------------------------- preferences

class Preferences(Gtk.Dialog):
    """Edits the [xot] section and saves it to config.ini."""

    def __init__(self, cfg, on_saved):
        super().__init__(title="Preferencias de xot")
        self.cfg = cfg
        self.on_saved = on_saved
        ref = icon_ref()
        if "/" in ref:
            self.set_icon_from_file(ref)
        else:
            self.set_icon_name(ref)
        self.add_buttons("Cancelar", Gtk.ResponseType.CANCEL,
                         "Guardar", Gtk.ResponseType.OK)
        self.set_default_response(Gtk.ResponseType.OK)
        self.grid = Gtk.Grid(row_spacing=6, column_spacing=12,
                             margin_start=18, margin_end=18,
                             margin_top=12, margin_bottom=12)
        self.get_content_area().add(self.grid)
        self.row = 0

        self.section("General")
        # not in config.ini: it is the session's autostart entry
        self.autostart = Gtk.CheckButton(
            label="Iniciar xot al entrar en la sesión", margin_start=12)
        self.autostart.set_active(autostart_enabled())
        self.grid.attach(self.autostart, 0, self.row, 2, 1)
        self.row += 1
        self.save_dir = Gtk.FileChooserButton(
            title="Carpeta de capturas",
            action=Gtk.FileChooserAction.SELECT_FOLDER)
        self.save_dir.set_filename(
            os.path.expanduser(os.path.expandvars(cfg["save_dir"])))
        self.add("Carpeta de capturas", self.save_dir)
        self.filename = Gtk.Entry(text=cfg["filename"], hexpand=True)
        self.filename.set_tooltip_text(
            "Formato strftime: %Y año, %m mes, %d día, %H%M%S hora")
        self.add("Nombre de fichero", self.filename)
        self.notify = self.check("Mostrar una notificación tras cada captura",
                                 "notify")
        wayland = is_wayland_session()
        # a combo whose "window" entry is greyed out in Wayland
        store = Gtk.ListStore(str, str, bool)
        for key, (text, _tip, _item) in MIDDLE_CLICK.items():
            store.append([key, text, key != "window" or not wayland])
        self.middle_click = Gtk.ComboBox(model=store, id_column=0)
        cell = Gtk.CellRendererText()
        self.middle_click.pack_start(cell, True)
        self.middle_click.add_attribute(cell, "text", 1)
        self.middle_click.add_attribute(cell, "sensitive", 2)
        # what it shows: in Wayland, "window" works as "region"
        self.middle_click_shown = middle_click_action(cfg)
        self.middle_click.set_active_id(self.middle_click_shown)
        if wayland:
            self.middle_click.set_tooltip_text(
                "«Capturar ventana»: no disponible en Wayland")
        self.add("Clic central en el icono", self.middle_click)

        self.section("Captura")
        self.capture_delay = self.spin(cfg.getint("capture_delay", 0),
                                       0, MAX_CAPTURE_DELAY, 1)
        self.capture_delay.set_tooltip_text(
            "Cuenta atrás antes de capturar, para desplegar menús; 0 = ninguna")
        self.add("Retardo (s)", self.capture_delay)
        self.pointer = self.check("Incluir el puntero del ratón (solo X11)",
                                  "pointer")
        if wayland:
            self.pointer.set_sensitive(False)
            self.pointer.set_tooltip_text(NO_WAYLAND)
            self.note(NO_WAYLAND)

        self.section("Efectos")
        self.sound = self.check("Sonido de captura (tema de sonidos del "
                                "escritorio)", "sound")
        self.flash = self.check("Destello", "flash")

        self.section("Acabado de la imagen")
        self.radius = self.spin(cfg.getint("corner_radius", 10), 1, 200, 1)
        self.rounded = self.check("Esquinas redondeadas, radio (px)",
                                  "rounded", self.radius)
        self.shadow = self.check("Sombra alrededor (fondo transparente)",
                                 "shadow")

        self.section("Captura de ventana" + (" (solo en X11)" if wayland
                                             else ""))
        if wayland:
            self.note(NO_WAYLAND)
        first = self.row
        size = parse_size(cfg["window_size"]) or (1100, 600)
        self.width = self.spin(size[0], 100, 10000, 10)
        self.height = self.spin(size[1], 100, 10000, 10)
        box = Gtk.Box(spacing=6)
        box.add(self.width)
        box.add(Gtk.Label(label="×"))
        box.add(self.height)
        box.add(Gtk.Label(label="px"))
        self.resize = self.check("Redimensionar la ventana a", "window_resize",
                                 box)
        self.place = Gtk.ComboBoxText()
        for key, text in (("keep", "Donde esté"),
                          ("center", "Centrada en su monitor"),
                          ("fixed", "En la posición")):
            self.place.append(key, text)
        if not self.place.set_active_id(cfg["window_place"]):
            self.place.set_active_id("keep")
        self.add("Colocar la ventana", self.place)
        self.pos_x = self.spin(cfg.getint("window_x", 50), 0, 20000, 10)
        self.pos_y = self.spin(cfg.getint("window_y", 200), 0, 20000, 10)
        pos = Gtk.Box(spacing=6)
        for widget in (Gtk.Label(label="x"), self.pos_x,
                       Gtk.Label(label="y"), self.pos_y):
            pos.add(widget)
        self.add("", pos)
        pos.set_sensitive(self.place.get_active_id() == "fixed")
        self.place.connect("changed", lambda c: pos.set_sensitive(
            c.get_active_id() == "fixed"))
        self.margin = self.spin(cfg.getint("window_margin", 40), 0, 1000, 5)
        self.add("Margen alrededor (px)", self.margin)
        rgba = Gdk.RGBA()
        if not rgba.parse(cfg["window_background"]):
            rgba.parse("#ffffff")
        self.color = Gtk.ColorButton.new_with_rgba(rgba)
        self.backdrop = self.check("Fondo liso detrás de la ventana",
                                   "window_backdrop", self.color)
        if wayland:
            for child in self.grid.get_children():
                if self.grid.child_get_property(child, "top-attach") >= first:
                    child.set_sensitive(False)
                    child.set_tooltip_text(NO_WAYLAND)

        self.connect("response", self.on_response)
        self.show_all()

    def section(self, title):
        label = Gtk.Label(xalign=0, margin_top=12 if self.row else 0)
        label.set_markup(f"<b>{GLib.markup_escape_text(title)}</b>")
        self.grid.attach(label, 0, self.row, 2, 1)
        self.row += 1

    def note(self, text):
        """Dim explanation, under the option it refers to."""
        label = Gtk.Label(xalign=0, margin_start=36, wrap=True,
                          max_width_chars=50)
        label.set_markup(f"<small>{GLib.markup_escape_text(text)}</small>")
        label.get_style_context().add_class("dim-label")
        self.grid.attach(label, 0, self.row, 2, 1)
        self.row += 1

    def add(self, text, widget):
        label = Gtk.Label(label=text, xalign=0, margin_start=12)
        self.grid.attach(label, 0, self.row, 1, 1)
        self.grid.attach(widget, 1, self.row, 1, 1)
        self.row += 1

    def check(self, text, key, extra=None):
        """Check button for boolean `key`; `extra` goes beside it and is
        only sensitive while it is active."""
        button = Gtk.CheckButton(label=text, margin_start=12)
        button.set_active(self.cfg.getboolean(key, False))
        self.grid.attach(button, 0, self.row, 1 if extra else 2, 1)
        if extra:
            self.grid.attach(extra, 1, self.row, 1, 1)
            extra.set_sensitive(button.get_active())
            button.connect("toggled",
                           lambda b: extra.set_sensitive(b.get_active()))
        self.row += 1
        return button

    @staticmethod
    def spin(value, low, high, step):
        spin = Gtk.SpinButton.new_with_range(low, high, step)
        spin.set_value(value)
        return spin

    def on_response(self, _dialog, response):
        if response == Gtk.ResponseType.OK:
            yes = lambda b: "yes" if b.get_active() else "no"  # noqa: E731
            c = self.color.get_rgba()
            self.cfg["save_dir"] = self.save_dir.get_filename() \
                or self.cfg["save_dir"]
            self.cfg["filename"] = self.filename.get_text().strip() \
                or config_spec()["filename"][0]
            self.cfg["notify"] = yes(self.notify)
            self.cfg["sound"] = yes(self.sound)
            self.cfg["flash"] = yes(self.flash)
            middle = self.middle_click.get_active_id() or "last"
            if middle != self.middle_click_shown:   # keep "window" in Wayland
                self.cfg["middle_click"] = middle
            self.cfg["capture_delay"] = str(
                self.capture_delay.get_value_as_int())
            self.cfg["pointer"] = yes(self.pointer)
            self.cfg["rounded"] = yes(self.rounded)
            self.cfg["corner_radius"] = str(self.radius.get_value_as_int())
            self.cfg["shadow"] = yes(self.shadow)
            self.cfg["window_place"] = self.place.get_active_id() or "keep"
            self.cfg["window_x"] = str(self.pos_x.get_value_as_int())
            self.cfg["window_y"] = str(self.pos_y.get_value_as_int())
            self.cfg["window_resize"] = yes(self.resize)
            self.cfg["window_size"] = (f"{self.width.get_value_as_int()}x"
                                       f"{self.height.get_value_as_int()}")
            self.cfg["window_margin"] = str(self.margin.get_value_as_int())
            self.cfg["window_backdrop"] = yes(self.backdrop)
            self.cfg["window_background"] = "#{:02x}{:02x}{:02x}".format(
                *(round(v * 255) for v in (c.red, c.green, c.blue)))
            try:
                save_config(self.cfg)
            except OSError as e:
                print(f"xot: no se pudo guardar {CONFIG_FILE}: {e}",
                      file=sys.stderr)
            if self.autostart.get_active() != autostart_enabled():
                try:
                    set_autostart(self.autostart.get_active())
                except (OSError, GLib.Error) as e:
                    print(f"xot: no se pudo cambiar el arranque automático: "
                          f"{e}", file=sys.stderr)
            self.on_saved()
        self.destroy()


# ---------------------------------------------------------------- tray

class Tray:
    """Tray icon. Same behaviour on every desktop (it is what AppIndicator,
    used by GNOME, allows): left click opens the menu, middle click calls
    on_middle(popup_menu), where popup_menu() opens the menu, or is None
    if the backend cannot do it (AppIndicator). The mouse wheel calls
    on_scroll(+1) upwards and on_scroll(-1) downwards.

    Backends: XApp.StatusIcon (Cinnamon), AppIndicator (GNOME with the
    AppIndicator extension) and Gtk.StatusIcon (X11 fallback)."""


    def __init__(self, on_middle, menu, on_scroll, middle):
        self.on_middle = on_middle
        self.middle = middle        # key of MIDDLE_CLICK
        self.item = None            # AppIndicator: entry for the middle click
        self.on_scroll = on_scroll
        self.menu = menu
        self.press = None       # XApp: where the icon was last pressed
        self.impl = None
        for setup in (self._xapp, self._appindicator, self._gtk):
            try:
                if setup():
                    self.set_middle(middle)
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
        icon.set_primary_menu(self.menu)
        icon.set_secondary_menu(self.menu)
        icon.connect("button-press-event", self._xapp_press)
        icon.connect("activate", self._xapp_activate)
        icon.connect("scroll-event", lambda _i, _amount, direction, _t:
                     self._scroll(direction == XApp.ScrollDirection.UP,
                                  direction == XApp.ScrollDirection.DOWN))
        icon.set_visible(True)
        self.impl = icon
        return True

    def _xapp_press(self, _icon, x, y, _button, _time, panel_position):
        self.press = (x, y, panel_position)

    def _xapp_activate(self, icon, button, time):
        if button != 2:
            return
        x, y, position = self.press or (0, 0, Gtk.PositionType.BOTTOM)
        self.on_middle(lambda: icon.popup_menu(self.menu, x, y, button, time,
                                               position))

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
        # the middle click can only activate an item of the menu
        item = self.item = Gtk.MenuItem()
        item.connect("activate", lambda *_: self.on_middle(None))
        item.show()
        self.menu.prepend(item)
        ind.set_menu(self.menu)
        ind.set_secondary_activate_target(item)
        ind.connect("scroll-event", lambda _i, _delta, direction:
                    self._scroll(direction == Gdk.ScrollDirection.UP,
                                 direction == Gdk.ScrollDirection.DOWN))
        self.impl = ind
        return True

    def _gtk(self):
        if is_wayland_session():
            return False
        ref = icon_ref()
        icon = Gtk.StatusIcon.new_from_file(ref) if "/" in ref \
            else Gtk.StatusIcon.new_from_icon_name(ref)

        def popup(i, button, time):
            self.menu.popup(None, None, Gtk.StatusIcon.position_menu,
                            i, button, time)

        def press(i, ev):
            if ev.button == 2:
                self.on_middle(lambda: popup(i, ev.button, ev.time))
                return True
            return False

        icon.connect("activate", lambda i: popup(
            i, 1, Gtk.get_current_event_time()))
        icon.connect("popup-menu", popup)
        icon.connect("button-press-event", press)
        icon.connect("scroll-event", lambda _i, ev: self._scroll(
            ev.direction == Gdk.ScrollDirection.UP
            or ev.direction == Gdk.ScrollDirection.SMOOTH and ev.delta_y < 0,
            ev.direction == Gdk.ScrollDirection.DOWN
            or ev.direction == Gdk.ScrollDirection.SMOOTH and ev.delta_y > 0))
        self.impl = icon
        return True

    def set_middle(self, middle):
        """Describe what the middle click does (middle_click setting)."""
        self.middle = middle
        _text, tip, label = MIDDLE_CLICK[middle]
        if self.item:
            self.item.set_label(label)
        else:
            self.impl.set_tooltip_text(
                f"xot: clic central {tip}; la rueda cambia el retardo")

    def _scroll(self, up, down):
        if up or down:
            self.on_scroll(1 if up else -1)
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
        self.window_capture = None
        self.start_actions = []
        self.sound = None
        self.preferences = None
        self.delay_indicator = None
        self.pending_action = None      # kind of the capture in progress
        self.last_action = None         # kind of the last one, this session
        for long, short, action, text in CLI_ACTIONS:
            self.add_main_option(long, ord(short), GLib.OptionFlags.NONE,
                                 GLib.OptionArg.NONE, text, None)

    def do_handle_local_options(self, options):
        actions = [action for long, _s, action, _t in CLI_ACTIONS
                   if options.contains(long)]
        if not actions:
            return -1
        try:
            self.register(None)
        except GLib.Error as e:
            print(f"xot: {e.message}", file=sys.stderr)
            return 1
        if self.get_is_remote():
            # already running: ask that instance and leave
            for action in actions:
                self.activate_action(action, None)
            self.get_dbus_connection().flush_sync(None)
            return 0
        self.start_actions = actions
        return -1

    def do_startup(self):
        Gtk.Application.do_startup(self)
        self.cfg = load_config()
        self.apply_config()
        for name, cb in (("capture-window", self.start_window_capture),
                         ("repeat-region", self.start_repeat),
                         ("preferences", self.show_preferences)):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda *_, cb=cb: cb())
            self.add_action(action)
        self.tray = Tray(self.middle_click, self.build_menu(),
                         self.change_delay, middle_click_action(self.cfg))
        self.hold()

    def do_activate(self):
        # first activation just shows the tray icon; later ones (running
        # the program again) start a capture
        if self.activated:
            self.start_capture()
        else:
            for action in self.start_actions:
                self.activate_action(action, None)
        self.activated = True

    def apply_config(self):
        """Set up what depends on the configuration (also after editing it
        in the preferences)."""
        if self.cfg.getboolean("notify", True) and not self.notify:
            try:
                gi.require_version("Notify", "0.7")
                from gi.repository import Notify
                Notify.init(APP_NAME)
                self.notify = Notify
            except (ValueError, ImportError):
                pass
        elif not self.cfg.getboolean("notify", True):
            self.notify = None
        if self.cfg.getboolean("sound", True):
            self.sound = self.sound or Sound()
        else:
            self.sound = None
        if self.tray and self.tray.impl:
            self.tray.set_middle(middle_click_action(self.cfg))

    def show_preferences(self):
        if self.preferences:
            self.preferences.present()
            return
        self.preferences = Preferences(self.cfg, self.apply_config)
        self.preferences.connect("destroy", self.preferences_closed)
        self.preferences.present()

    def preferences_closed(self, _w):
        self.preferences = None

    def build_menu(self):
        menu = Gtk.Menu()
        wayland = is_wayland_session()
        entries = [("Capturar región", lambda *_: self.start_capture()),
                   ("Repetir la última región",
                    lambda *_: self.start_repeat()),
                   ("Capturar ventana (solo X11)" if wayland
                    else "Capturar ventana",
                    lambda *_: self.start_window_capture())]
        entries += [
            ("Abrir carpeta de capturas", lambda *_: self.open_dir()),
            ("Preferencias…", lambda *_: self.show_preferences()),
            (None, None),
            ("Salir", lambda *_: self.quit()),
        ]
        for label, cb in entries:
            item = Gtk.SeparatorMenuItem() if label is None \
                else Gtk.MenuItem(label=label)
            if cb:
                item.connect("activate", cb)
            if wayland and cb and label.startswith("Capturar ventana"):
                item.set_sensitive(False)
                item.set_tooltip_text(NO_WAYLAND)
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
        """Open the captures folder with the last capture selected, or
        bring to the front the file manager window already showing it."""
        latest = self.latest_capture()
        if raise_folder_window(self.save_dir()):
            return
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

    def change_delay(self, step):
        """Raise or lower capture_delay by step seconds (mouse wheel over
        the tray icon), save it and show the new value."""
        seconds = min(max(self.cfg.getint("capture_delay", 0) + step, 0),
                      MAX_CAPTURE_DELAY)
        self.cfg["capture_delay"] = str(seconds)
        save_config(self.cfg)
        if self.preferences:
            self.preferences.capture_delay.set_value(seconds)
        if self.delay_indicator and self.delay_indicator.timer:
            self.delay_indicator.set_seconds(seconds)
        else:
            self.delay_indicator = DelayIndicator(seconds)

    def after_delay(self, then):
        """Run then() once the tray menu is gone (delay_ms) and after the
        countdown of capture_delay, if any."""
        def go():
            seconds = self.cfg.getint("capture_delay", 0)
            if seconds > 0:
                Countdown(seconds, then)
            else:
                then()
            return False
        GLib.timeout_add(self.cfg.getint("delay_ms", 250), go)

    def grab_screen(self, then):
        """Grab the whole screen and call then(pixbuf or None, error)."""
        if is_wayland_session():
            grab_portal(then)
        else:
            shot = grab_x11(self.cfg.getboolean("pointer", False))
            then(shot, None if shot else "error de X11")

    def middle_click(self, popup_menu):
        """Middle click on the tray icon, as middle_click says: capture a
        region or a window, or repeat the last kind of capture made in this
        session; with none yet, open the menu (or capture a region)."""
        starts = {"region": self.start_capture,
                  "window": self.start_window_capture,
                  "repeat": self.start_repeat}
        action = middle_click_action(self.cfg)
        start = starts.get(self.last_action if action == "last" else action)
        if start:
            start()
        elif popup_menu:
            popup_menu()
        else:
            self.start_capture()

    def start_capture(self):
        if self.busy:
            return
        self.busy = True
        self.pending_action = "region"
        self.after_delay(lambda: self.grab_screen(self.show_selector))

    def start_repeat(self):
        """Capture again the last region, without selecting it."""
        if self.busy:
            return
        region = self.last_region()
        if region is None:
            self.message("Aún no hay ninguna región que repetir")
            return
        self.busy = True
        self.pending_action = "repeat"
        self.after_delay(lambda: self.grab_screen(
            lambda shot, error: self.repeat_grabbed(region, shot, error)))

    def repeat_grabbed(self, region, shot, error):
        if shot is None:
            self.busy = False
            if error:
                self.message("No se pudo capturar la pantalla", error)
            return
        _monitors, W, H = desktop_layout()
        region.clamp(W, H)
        if self.shutter_region(region):
            flash_screen()
        self.capture_done(crop(shot, region, shot.get_width() / W))

    def last_region(self):
        try:
            x, y, w, h = (round(float(v)) for v in
                          LAST_REGION_FILE.read_text().split())
        except (OSError, ValueError):
            return None
        r = Rect(x, y, w, h)
        return None if r.empty else r

    def save_last_region(self, r):
        try:
            LAST_REGION_FILE.parent.mkdir(parents=True, exist_ok=True)
            LAST_REGION_FILE.write_text(
                " ".join(str(round(v)) for v in (r.x, r.y, r.w, r.h)) + "\n")
        except OSError as e:
            print(f"xot: no se pudo guardar la región: {e}", file=sys.stderr)

    def start_window_capture(self):
        if self.busy:
            return
        if is_wayland_session():
            self.message("La captura de ventana no está disponible en "
                         "Wayland")
            return
        self.busy = True
        self.pending_action = "window"
        # the countdown, if any, comes after picking (and placing) it
        GLib.timeout_add(self.cfg.getint("delay_ms", 250),
                         lambda: WindowPicker(self.window_picked) and False)

    def window_picked(self, xid, error):
        if xid is None:
            self.window_done(None, error)
            return
        size = None
        if self.cfg.getboolean("window_resize", False):
            size = parse_size(self.cfg["window_size"])
            if not size:
                print(f"xot: window_size no válido: {self.cfg['window_size']!r}",
                      file=sys.stderr)
        rgba = None
        if self.cfg.getboolean("window_backdrop", True):
            rgba = Gdk.RGBA()
            if not rgba.parse(self.cfg["window_background"]):
                rgba.parse("#ffffff")
        place = self.cfg["window_place"]
        if place == "fixed":
            place = (self.cfg.getint("window_x", 50),
                     self.cfg.getint("window_y", 200))
        elif place != "center":
            place = "keep"
        self.window_capture = WindowCapture(
            xid, size, self.cfg.getint("window_margin", 40), rgba,
            self.window_done, self.shutter, place=place,
            delay=self.cfg.getint("capture_delay", 0),
            pointer=self.cfg.getboolean("pointer", False))

    def window_done(self, pixbuf, error):
        self.window_capture = None
        if pixbuf is None:
            self.busy = False
            if error:
                self.message("No se pudo capturar la ventana", error)
            return
        self.capture_done(pixbuf)

    def show_selector(self, shot, error):
        if shot is None:
            self.busy = False
            if error:
                self.message("No se pudo capturar la pantalla", error)
            return

        monitors, W, H = desktop_layout()
        self.selector = Selector(shot, W, H, self.capture_done,
                                 self.shutter_region)
        if "WaylandDisplay" in type(Gdk.Display.get_default()).__name__:
            windows = [OverlayWindow(self.selector, geom, monitor=i)
                       for i, geom in monitors]
        else:
            windows = [OverlayWindow(self.selector, Rect(0, 0, W, H))]
        self.selector.windows = windows
        for w in windows:
            w.show_all()
            w.present()

    def shutter_region(self, region):
        """The moment of a region capture: remember the region and play the
        sound; the caller draws the flash over the whole screen if this
        returns True."""
        self.save_last_region(region)
        if self.sound:
            self.sound.play()
        return self.cfg.getboolean("flash", True)

    def shutter(self, rect, scale):
        """The moment of the capture: play the sound and ask the desktop for
        its flash. False if the caller has to draw the flash itself."""
        if self.sound:
            self.sound.play()
        if not self.cfg.getboolean("flash", True):
            return True
        return desktop_flash(rect, scale)

    def capture_done(self, pixbuf):
        self.busy = False
        self.selector = None
        if pixbuf is None:
            return
        if self.pending_action:
            self.last_action = self.pending_action
        pixbuf = decorate(
            pixbuf,
            self.cfg.getint("corner_radius", 10)
            if self.cfg.getboolean("rounded", False) else 0,
            self.cfg.getboolean("shadow", False))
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


# command line option -> action run in the (possibly already running) app
CLI_ACTIONS = (
    ("window", "w", "capture-window",
     "Capturar una ventana sobre un fondo liso (X11)"),
    ("repeat", "r", "repeat-region", "Capturar otra vez la última región"),
    ("preferences", "p", "preferences", "Abrir las preferencias"),
)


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
