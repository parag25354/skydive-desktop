"""Only read properties. No CreateSession, Start, screenshots or device events."""
from importlib.util import find_spec
import os
import platform
import shutil


BUS = "org.freedesktop.portal.Desktop"
PATH = "/org/freedesktop/portal/desktop"
SC = "org.freedesktop.portal.ScreenCast"
RD = "org.freedesktop.portal.RemoteDesktop"
PACKAGES = {
    "fedora": "dnf install python3-pyside6 python3-gobject python3-pillow pipewire-gstreamer python3-gstreamer1 gstreamer1-plugins-base gstreamer1-plugins-good xdg-desktop-portal",
    "arch": "pacman -S pyside6 python-gobject python-pillow gst-plugin-pipewire gst-python gst-plugins-base gst-plugins-good xdg-desktop-portal",
    "debian": "apt install python3-pyside6.qtwidgets python3-gi python3-gst-1.0 python3-pil gir1.2-gst-plugins-base-1.0 gstreamer1.0-pipewire gstreamer1.0-plugins-good xdg-desktop-portal",
    "opensuse": "zypper install python3-pyside6 python3-gobject python3-Pillow pipewire-spa-plugins-0_2 gstreamer-plugins-good xdg-desktop-portal",
}


def session(env):
    if env.get("WAYLAND_DISPLAY") or env.get("XDG_SESSION_TYPE") == "wayland":
        return "wayland"
    if env.get("DISPLAY") and env.get("XDG_SESSION_TYPE", "x11") == "x11":
        return "x11"
    return "unknown"


def portal_properties(activate=False):
    from gi.repository import Gio, GLib
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    result = {}
    for interface in (SC, RD):
        try:
            result[interface] = bus.call_sync(
                BUS, PATH, "org.freedesktop.DBus.Properties", "GetAll",
                GLib.Variant("(s)", (interface,)), None,
                Gio.DBusCallFlags.NONE if activate else Gio.DBusCallFlags.NO_AUTO_START, 1600, None).unpack()[0]
        except GLib.Error:
            result[interface] = {}
    return result


def diagnose(env=None, probe=portal_properties, distro=None):
    env = os.environ if env is None else env
    if not distro:
        try:
            distro = platform.freedesktop_os_release().get("ID", "")
        except OSError:
            distro = "other"
    distro = distro if distro in ("fedora", "arch", "ubuntu", "debian", "linuxmint",
                                  "opensuse-tumbleweed", "opensuse-leap") else "other"
    family = {"ubuntu": "debian", "linuxmint": "debian"}.get(distro, distro.split("-")[0])
    desktop = next((d for d in ("KDE", "GNOME", "XFCE", "Cinnamon", "sway", "Hyprland")
                    if d.lower() in env.get("XDG_CURRENT_DESKTOP", "").lower().split(":")), "other")
    mode = session(env)
    try:
        properties = probe() if mode == "wayland" else {}
    except Exception:
        properties = {}
    sc, rd = properties.get(SC, {}), properties.get(RD, {})
    devices = rd.get("AvailableDeviceTypes", 0)
    stream = bool(sc.get("AvailableSourceTypes", 0) & 1)
    cursor = bool(sc.get("AvailableCursorModes", 0) & 2)
    try:
        from .stream import plugins
        gst = plugins()
    except Exception:
        gst = False
    names = {"KDE": "org.kde.KWin", "GNOME": "org.gnome.Mutter.DisplayConfig"}
    compositor = "unknown"
    if mode == "wayland" and desktop in names:
        try:
            from gi.repository import Gio, GLib
            bus = Gio.bus_get_sync(Gio.BusType.SESSION)
            if bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus",
                             "org.freedesktop.DBus", "NameHasOwner",
                             GLib.Variant("(s)", (names[desktop],)), None, 0, 1000, None).unpack()[0]:
                compositor = {"KDE": "KWin", "GNOME": "Mutter"}[desktop]
        except Exception:
            pass
    elif mode == "wayland":
        if env.get("SWAYSOCK"):
            compositor = "Sway (hint)"
        elif env.get("HYPRLAND_INSTANCE_SIGNATURE"):
            compositor = "Hyprland (hint)"
    backend = "portal" if mode == "wayland" else "x11" if mode == "x11" else "none"
    report = dict(distro=distro, desktop=desktop, session=mode, compositor=compositor,
                  xwayland_possible=bool(mode == "wayland" and env.get("DISPLAY")),
                  backend=backend, qt=find_spec("PySide6") is not None, pipewire_plugin=gst,
                  pillow=find_spec("PIL") is not None, screen_cast=sc.get("version", 0),
                  remote_desktop=rd.get("version", 0), monitor=stream, embedded_cursor=cursor,
                  pointer_offered=bool(devices & 2), keyboard_offered=bool(devices & 1),
                  permission="unknown until Connect", controller=find_spec("computer_controller") is not None)
    if mode == "wayland":
        report["next"] = ("Choose Connect and approve one monitor." if stream and gst and report["pillow"]
                          else "Check the desktop portal, PipeWire and Python dependencies.")
        if not devices:
            report["next"] += " Capture only. Remote input is unavailable."
    elif mode == "x11":
        report["next"] = "Use NOCA’s native X11 adapter. Use Test for a private Xvfb run."
    else:
        report["next"] = "Open a terminal in your graphical session."
    report["install"] = PACKAGES.get(family, "See docs/INSTALL.md")
    report["test_requirements"] = ("Controller import available" if report["controller"] else
                                   "Set up the NOCA controller from the installation guide")
    for name in ("docker", "cosign", "noca", "Xvfb"):
        report[name] = bool(shutil.which(name))
    if mode == "x11" and env is os.environ:
        try:
            from Xlib.display import Display
            connection = Display()
            try:
                report["xtest"] = bool(connection.has_extension("XTEST"))
                report["xfixes"] = bool(connection.has_extension("XFIXES"))
                report["randr"] = bool(connection.has_extension("RANDR"))
            finally:
                connection.close()
        except Exception:
            report["x11_probe"] = "Install python-xlib or check display access"
    if mode == "wayland" and family in PACKAGES:
        if desktop == "KDE":
            report["install"] += " xdg-desktop-portal-kde"
        elif desktop == "GNOME":
            report["install"] += " xdg-desktop-portal-gnome"
    report["portal_backend"] = {"KDE": "xdg-desktop-portal-kde",
                                "GNOME": "xdg-desktop-portal-gnome",
                                "XFCE": "xdg-desktop-portal-gtk",
                                "Cinnamon": "xdg-desktop-portal-xapp"}.get(desktop, "Check your compositor")
    report["cosign"] = report["cosign"] or any(
        os.access(p, os.X_OK) for p in ("/usr/bin/cosign", "/usr/local/bin/cosign"))
    return report
