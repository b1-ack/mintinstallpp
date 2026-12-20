#!/usr/bin/python3

import os
import requests
import logging
import tempfile
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

from gi.repository import GObject, Gtk, GLib, Gio, Gdk, GdkPixbuf

SCREENSHOT_DIR = os.path.join(GLib.get_user_cache_dir(), "mintinstall", "screenshots")
FLATHUB_MEDIA_BASE_URL = "https://dl.flathub.org/media/"
DEBIAN_SCREENSHOTS_API_URL = "https://screenshots.debian.net/json/package/%s"
MAX_SCREENSHOTS = 4
FALLBACK_PACKAGE_ICON_PATH = "/usr/share/linuxmint/mintinstall/data/fallback-package-icon.svg"

ADDON_ICON_SIZE = 24
LIST_ICON_SIZE = 48
FEATURED_ICON_SIZE = 48
DETAILS_ICON_SIZE = 64
SCREENSHOT_HEIGHT = 351
SCREENSHOT_WIDTH = 624

MAX_THREADS = 2

threadpool = ThreadPoolExecutor(max_workers=MAX_THREADS, thread_name_prefix="mintinstall-images")
icon_surface_cache = OrderedDict()
MAX_CACHED_ICONS = 256
scale_widget = None

def clear_cache():
    icon_surface_cache.clear()

def set_scale_widget(widget):
    global scale_widget
    scale_widget = widget
    scale_widget.connect("notify::scale-factor", lambda *args: clear_cache())

# Images are usually created before being added to a window, when their own scale factor
# falls back to monitor 0's. Prefer the main window's, which reflects where they'll be shown.
def get_scale_factor(widget=None):
    source = scale_widget or widget
    return source.get_scale_factor() if source else 1

def key(string, size, scale):
    return f"{string}_{size}@{scale}"

def get_icon(string, size):
    cache_key = key(string, size, get_scale_factor())
    surface = icon_surface_cache.get(cache_key)
    if surface is None:
        return AsyncImage(string, size, size, cache=True)
    icon_surface_cache.move_to_end(cache_key)
    return Gtk.Image.new_from_surface(surface)

def get_image_for_screenshot(string, width, height):
    return AsyncImage(string, width, height)

class AsyncImage(Gtk.Image):
    __gsignals__ = {
        'image-loaded': (GObject.SignalFlags.RUN_LAST, None, ()),
        'image-failed': (GObject.SignalFlags.RUN_LAST, None, ())
    }

    def __init__(self, icon_string=None, width=DETAILS_ICON_SIZE, height=DETAILS_ICON_SIZE, cache=False):
        super(AsyncImage, self).__init__()
        self.icon_string = icon_string
        self.req_width = width
        self.req_height = height

        self.cancellable = None
        self.cached = cache

        self.connect("destroy", self.on_destroyed)

        if icon_string:
            self.set_icon_string(icon_string, width, height)

    def on_destroyed(self, widget, data=None):
        if self.cancellable:
            self.cancellable.cancel()

    def set_icon_string(self, icon_string, width=DETAILS_ICON_SIZE, height=DETAILS_ICON_SIZE):
        if self.cancellable:
            self.cancellable.cancel()
        self.cancellable = None
        self.icon_string = icon_string
        self.clear()
        self.set_size_request(width, height)
        scale = get_scale_factor(self)
        remote = icon_string.startswith(("http://", "https://"))
        if (not remote and not os.path.isabs(icon_string) and
                not Gtk.IconTheme.get_default().has_icon(icon_string)):
            icon_string = FALLBACK_PACKAGE_ICON_PATH
        if remote or os.path.isabs(icon_string):
            self.cancellable = Gio.Cancellable()
            threadpool.submit(self._load, icon_string, width, height, scale, self.cancellable, remote)
        else:
            self.set_from_icon_name(icon_string, Gtk.IconSize.DIALOG)
            self.set_pixel_size(height)
            self.emit("image-loaded")

    def _load(self, source, width, height, scale, cancellable, remote):
        if cancellable.is_cancelled():
            return
        try:
            if remote:
                with requests.get(source, stream=True, timeout=5) as response:
                    response.raise_for_status()
                    data = bytearray()
                    for chunk in response.iter_content(chunk_size=16384):
                        if cancellable.is_cancelled():
                            return
                        data.extend(chunk)
                    stream = Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(bytes(data)))
            else:
                stream = Gio.File.new_for_path(source).read(cancellable)
            try:
                pixbuf = GdkPixbuf.Pixbuf.new_from_stream_at_scale(
                    stream, width * scale if width > 0 else -1,
                    height * scale if height > 0 else -1, True, cancellable)
            finally:
                stream.close(None)
        except (GLib.Error, requests.RequestException):
            pixbuf = None
        if not cancellable.is_cancelled():
            GLib.idle_add(self._display, pixbuf, source, height, scale, cancellable)

    def _display(self, pixbuf, source, height, scale, cancellable):
        if cancellable is not self.cancellable or cancellable.is_cancelled():
            return
        if pixbuf is None:
            self.set_from_icon_name("image-missing", Gtk.IconSize.DIALOG)
            self.emit("image-failed")
            return

        surface = Gdk.cairo_surface_create_from_pixbuf(pixbuf, scale, None)
        if self.cached:
            cache_key = key(source, height, scale)
            icon_surface_cache[cache_key] = surface
            icon_surface_cache.move_to_end(cache_key)
            if len(icon_surface_cache) > MAX_CACHED_ICONS:
                icon_surface_cache.popitem(last=False)
        self.set_from_surface(surface)
        self.set_size_request(pixbuf.get_width() // scale, pixbuf.get_height() // scale)
        self.emit("image-loaded")

class ScreenshotDownloader():
    def __init__(self, application, pkginfo, scale):
        self.application = application
        self.pkginfo = pkginfo
        self.scale_factor = scale

    def start(self):
        threadpool.submit(self._download_screenshots_thread)

    def is_current(self):
        return (self.application.screenshot_downloader is self and
                self.application.current_pkginfo == self.pkginfo)

    def prefix_media_base_url(self, url):
        if (not url.startswith("http")) and self.pkginfo.remote == "flathub":
            return FLATHUB_MEDIA_BASE_URL + url
        return url

    def _download_screenshots_thread(self):
        if not self.is_current():
            return
        name = self.pkginfo.name
        count = 0
        for index in range(1, MAX_SCREENSHOTS + 1):
            path = os.path.join(SCREENSHOT_DIR, f"{name}_{index}.png")
            if os.path.isfile(path):
                try:
                    GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 32, 32, True)
                except GLib.Error:
                    continue
                count += 1
                self.add_screenshot(path, count)
        if count:
            return

        try:
            for url, source in self.screenshot_urls():
                if not self.is_current() or count >= MAX_SCREENSHOTS:
                    break
                path = os.path.join(SCREENSHOT_DIR, f"{name}_{count + 1}.png")
                try:
                    self.save_to_file(url, source, path)
                except (OSError, GLib.Error, requests.RequestException) as error:
                    logging.debug("Could not load screenshot %s: %s", url, error)
                else:
                    count += 1
                    self.add_screenshot(path, count)
        except (AttributeError, GLib.Error, ValueError, requests.RequestException) as error:
            logging.debug("Could not find screenshots for %s: %s", name, error)

        if count == 0:
            self.add_screenshot(None, 0)

    def screenshot_urls(self):
        if self.pkginfo.pkg_hash.startswith("f"):
            for screenshot in self.application.installer.get_screenshots(self.pkginfo) or ():
                image = screenshot.get_image(624, 351, self.scale_factor)
                source = screenshot.get_source_image()
                if image or source:
                    source_url = self.prefix_media_base_url(source.url) if source else None
                    yield self.prefix_media_base_url(image.url) if image else source_url, source_url
            return

        name = self.pkginfo.name
        for host in ("https://mi.b1ack.net/img", "https://community.linuxmint.com/img/screenshots"):
            yield f"{host}/{name}.png", None
            if os.path.isfile(os.path.join(SCREENSHOT_DIR, f"{name}_1.png")):
                break
        if self.is_current():
            response = requests.get(DEBIAN_SCREENSHOTS_API_URL % name, timeout=5)
            response.raise_for_status()
            for image in response.json().get("screenshots", []):
                if image.get("screenshot_image_url"):
                    yield image["screenshot_image_url"], None

    def save_to_file(self, url, source_url, path):
        try:
            self.download_file(url, path)
        except (GLib.Error, requests.RequestException):
            if not source_url or source_url == url or not self.is_current():
                raise
            self.download_file(source_url, path)

        file = Gio.File.new_for_path(path)
        info = Gio.FileInfo.new()
        info.set_attribute_string("metadata::mintinstall-screenshot-source-url", source_url or path)
        try:
            file.set_attributes_from_info(info, Gio.FileQueryInfoFlags.NONE, None)
        except GLib.Error as error:
            logging.debug("Could not save screenshot source for %s: %s", path, error.message)

    def download_file(self, url, path):
        os.makedirs(SCREENSHOT_DIR, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=SCREENSHOT_DIR, delete=False) as target:
            try:
                with requests.get(url, stream=True, timeout=5) as response:
                    response.raise_for_status()
                    for chunk in response.iter_content(chunk_size=16384):
                        if not self.is_current():
                            raise OSError("Screenshot request was superseded")
                        target.write(chunk)
                target.flush()
                GdkPixbuf.Pixbuf.new_from_file_at_scale(target.name, 32, 32, True)
                os.replace(target.name, path)
            finally:
                if os.path.exists(target.name):
                    os.unlink(target.name)

    def add_screenshot(self, path, num):
        def show():
            if self.is_current():
                self.application.add_screenshot(self.pkginfo, path, num)

        GLib.idle_add(show)
