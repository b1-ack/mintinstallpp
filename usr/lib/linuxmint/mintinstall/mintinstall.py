#!/usr/bin/python3
# encoding=utf-8
# -*- coding: UTF-8 -*-

import sys
import os
import gettext
import threading
import locale
import random
from datetime import datetime
import subprocess
import shutil
import tempfile
import platform
import time
import json
import re
import math
from pathlib import Path
import traceback
from operator import attrgetter
from heapq import nlargest

import gi
from gi.repository import GLib
GLib.set_prgname("mintinstall")

gi.require_version('Gtk', '3.0')
gi.require_version('XApp', '1.0')
from gi.repository import Gtk, Gdk, GdkPixbuf, GObject, Gio, XApp, Pango
import cairo

import xapp.os
from mintcommon.installer import installer
from mintcommon.installer import dialogs
import prefs
import apt_sources
import reviews
import housekeeping
import debfile
from operations import OperationQueue, apt_preview, changes_for
from apt_session import AuthorizationCancelled, DownloadCancelled
from package_catalog import CatalogInstaller, PackageIndex
from mintcommon.installer.pkgInfo import AptPkgInfo
import appstreamfile
from misc import print_timing, networking_available, get_os_name
import imaging
from screenshot_window import ScreenshotWindow


from math import pi
DEGREES = pi / 180


#Hardcoded mouse back button key for button-press-event
#May not work on all mice
MOUSE_BACK_BUTTON = 8

#How many milliseconds between banner slides
BANNER_TIMER = 500

# package type combobox columns
# index, label, icon-name, tooltip, pkginfo
PACKAGE_TYPE_COMBO_INDEX = 0
PACKAGE_TYPE_COMBO_LABEL = 1
PACKAGE_TYPE_COMBO_SUMMARY = 2
PACKAGE_TYPE_COMBO_ICON_NAME = 3
PACKAGE_TYPE_COMBO_PKGINFO = 4

# Don't let mintinstall run as root
if os.getuid() == 0:
    print("The software manager should not be run as root. Please run it in user mode.")
    sys.exit(1)

# i18n
APP = 'mintinstallpp'
LOCALE_DIR = "/usr/share/linuxmint/locale"
locale.bindtextdomain(APP, LOCALE_DIR)
gettext.bindtextdomain(APP, LOCALE_DIR)
gettext.textdomain(APP)
_ = gettext.gettext

import setproctitle
setproctitle.setproctitle("mintinstall")

Gtk.IconTheme.get_default().append_search_path("/usr/share/linuxmint/mintinstall")

# List of aliases
ALIASES = {}
ALIASES['spotify-client'] = "Spotify"
ALIASES['steam-installer'] = "Steam"
ALIASES['minecraft-launcher'] = "Minecraft"
ALIASES['virtualbox-qt'] = "Virtualbox " # Added a space to force alias
ALIASES['virtualbox'] = "Virtualbox (base)"
ALIASES['sublime-text'] = "Sublime"
ALIASES['mint-meta-codecs'] = _("Multimedia Codecs")
ALIASES['mint-meta-codecs-kde'] = _("Multimedia Codecs for KDE")
ALIASES['mint-meta-debian-codecs'] = _("Multimedia Codecs")
ALIASES['firefox'] = "Firefox"
ALIASES['vlc'] = "VLC"
ALIASES['mpv'] = "Mpv"
ALIASES['gimp'] = "Gimp"
ALIASES['gnome-maps'] = "GNOME Maps"
ALIASES['thunderbird'] = "Thunderbird"
ALIASES['pia-manager'] = "PIA Manager"
ALIASES['google-earth-pro-stable'] = "Google Earth"
ALIASES['whatsapp-desktop'] = "WhatsApp"
ALIASES['wine-installer'] = "Wine"

libdir = os.path.dirname(__file__) if os.path.exists(os.path.join(os.path.dirname(__file__), "apt_flatpak_match_data.info")) else "/usr/lib/linuxmint/mintinstall"

with open(os.path.join(libdir, "apt_flatpak_match_data.info")) as f:
    match_data = json.load(f)

FLATPAK_EQUIVS = match_data["apt_flatpak_matches"]
DEB_EQUIVS = dict((v, k) for k,v in FLATPAK_EQUIVS.items())

pkg_tile_ui = "/usr/share/linuxmint/mintinstall/mintinstall.gresource"
if os.path.exists(pkg_tile_ui):
    UI_RESOURCES = Gio.Resource.load(pkg_tile_ui)
    UI_RESOURCES._register()

def load_builder(filename):
    local_path = os.path.normpath(os.path.join(os.path.dirname(__file__), "../../../../resources", filename))
    if os.path.exists(local_path):
        return Gtk.Builder.new_from_file(local_path)
    return Gtk.Builder.new_from_resource("/com/linuxmint/mintinstall/" + filename)

def allocate_outgoing_page(stack, cr):
    # GTK 3 snapshots the outgoing page on the first draw of a transition.
    # A resize queued since the layout pass makes gtk_widget_draw reject it.
    # Reuse its last allocation, including margins, before GTK snapshots it.
    if stack.get_transition_running():
        current = stack.get_visible_child()
        for child in stack.get_children():
            if child != current and child.get_child_visible():
                child.size_allocate_with_baseline(*child.get_allocated_size())
    return False

KB = 1000
MB = KB * 1000

def get_size_for_display(size):
    if size == 0:
        return ""

    if size > (5 * MB):
        size = (size // MB) * MB
    elif size > KB:
        size = (size // KB) * KB

    formatted = GLib.format_size(size).replace(".0", "")
    return formatted

class NonScrollingComboBox(Gtk.ComboBox):
    def __init__(self, area):
        Gtk.ComboBox.__init__(self, cell_area=area, height_request=36)

    def do_scroll_event(self, event, data=None):
        # Skip Gtk.ComboBox's default handler.
        #
        # Connecting to a Gtk.ComboBox and stopping a scroll-event
        # prevents unintentional combobox changes, but also breaks
        # any scrollable parents when passing over the combobox.
        Gtk.Widget.do_scroll_event(self, event)

class HeadingMenuItem(Gtk.MenuItem):
    def __init__(self, *args, **kargs):
        Gtk.MenuItem.__init__(self, *args, **kargs)
        label = self.get_child()

        if (isinstance(label, Gtk.Label)):
            label.set_use_markup(True)
            label.set_markup("<b>%s</b>" % label.get_label())

    def do_button_press_event(self, event):
        return Gdk.EVENT_STOP

    def do_button_release_event(self, event):
        return Gdk.EVENT_STOP

    def do_key_press_event(self, event):
        return Gdk.EVENT_STOP

    def do_key_release_event(self, event):
        return Gdk.EVENT_STOP

    def do_enter_notify_event(self, event):
        return Gdk.EVENT_STOP

class FlatpakAddonRow(Gtk.ListBoxRow):
    def __init__(self, app, parent_pkginfo, addon_pkginfo, name_size_group, button_size_group):
        Gtk.ListBoxRow.__init__(self)
        self.box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4, margin_start=10, margin_end=10, margin_top=4, margin_bottom=4)
        self.add(self.box)

        self.app = app
        self.parent_pkginfo = parent_pkginfo
        self.addon_pkginfo = addon_pkginfo

        self.spinner = Gtk.Spinner(active=True, no_show_all=True, visible=True)
        self.box.pack_start(self.spinner, False, False, 0)

        self.action = Gtk.Button(label="",
                                 sensitive=False,
                                 image=self.spinner,
                                 always_show_image=True,
                                 valign=Gtk.Align.CENTER,
                                 no_show_all=True)
        self.action.set_size_request(100, -1)
        button_size_group.add_widget(self.action)
        self.action.connect("clicked", self.action_clicked)
        self.box.pack_end(self.action, False, False, 0)

        label_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.box.pack_start(label_box, False, False, 0)

        name = Gtk.Label(label="<b>%s</b>" % addon_pkginfo.get_display_name(), use_markup=True, xalign=0.0, selectable=True)
        name_size_group.add_widget(name)
        label_box.pack_start(name, False, False, 0)

        summary = Gtk.Label(label=addon_pkginfo.get_summary(), xalign=0.0, wrap=True, max_width_chars=60, selectable=True)
        label_box.pack_start(summary, False, False, 0)

        if not self.app.installer.pkginfo_is_installed(self.parent_pkginfo):
            self.action.hide()
            self.set_sensitive(False)
            return

        self.action.show()
        self.update_button()

    def update_button(self):
        if not self.app.installer.pkginfo_is_installed(self.addon_pkginfo):
            self.action.set_label(_("Add"))
            self.action.set_sensitive(True)
            self.action.get_style_context().add_class("suggested-action")
            self.action.get_style_context().remove_class("destructive-action")
            self.spinner.hide()
        else:
            self.action.set_label(_("Remove"))
            self.action.set_sensitive(True)
            self.action.get_style_context().add_class("destructive-action")
            self.action.get_style_context().remove_class("suggested-action")
            self.spinner.hide()

    def info_ready(self, task):
        if self.app.queue_task(task):
            self.action.set_label(_("Queued"))
            self.action.set_sensitive(False)
        else:
            self.update_button()

    def info_error(self, task):
        self.task = task

        self.spinner.hide()
        self.action.set_sensitive(False)
        self.action.set_label(_("Unavailable"))
        self.action.get_style_context().remove_class("suggested-action")
        self.action.get_style_context().remove_class("destructive-action")

    def action_clicked(self, widget):
        if self.app.operations.contains(self.addon_pkginfo.pkg_hash):
            return
        self.action.set_sensitive(False)
        self.app.installer.select_pkginfo(self.addon_pkginfo,
                                          self.info_ready, self.info_error,
                                          self.installer_finished, self.installer_progress,
                                          use_mainloop=True)

    def installer_finished(self, task):
        self.app.update_activity_widgets()
        self.update_button()

    def installer_progress(self, pkginfo, progress, estimating, status_text=None):
        self.spinner.show()

class SaneProgressBar(Gtk.DrawingArea):
    def __init__(self):
        super(Gtk.DrawingArea, self).__init__(width_request=-1,
                                              height_request=8,
                                              margin_top=1, #???  to align better with the stars and count
                                              hexpand=True,
                                              valign=Gtk.Align.CENTER,
                                              visible=True)
        self.connect("draw", self.draw_bar)
        self.fraction = 0

    def update_colors(self):
        context = self.get_style_context()

        ret, self.fill_color = context.lookup_color("fg_color")
        if not ret:
            self.fill_color = Gdk.RGBA()
            self.fill_color.parse("grey")
        ret, self.trough_color = context.lookup_color("bg_color")
        if not ret:
            self.trough_color = Gdk.RGBA()
            self.trough_color.parse("white")

        ret, self.border_color = context.lookup_color("borders_color")
        if not ret:
            self.border_color = Gdk.RGBA()
            self.border_color.parse("grey")

    def draw_bar(self, widget, cr):
        self.update_colors()

        allocation = self.get_allocation()

        cr.set_antialias(cairo.ANTIALIAS_SUBPIXEL)
        cr.save()
        cr.set_line_width(1)

        self.rounded_rect(cr, 1, 1, allocation.width - 2, allocation.height - 2)
        cr.clip()

        Gdk.cairo_set_source_rgba(cr, self.trough_color)
        self.rounded_rect(cr, 1, 1, allocation.width - 2, allocation.height - 2)
        cr.fill()

        Gdk.cairo_set_source_rgba(cr, self.fill_color)
        self.rounded_rect(cr, -20, 1, allocation.width * self.fraction + 20, allocation.height - 2)
        cr.fill()

        Gdk.cairo_set_source_rgba(cr, self.border_color)
        self.rounded_rect(cr, 1, 1, allocation.width - 2, allocation.height - 2)
        cr.stroke()

        cr.restore()

        return True

    def rounded_rect(self, cr, x, y, width, height):
        radius = 3
        cr.new_sub_path()
        cr.arc(x + radius, y + radius, radius, 180 * DEGREES, 270 * DEGREES)
        cr.arc(x + width - radius, y + radius, radius, -90 * DEGREES, 0 * DEGREES)
        cr.arc(x + width - radius, y + height - radius, radius, 0 * DEGREES, 90 * DEGREES)
        cr.arc(x + radius, y + height - radius, radius, 90 * DEGREES, 180 * DEGREES)
        cr.close_path()

    def set_fraction(self, fraction):
        self.fraction = fraction
        self.queue_draw()


class BannerTile(Gtk.FlowBoxChild):
    def __init__(self, pkginfo, installer, name, background, color, is_flatpak, app_json, on_clicked_action):
        super(Gtk.FlowBoxChild, self).__init__()

        self.pkginfo = pkginfo
        self.installer = installer
        self.is_flatpak = is_flatpak
        self.init_name = name
        self.background = background
        self.color = color

        self.image_uri = (f"/usr/share/linuxmint/mintinstall/featured/{name}.svg")

        css = """
#BannerTile {
    background: %(background)s;
    color: %(color)s;
    padding: 12px;
    border-radius: 5px;
}
#BannerTitle {
    color: %(color)s;
    font-weight: bold;
    font-size: 44px;
    padding-top: 8px;
}
#BannerSummary {
    color: %(color)s;
    font-weight: normal;
    font-size: 16px;
    padding-top: 4px;
}
#BannerFlatpakLabel {
    font-weight: normal;
    font-size: 12px;
}
""" % {'background':background, 'color':color}

        self.set_name("BannerTile")
        style_provider = Gtk.CssProvider()
        style_provider.load_from_data(str.encode(css))

        """ Have to reuse .add_provider(style_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION) for every widget because
        add_provider doesn't cascade to children, and can't set the whole screen context for multiple tiles
        without making them uniform """
        self.get_style_context().add_provider(style_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        label_name = Gtk.Label(xalign=0)
        label_name.set_label(pkginfo.get_display_name())
        label_name.set_name("BannerTitle")
        label_name.get_style_context().add_provider(style_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        label_summary = Gtk.Label(xalign=0)
        label_summary.set_label(pkginfo.get_summary())
        label_summary.set_name("BannerSummary")
        label_summary.get_style_context().add_provider(style_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        image = Gtk.Image.new_from_file(self.image_uri)

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, halign=Gtk.Align.START)
        vbox.get_style_context().add_provider(style_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        vbox.set_border_width(6)

        vbox.pack_start(label_name, False, False, 0)
        vbox.pack_start(label_summary, False, False, 0)

        if self.is_flatpak:
            box_flatpak = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            box_flatpak.get_style_context().add_provider(style_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            box_flatpak.pack_start(Gtk.Image.new_from_icon_name("mintinstall-package-flatpak-symbolic", Gtk.IconSize.MENU), False, False, 0)
            label_flatpak = Gtk.Label(label="Flathub")
            label_flatpak.set_name("BannerFlatpakLabel")
            label_flatpak.get_style_context().add_provider(style_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            box_flatpak.pack_start(label_flatpak, False, False, 0)
            vbox.pack_start(box_flatpak, False, False, 0)

        hbox = Gtk.Box(spacing=24)
        hbox.pack_start(image, False, False, 0)
        hbox.pack_start(vbox, True, True, 0)
        hbox.show_all()
        self.add(hbox)

        self.box = hbox

class PackageTile(Gtk.FlowBoxChild):
    def __init__(self, pkginfo, installer, show_package_type=False, review_info=None, upgradable=False):
        super(PackageTile, self).__init__()

        self.button = Gtk.Button();
        self.button.connect("clicked", self._activate_fb_child)
        self.button.set_can_focus(False)
        self.add(self.button)

        self.pkginfo = pkginfo
        self.installer = installer
        self.review_info = review_info
        self.show_package_type = show_package_type
        self.upgradable = upgradable

        self.pkg_category = ''
        if len(pkginfo.categories) > 0:
            if len(pkginfo.categories) == 1:
                self.pkg_category = pkginfo.categories[0]
            else:
                self.pkg_category = pkginfo.categories[1]


        self.builder = load_builder("package-tile.glade")

        self.overlay = self.builder.get_object("vertical_package_tile")
        self.button.add(self.overlay)

        self.icon_holder = self.builder.get_object("icon_holder")
        self.package_label = self.builder.get_object("package_label")
        self.package_summary = self.builder.get_object("package_summary")
        self.package_type_box = self.builder.get_object("package_type_box")
        self.package_type_emblem = self.builder.get_object("package_type_emblem")
        self.package_type_name = self.builder.get_object("package_type_name")
        self.installed_mark = self.builder.get_object("installed_mark")
        self.update_mark = self.builder.get_object("update_mark")
        self.verified_mark = self.builder.get_object("verified_mark")
        self.icon = None

        self.repopulate_tile()

    def repopulate_tile(self):
        if self.icon is not None:
            self.icon.destroy()

        icon_string = self.pkginfo.get_icon(imaging.FEATURED_ICON_SIZE)
        if not icon_string:
            icon_string = imaging.FALLBACK_PACKAGE_ICON_PATH
        self.icon = imaging.get_icon(icon_string, imaging.FEATURED_ICON_SIZE)
        self.icon_holder.add(self.icon)

        display_name = self.pkginfo.get_display_name()
        self.package_label.set_label(display_name)

        summary = self.pkginfo.get_summary()
        self.package_summary.set_label(summary)

        if self.show_package_type:
            if self.pkginfo.pkg_hash.startswith("f"):

                remote_info = None

                try:
                    remote_info = self.installer.get_remote_info_for_name(self.pkginfo.remote)
                    if remote_info:
                        self.package_type_name.set_label(remote_info.title)
                except:
                    pass

                if remote_info is None:
                    self.package_type_name.set_label(self.pkginfo.remote.capitalize())

                self.package_type_emblem.set_from_icon_name("mintinstall-package-flatpak-symbolic", Gtk.IconSize.MENU)
                self.package_type_box.show()
                self.package_type_box.set_tooltip_text(_("This package is a Flatpak"))
            else:
                self.package_type_name.hide()
                self.package_type_emblem.hide()

        if self.pkginfo.verified:
            self.builder.get_object("review_info_box").show()
            if self.review_info:
                self.fill_rating_widget(self.review_info)
        else:
            self.builder.get_object("unsafe_box").show()

        self.show_all()
        self.refresh_state()

    def _activate_fb_child(self, widget):
        self.activate()

    def refresh_state(self):
        self.installed = self.installer.pkginfo_is_installed(self.pkginfo)

        if self.installed:
            self.installed_mark.set_from_icon_name("mintinstall-installed", Gtk.IconSize.MENU)
        else:
            self.installed_mark.clear()

        if self.upgradable:
            self.update_mark.set_tooltip_text(_("Update available"))
            self.update_mark.show()
        else:
            self.update_mark.hide()

    def fill_rating_widget(self, review_info):
        rating = str(review_info.avg_rating)
        num_reviews_label = self.builder.get_object("num_reviews_label")
        num_reviews_label.set_label(rating)

class ReviewTile(Gtk.ListBoxRow):
    def __init__(self, username, date, comment, rating):
        super(Gtk.ListBoxRow, self).__init__()

        main_box = Gtk.Box()
        main_box.set_margin_start(12)
        main_box.set_margin_end(12)
        main_box.set_margin_top(12)
        main_box.set_margin_bottom(12)

        ratings_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        stars_box = Gtk.Box()
        for i in range(rating):
            stars_box.pack_start(Gtk.Image.new_from_icon_name("xsi-starred-symbolic", Gtk.IconSize.MENU), False, False, 0)
        for i in range(5 - rating):
            stars_box.pack_start(Gtk.Image.new_from_icon_name("xsi-non-starred-symbolic", Gtk.IconSize.MENU), False, False, 0)
        ratings_box.pack_start(stars_box, False, False, 0)

        label_name = Gtk.Label(xalign=0.0)
        label_name.set_markup("<small>%s</small>" % GLib.markup_escape_text(username))
        ratings_box.pack_start(label_name, False, False, 0)

        label_date = Gtk.Label(xalign=0.0)
        label_date.set_markup("<small>%s</small>" % GLib.markup_escape_text(date))
        ratings_box.pack_start(label_date, False, False, 0)

        label_comment = Gtk.Label(xalign=0.0, selectable=True)
        label_comment.set_label(comment)
        label_comment.set_line_wrap(True)

        comment_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        comment_box.set_margin_start(12)
        comment_box.pack_start(label_comment, False, False, 0)

        main_box.pack_start(ratings_box, False, False, 0)
        main_box.pack_start(comment_box, True, True, 0)

        self.add(main_box)

class Category:
    def __init__(self, name, parent, categories, icon_name=""):
        self.name = name
        self.parent = parent
        self.icon_name = icon_name
        self.subcategories = []
        self.pkginfos = []
        self.matchingPackages = []
        if parent is not None:
            parent.subcategories.append(self)
        if categories is not None:
            categories.append(self)
        cat = self
        while cat.parent is not None:
            cat = cat.parent

class SortPackage:
    def __init__(self, pkg):
        self.pkg = pkg
        self.name = pkg.name
        self.unverified = not pkg.verified
        self.installed = False
        self.score_desc = 0
        self.search_tier = pkg.search_tier if hasattr(pkg, "search_tier") else 0

class SubcategoryFlowboxChild(Gtk.FlowBoxChild):
    def __init__(self, category, is_all=False, active=False):
        super(Gtk.FlowBoxChild, self).__init__()

        self.category = category

        cat_name = category.name
        cat_icon = category.icon_name
        if is_all:
            cat_name = _("All")
            cat_icon = "mintinstall-all-symbolic"

        self.button = Gtk.ToggleButton(active=active)

        self.button.connect("clicked", self._activate_fb_child)

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
        image = Gtk.Image(icon_name=cat_icon, icon_size=Gtk.IconSize.MENU)
        label = Gtk.Label(label=cat_name)
        box.pack_start(image, False, False, 0)
        box.pack_start(label, False, False, 0)
        box.show_all()

        self.button.add(box)

        self.add(self.button)

    def _activate_fb_child(self, widget):
        self.activate()

class CategoryButton(Gtk.Button):
    def __init__(self, category):
        super(Gtk.Button, self).__init__()

        self.category = category

        self.set_can_focus(False)
        self.set_hexpand(True)

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
        image = Gtk.Image(icon_name=category.icon_name, icon_size=Gtk.IconSize.MENU)
        label = Gtk.Label(label=category.name)
        box.pack_start(image, False, False, 0)
        box.pack_start(label, False, False, 0)
        box.show_all()

        self.add(box)

class DebChangeEntry:
    """Stand-in for a PackageKit package, so a local .deb can be listed in the changes confirmation."""
    def __init__(self, name):
        self.name = name

    def get_name(self):
        return self.name


class Application(Gtk.Application):

    PAGE_LANDING = "landing"
    PAGE_LIST = "list"
    PAGE_DETAILS = "details"
    PAGE_LOADING = "loading"
    PAGE_SEARCHING = "searching"
    PAGE_GENERATING_CACHE = "generating_cache"
    PAGE_PREFS = "prefs"
    PAGE_SOURCES = "sources"
    PAGE_DEB = "deb"

    def __init__(self):
        super(Application, self).__init__(application_id='com.linuxmint.mintinstall',
                                          flags=Gio.ApplicationFlags.HANDLES_OPEN | Gio.ApplicationFlags.HANDLES_COMMAND_LINE)

        self.gui_ready = False
        self.start_time = time.time()

        self.settings = Gio.Settings(schema_id="com.linuxmint.install")
        self.arch = platform.machine()

        print("MintInstall: Detected system architecture: '%s'" % self.arch)

        self.locale = os.getenv('LANGUAGE')
        if self.locale is None:
            self.locale = "C"
        else:
            self.locale = self.locale.split("_")[0]

        self.installer = CatalogInstaller()
        self.operations = OperationQueue(self.update_activity_widgets,
                                         lambda error: dialogs.show_error(str(error), self.main_window))
        self.refresh_pending = False
        self.checked_remotes = set()
        self.background = False
        self.installer.connect("appstream-changed", self.on_appstream_changed)
        self.task_cancellable = None
        self.addons_cancellable = None
        self.current_task = None
        self.recursion_buster = False

        self.install_on_startup_file = None

        self.review_cache = None
        self.current_pkginfo = None
        self.current_category = None
        # Keep the originating category available when its search is unrestricted.
        self.search_category = None

        self.flatpak_remote_categories = {}

        self.picks_tiles = []
        self.category_tiles = []

        # Pages with expensive contents are built on first use only.
        self.sources_page = None
        self.prefs_widget = None
        self.deb_page = None
        self.deb_files_window = None
        self.deb_files_temp_dir = None
        self.current_deb_path = None
        self.current_deb_metadata = None
        self.current_deb_package = None
        self.current_deb_version = None
        self.deb_icon_path = None
        self._update_check_running = False
        self._upgradable_hashes = set()
        self.available_updates = []
        self._installed_pkg_hashes = []

        self.one_package_idle_timer = 0
        self.installer_pulse_timer = 0
        self.pulsing_bar = None
        self.search_changed_timer = 0
        self.search_idle_timer = 0

        self.action_button_signal_id = 0
        self.details_idle_id = 0
        self.screenshot_downloader = None
        self.pending_screenshots = {}
        self.launch_button_signal_id = 0

        self.banner_app_name = None
        self.featured_app_names = []

        self.add_categories()

        self.main_window = None

    @print_timing
    def do_activate(self):
        if self.main_window is None:
            self.create_window(self.PAGE_LOADING)
            self.add_window(self.main_window)
            self.update_conditional_widgets()

            self.installer.init(self.on_installer_ready)

        self.background = False
        self.main_window.present()

    def do_command_line(self, command_line, data=None):
        Gtk.Application.do_command_line(self, command_line)
        args = command_line.get_arguments()

        num = len(args)

        if num > 1 and args[1] == "list":
            sys.exit(self.export_listing(flatpak_only=False))
        elif num > 1 and args[1] == "list-flatpak":
            sys.exit(self.export_listing(flatpak_only=True))
        elif num == 3 and args[1] == "install":
            if self.open_file_argument(args[2]):
                return 0

            print("MintInstall: file not found", args[2])
            sys.exit(1)
        elif num == 2 and args[1].endswith((".deb", ".flatpakref", ".flatpakrepo", ".metainfo.xml", ".appdata.xml")):
            if self.open_file_argument(args[1]):
                return 0

            print("MintInstall: file not found", args[1])
            sys.exit(1)
        elif num == 2 and args[1].startswith("appstream://"):
            self.do_open([Gio.File.new_for_uri(args[1])], 1, "")
            self.do_activate()
            return 0
        elif num > 1:
            print("MintInstall: Unknown arguments", args[1:])
            sys.exit(1)

        self.do_activate()
        return 0

    def open_file_argument(self, argument):
        for try_method in (Gio.File.new_for_path, Gio.File.new_for_uri):
            file = try_method(argument)

            if file.query_exists(None):
                self.do_open([file], 1, "")
                self.do_activate()
                return True

        return False

    def do_open(self, files, num, hint):
        if self.gui_ready:
            self.handle_command_line_install(files[0])
        else:
            self.install_on_startup_file = files[0]

    def handle_command_line_install(self, file):
        path = file.get_path()

        if path is None:
            uri = file.get_uri()

            if uri is not None and uri.startswith("appstream://"):
                self.show_appstream_id(uri[len("appstream://"):])

            return

        if path.endswith(".deb"):
            self.show_deb_page(path)
        elif path.endswith((".metainfo.xml", ".appdata.xml")):
            self.show_appstream_page(path)
        elif path.endswith(".flatpakrepo"):
            if self.operations.jobs or self.installer.is_busy():
                dialog = Gtk.MessageDialog(self.main_window,
                                           Gtk.DialogFlags.MODAL,
                                           Gtk.MessageType.WARNING,
                                           Gtk.ButtonsType.OK,
                                           _("Cannot process this file while there are active operations.\nPlease try again after they finish."))
                res = dialog.run()
                dialog.destroy()
                return

            self.start_add_new_flatpak_remote(file)
        elif path.endswith(".flatpakref"):
            self.installer.get_pkginfo_from_ref_file(file, self.on_pkginfo_from_uri_complete)

    def build_deb_page(self):
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_hexpand(True)
        scrolled.set_vexpand(True)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        content.set_border_width(24)
        content.set_valign(Gtk.Align.START)
        content.set_halign(Gtk.Align.CENTER)
        scrolled.add(content)

        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        inner.set_size_request(620, -1)
        content.pack_start(inner, False, False, 0)

        dependency_box = Gtk.Box(spacing=12)
        dependency_icon = Gtk.Image(icon_name="dialog-warning", icon_size=Gtk.IconSize.LARGE_TOOLBAR)
        dependency_icon.set_valign(Gtk.Align.START)

        self.deb_dependency_label = Gtk.Label(xalign=0)
        self.deb_dependency_label.set_line_wrap(True)
        self.deb_dependency_label.set_max_width_chars(70)
        self.deb_dependency_label.set_selectable(True)
        self.deb_dependency_label.get_style_context().add_class("error")

        dependency_box.pack_start(dependency_icon, False, False, 0)
        dependency_box.pack_start(self.deb_dependency_label, True, True, 0)
        dependency_box.set_no_show_all(True)
        inner.pack_start(dependency_box, False, False, 0)
        self.deb_dependency_box = dependency_box

        header = Gtk.Box(spacing=18)

        self.deb_icon = Gtk.Image()
        self.deb_icon.set_pixel_size(96)
        self.deb_icon.set_valign(Gtk.Align.START)
        header.pack_start(self.deb_icon, False, False, 0)

        header_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        header_text.set_valign(Gtk.Align.CENTER)

        self.deb_name_label = Gtk.Label(xalign=0)
        self.deb_name_label.set_line_wrap(True)
        self.deb_name_label.set_selectable(True)
        header_text.pack_start(self.deb_name_label, False, False, 0)

        self.deb_summary_label = Gtk.Label(xalign=0)
        self.deb_summary_label.set_line_wrap(True)
        self.deb_summary_label.set_max_width_chars(70)
        self.deb_summary_label.get_style_context().add_class("dim-label")
        header_text.pack_start(self.deb_summary_label, False, False, 0)

        header.pack_start(header_text, True, True, 0)

        self.deb_files_button = Gtk.Button(label=_("Included files"))
        self.deb_files_button.set_valign(Gtk.Align.CENTER)
        self.deb_files_button.connect("clicked", self.on_deb_files_clicked)
        header.pack_start(self.deb_files_button, False, False, 0)

        inner.pack_start(header, False, False, 0)

        inner.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)

        self.deb_info_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        inner.pack_start(self.deb_info_box, False, False, 0)

        self.deb_description_label = Gtk.Label(xalign=0)
        self.deb_description_label.set_line_wrap(True)
        self.deb_description_label.set_max_width_chars(70)
        self.deb_description_label.set_selectable(True)
        inner.pack_start(self.deb_description_label, False, False, 0)

        warning_box = Gtk.Box(spacing=12)
        warning_icon = Gtk.Image(icon_name="dialog-information", icon_size=Gtk.IconSize.LARGE_TOOLBAR)
        warning_icon.set_valign(Gtk.Align.START)
        warning_label = Gtk.Label(xalign=0)
        warning_label.set_line_wrap(True)
        warning_label.set_max_width_chars(70)
        warning_label.set_label(_("Only install packages from sources you trust. Packages installed this way are not checked or reviewed by %s.") % get_os_name())
        warning_box.pack_start(warning_icon, False, False, 0)
        warning_box.pack_start(warning_label, True, True, 0)
        inner.pack_start(warning_box, False, False, 0)
        self.deb_warning_box = warning_box

        action_box = Gtk.Box(spacing=12)

        self.deb_install_button = Gtk.Button(label=_("Install"))
        self.deb_install_button.get_style_context().add_class("suggested-action")
        self.deb_install_button.connect("clicked", self.on_deb_install_clicked)
        action_box.pack_start(self.deb_install_button, False, False, 0)

        self.deb_remove_button = Gtk.Button(label=_("Remove"))
        self.deb_remove_button.get_style_context().add_class("destructive-action")
        self.deb_remove_button.connect("clicked", self.on_deb_remove_clicked)
        self.deb_remove_button.set_no_show_all(True)
        action_box.pack_start(self.deb_remove_button, False, False, 0)

        self.deb_progress_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4,
                                        valign=Gtk.Align.CENTER, no_show_all=True)
        self.deb_progress_status, self.deb_progress_label, self.deb_cancel_button = (
            self.build_progress_header(self.on_deb_cancel_clicked))
        self.deb_progress_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.deb_progress_label.set_max_width_chars(1)
        self.deb_progress_box.pack_start(self.deb_progress_status, False, True, 0)
        self.deb_progress = Gtk.ProgressBar()
        progress_style = Gtk.CssProvider()
        progress_style.load_from_data(b"""
            progressbar.deb-action-progress trough { min-width: 1px; }
        """)
        self.deb_progress.get_style_context().add_class("deb-action-progress")
        Gtk.StyleContext.add_provider_for_screen(
            self.main_window.get_screen(), progress_style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.deb_progress_box.pack_start(self.deb_progress, False, False, 0)
        action_box.pack_start(self.deb_progress_box, False, False, 0)

        self.deb_status_label = Gtk.Label(xalign=0)
        self.deb_status_label.set_no_show_all(True)
        self.deb_status_label.set_line_wrap(True)
        self.deb_status_label.set_max_width_chars(60)
        self.deb_status_label.get_style_context().add_class("dim-label")
        action_box.pack_start(self.deb_status_label, True, True, 0)

        inner.pack_start(action_box, False, False, 0)
        self.deb_action_box = action_box

        self.deb_page = scrolled
        self.page_stack.add_named(scrolled, self.PAGE_DEB)
        scrolled.show_all()
        self.deb_progress_box.show()
        self.deb_progress.show()
        action_width = max(self.deb_install_button.get_preferred_width()[1],
                           self.deb_cancel_button.get_preferred_width()[1])
        self.deb_progress_box.hide()
        for control in (self.deb_install_button, self.deb_cancel_button, self.deb_progress):
            control.set_size_request(action_width, -1)
        self.deb_status_label.hide()

    def show_deb_page(self, path):
        metadata = debfile.read_metadata(path)

        if metadata is None:
            dialog = Gtk.MessageDialog(self.main_window,
                                       Gtk.DialogFlags.MODAL,
                                       Gtk.MessageType.ERROR,
                                       Gtk.ButtonsType.OK,
                                       _("'%s' could not be read as a Debian package.") % os.path.basename(path))
            dialog.run()
            dialog.destroy()
            self.finish_loading_visual()
            return

        if not self.can_leave_sources(self.show_deb_page, path):
            return
        if self.deb_page is None:
            self.build_deb_page()

        package = metadata.get("Package", os.path.basename(path))
        summary, description = debfile.split_description(metadata.get("Description", ""))

        self.current_deb_path = path
        self.current_deb_metadata = metadata
        self.current_deb_package = package
        self.current_deb_version = metadata.get("Version", "")

        self.deb_name_label.set_markup("<span size='x-large' weight='bold'>%s</span>" % GLib.markup_escape_text(package))
        self.deb_summary_label.set_label(summary)
        self.deb_summary_label.set_visible(summary != "")

        icon_path = debfile.find_icon(path, package)
        self.set_local_page_icon(icon_path, package)

        if description != "":
            self.deb_description_label.set_label(description)
            self.deb_description_label.show()
        else:
            self.deb_description_label.hide()

        self.deb_warning_box.show()
        self.deb_action_box.show()
        self.deb_files_button.show()
        self.stop_progress_pulse(self.deb_progress)
        self.deb_progress_box.hide()
        self.deb_progress.set_fraction(0)
        self.deb_status_label.set_label("")
        self.deb_status_label.hide()
        self.deb_dependency_box.hide()

        self.refresh_deb_state()
        self.show_deb_progress()

        # apt has to resolve the dependencies, can take a moment: only do it when the page is open.
        threading.Thread(target=self._check_deb_dependencies_thread, args=(path,), daemon=True).start()

        self.current_pkginfo = None
        self.previous_page = self.PAGE_LANDING
        self.back_button.set_sensitive(True)
        self.page_stack.set_visible_child_name(self.PAGE_DEB)

    def build_deb_rows(self, installed_version):
        metadata = self.current_deb_metadata
        path = self.current_deb_path
        rows = []

        if metadata.get("Version"):
            rows.append((_("Version"), metadata["Version"]))

        if installed_version:
            rows.append((_("Installed version"), installed_version))

        if metadata.get("Architecture"):
            rows.append((_("Architecture"), metadata["Architecture"]))

        rows.append((_("File"), os.path.basename(path)))

        try:
            rows.append((_("Size"), get_size_for_display(os.path.getsize(path))))
        except OSError:
            pass

        if metadata.get("Maintainer"):
            rows.append((_("Maintainer"), metadata["Maintainer"]))

        if metadata.get("Homepage"):
            rows.append((_("Homepage"), metadata["Homepage"]))

        return rows

    def refresh_deb_state(self):
        """Re-read the installed state and set the rows and action buttons accordingly."""
        installed_version = debfile.get_installed_version(self.current_deb_package)

        self.set_local_page_rows(self.build_deb_rows(installed_version))

        available = not self.operations.contains("apt:" + self.current_deb_package)
        self.deb_install_button.set_sensitive(available)
        self.deb_remove_button.set_sensitive(available)

        if installed_version is None:
            self.deb_install_button.set_label(_("Install"))
            self.deb_install_button.show()
            self.deb_remove_button.hide()
        else:
            if debfile.is_newer(self.current_deb_version, installed_version):
                self.deb_install_button.set_label(_("Update"))
                self.deb_install_button.show()
            else:
                self.deb_install_button.hide()

            self.deb_remove_button.show()

        return installed_version

    def _check_deb_dependencies_thread(self, path):
        unmet = debfile.get_unmet_dependencies(path)
        remote = False
        if not unmet and not networking_available():
            try:
                _, remote = debfile.plan_action(path, None)
            except (OSError, RuntimeError, GLib.Error) as error:
                print("MintInstall: Could not preview local installation:", error)
        GLib.idle_add(self.on_deb_dependencies_ready, path, unmet, remote)

    def on_deb_dependencies_ready(self, path, unmet, remote=False):
        if path != self.current_deb_path:
            return False

        if remote and not networking_available():
            self.deb_dependency_label.set_text(
                _("No Internet connection. Required packages and dependencies cannot be downloaded."))
            self.deb_dependency_box.show()
        elif unmet:
            title = GLib.markup_escape_text(_("Unmet dependencies"))
            dependencies = GLib.markup_escape_text(", ".join(unmet))
            self.deb_dependency_label.set_markup("<b>%s</b>\n%s" % (title, dependencies))
            self.deb_dependency_box.show()
        else:
            self.deb_dependency_box.hide()

        return False

    def on_deb_files_clicked(self, button):
        if self.current_deb_path is None:
            return

        if self.deb_files_window is None:
            self.build_deb_files_window()

        path = self.current_deb_path
        self.deb_files_path = path

        if self.deb_icon.get_pixbuf() is not None:
            self.deb_files_icon.set_from_pixbuf(self.deb_icon.get_pixbuf())
        else:
            self.deb_files_icon.set_from_icon_name("linuxmint-logo-badge-symbolic", Gtk.IconSize.DIALOG)

        self.deb_files_name_label.set_markup("<b>%s</b>" % GLib.markup_escape_text(self.current_deb_package or os.path.basename(path)))
        self.deb_files_count_label.set_label(_("Loading..."))
        self.deb_files_store.clear()
        self.deb_files_stack.set_visible_child_name("spinner")

        self.deb_files_window.show_all()
        self.deb_files_spinner.start()

        # The listing is only read when the window is actually opened.
        threading.Thread(target=self._load_deb_files_thread, args=(path,), daemon=True).start()

    def _load_deb_files_thread(self, path):
        control = debfile.list_contents(path, control=True)
        files = debfile.list_contents(path)
        GLib.idle_add(self.on_deb_files_ready, path, control, files)

    def on_deb_files_ready(self, path, control, files):
        if path != self.deb_files_path:
            return False

        store = self.deb_files_store
        view = self.deb_files_view
        view.set_model(None)
        store.clear()
        count = 0
        metadata = store.append(None, ["folder-symbolic", "DEBIAN", "", "", True, True])
        for root, entries, is_control in ((metadata, control, True), (None, files, False)):
            folders = {}
            for parts, member, size, is_dir in entries:
                parent = root
                depth = len(parts) if is_dir else len(parts) - 1
                for level in range(1, depth + 1):
                    key = parts[:level]
                    if key not in folders:
                        folders[key] = store.append(parent, [
                            "folder-symbolic", key[-1], "", "", True, is_control])
                    parent = folders[key]
                if not is_dir:
                    store.append(parent, ["text-x-generic-symbolic", parts[-1],
                                          get_size_for_display(size), member, False, is_control])
                    count += 1

        view.set_model(store)
        view.expand_all()
        self.deb_files_spinner.stop()
        self.deb_files_count_label.set_label(gettext.ngettext("%d file", "%d files", count) % count)
        self.deb_files_stack.set_visible_child_name("list")
        return False

    def on_deb_files_row_activated(self, view, tree_path, column):
        """Toggle a directory or open a temporary copy of the selected file."""
        row = self.deb_files_store[tree_path]
        member, is_dir, control = row[3], row[4], row[5]
        if is_dir:
            if view.row_expanded(tree_path):
                view.collapse_row(tree_path)
            else:
                view.expand_row(tree_path, False)
            return

        if self.deb_files_temp_dir is None or not os.path.isdir(self.deb_files_temp_dir):
            self.deb_files_temp_dir = tempfile.mkdtemp(prefix="mintinstall-deb-files-")

        # A directory of its own per opened file, so equal names from different folders can't clash.
        directory = tempfile.mkdtemp(dir=self.deb_files_temp_dir)

        self.deb_files_window.get_window().set_cursor(Gdk.Cursor.new_from_name(Gdk.Display.get_default(), "wait"))
        threading.Thread(target=self._extract_deb_file_thread,
                         args=(self.deb_files_path, member, directory, control), daemon=True).start()

    def _extract_deb_file_thread(self, path, member, directory, control):
        extracted = debfile.extract_to_directory(path, member, directory, control)
        GLib.idle_add(self.on_deb_file_extracted, member, extracted)

    def on_deb_file_extracted(self, member, extracted):
        window = self.deb_files_window

        if window.get_window() is not None:
            window.get_window().set_cursor(None)

        error = None

        if extracted is None:
            error = _("Could not extract '%s' from the package.") % member
        else:
            try:
                # Uses the default application registered for the file type (XDG mime associations).
                Gtk.show_uri_on_window(window, Gio.File.new_for_path(extracted).get_uri(), Gtk.get_current_event_time())
            except GLib.Error as e:
                error = _("Could not open '%s': %s") % (os.path.basename(extracted), e.message)

        if error is not None:
            dialog = Gtk.MessageDialog(window,
                                       Gtk.DialogFlags.MODAL,
                                       Gtk.MessageType.ERROR,
                                       Gtk.ButtonsType.OK,
                                       error)
            dialog.run()
            dialog.destroy()

        return False

    def on_deb_files_window_delete(self, window, event):
        window.hide()
        return True

    def build_deb_files_window(self):
        window = Gtk.Window()
        window.set_title(_("Included files"))
        window.set_transient_for(self.main_window)
        window.set_destroy_with_parent(True)
        window.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
        window.set_default_size(560, 480)
        window.connect("delete-event", self.on_deb_files_window_delete)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_border_width(12)
        window.add(box)

        header = Gtk.Box(spacing=12)

        self.deb_files_icon = Gtk.Image()
        self.deb_files_icon.set_pixel_size(48)
        header.pack_start(self.deb_files_icon, False, False, 0)

        header_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        header_text.set_valign(Gtk.Align.CENTER)

        self.deb_files_name_label = Gtk.Label(xalign=0)
        self.deb_files_name_label.set_line_wrap(True)
        self.deb_files_name_label.set_selectable(True)
        header_text.pack_start(self.deb_files_name_label, False, False, 0)

        self.deb_files_count_label = Gtk.Label(xalign=0)
        self.deb_files_count_label.get_style_context().add_class("dim-label")
        header_text.pack_start(self.deb_files_count_label, False, False, 0)

        header.pack_start(header_text, True, True, 0)
        box.pack_start(header, False, False, 0)

        stack = Gtk.Stack()
        stack.connect("draw", allocate_outgoing_page)
        stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)

        self.deb_files_spinner = Gtk.Spinner()
        self.deb_files_spinner.set_size_request(32, 32)
        self.deb_files_spinner.set_halign(Gtk.Align.CENTER)
        self.deb_files_spinner.set_valign(Gtk.Align.CENTER)
        stack.add_named(self.deb_files_spinner, "spinner")

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)

        # Icon, basename, size, original member, directory, control archive.
        self.deb_files_store = Gtk.TreeStore(str, str, str, str, bool, bool)
        view = self.deb_files_view = Gtk.TreeView(model=self.deb_files_store)
        view.set_search_column(1)
        view.connect("row-activated", self.on_deb_files_row_activated)

        path_column = Gtk.TreeViewColumn(_("File"))
        icon_renderer = Gtk.CellRendererPixbuf()
        path_column.pack_start(icon_renderer, False)
        path_column.add_attribute(icon_renderer, "icon-name", 0)
        path_renderer = Gtk.CellRendererText()
        path_renderer.set_property("ellipsize", Pango.EllipsizeMode.MIDDLE)
        path_column.pack_start(path_renderer, True)
        path_column.add_attribute(path_renderer, "text", 1)
        path_column.set_expand(True)
        view.append_column(path_column)

        size_renderer = Gtk.CellRendererText()
        size_renderer.set_property("xalign", 1.0)
        view.append_column(Gtk.TreeViewColumn(_("Size"), size_renderer, text=2))

        scrolled.add(view)
        stack.add_named(scrolled, "list")

        box.pack_start(stack, True, True, 0)

        self.deb_files_stack = stack
        self.deb_files_window = window

    def set_local_page_icon(self, icon_path, icon_name=None):
        if icon_path is not None:
            if self.deb_icon_path is not None and self.deb_icon_path != icon_path:
                debfile.remove_temp_file(self.deb_icon_path)

            self.deb_icon_path = icon_path

            try:
                pixbuf = GdkPixbuf.Pixbuf.new_from_file(icon_path)
                width, height = pixbuf.get_width(), pixbuf.get_height()

                if width > 96 or height > 96:
                    scale = min(96.0 / width, 96.0 / height)
                    pixbuf = pixbuf.scale_simple(max(1, int(width * scale)), max(1, int(height * scale)), GdkPixbuf.InterpType.BILINEAR)

                self.deb_icon.set_from_pixbuf(pixbuf)
                return
            except GLib.Error:
                pass

        if icon_name is not None and Gtk.IconTheme.get_default().has_icon(icon_name):
            self.deb_icon.set_from_icon_name(icon_name, Gtk.IconSize.DIALOG)
        else:
            self.deb_icon.set_from_icon_name("linuxmint-logo-badge-symbolic", Gtk.IconSize.DIALOG)

    def set_local_page_rows(self, rows):
        for child in self.deb_info_box.get_children():
            child.destroy()

        for caption, value in rows:
            row = Gtk.Box(spacing=12)

            caption_label = Gtk.Label(label=caption, xalign=0)
            caption_label.set_size_request(120, -1)
            caption_label.set_valign(Gtk.Align.START)
            caption_label.get_style_context().add_class("dim-label")
            row.pack_start(caption_label, False, False, 0)

            value_label = Gtk.Label(label=value, xalign=0)
            value_label.set_line_wrap(True)
            value_label.set_max_width_chars(60)
            value_label.set_selectable(True)
            row.pack_start(value_label, True, True, 0)

            self.deb_info_box.pack_start(row, False, False, 0)
            row.show_all()

    def show_appstream_id(self, component_id):
        pkginfo = appstreamfile.find_pkginfo_by_id(self.installer, component_id)
        clean_id = appstreamfile._parse_appstream_arg(component_id)[0] or component_id

        if pkginfo is None:
            dialog = Gtk.MessageDialog(self.main_window,
                                       Gtk.DialogFlags.MODAL,
                                       Gtk.MessageType.ERROR,
                                       Gtk.ButtonsType.OK,
                                       _("Could not find '%s' in the package catalog.") % clean_id)
            dialog.run()
            dialog.destroy()
            self.finish_loading_visual()
            return

        self.show_preferred_package(pkginfo, self.PAGE_LANDING)

    def show_appstream_page(self, path):
        metadata = appstreamfile.read_metadata(path, self.locale)

        if metadata is None:
            dialog = Gtk.MessageDialog(self.main_window,
                                       Gtk.DialogFlags.MODAL,
                                       Gtk.MessageType.ERROR,
                                       Gtk.ButtonsType.OK,
                                       _("'%s' could not be read as an AppStream file.") % os.path.basename(path))
            dialog.run()
            dialog.destroy()
            self.finish_loading_visual()
            return

        # If the component is in the catalog, open its regular package page so it can be installed.
        pkginfo = appstreamfile.find_pkginfo(self.installer, metadata)

        if pkginfo is not None:
            self.show_preferred_package(pkginfo, self.PAGE_LANDING)
            return

        if not self.can_leave_sources(self.show_appstream_page, path):
            return
        if self.deb_page is None:
            self.build_deb_page()

        self.current_deb_path = None

        self.deb_name_label.set_markup("<span size='x-large' weight='bold'>%s</span>" % GLib.markup_escape_text(metadata["name"] or os.path.basename(path)))
        self.deb_summary_label.set_label(metadata["summary"])
        self.deb_summary_label.set_visible(metadata["summary"] != "")

        self.set_local_page_icon(metadata["icon_path"], metadata["icon_name"])

        rows = []

        if metadata["version"] != "":
            rows.append((_("Version"), metadata["version"]))

        if metadata["developer"] != "":
            rows.append((_("Developer"), metadata["developer"]))

        if metadata["license"] != "":
            rows.append((_("License"), metadata["license"]))

        if metadata["homepage"] != "":
            rows.append((_("Homepage"), metadata["homepage"]))

        if metadata["id"] != "":
            rows.append((_("Application ID"), metadata["id"]))

        rows.append((_("File"), os.path.basename(path)))

        self.set_local_page_rows(rows)

        if metadata["description"] != "":
            self.deb_description_label.set_label(metadata["description"])
            self.deb_description_label.show()
        else:
            self.deb_description_label.hide()

        self.deb_install_button.hide()
        self.deb_remove_button.hide()
        self.deb_warning_box.hide()
        self.deb_files_button.hide()
        self.deb_dependency_box.hide()
        self.deb_action_box.show()
        self.stop_progress_pulse(self.deb_progress)
        self.deb_progress_box.hide()
        self.deb_status_label.set_label(_("This application is not available in the configured repositories."))
        self.deb_status_label.show()

        self.current_pkginfo = None
        self.previous_page = self.PAGE_LANDING
        self.back_button.set_sensitive(True)
        self.page_stack.set_visible_child_name(self.PAGE_DEB)

    def confirm_changes(self, changes, source=None):
        if not changes:
            return False
        if len(changes) == 1:
            return True
        # Use the grouped view for every backend.
        # UPDATE_TASK prevents mintcommon from hiding the selected package.
        task = installer.InstallerTask(AptPkgInfo("apt:changes"), self.installer,
                                      None, None, None, None, None, None)
        task.type = task.UPDATE_TASK
        task.parent_window = self.main_window
        for kind, name in changes:
            getattr(task, kind).append(DebChangeEntry(name))
        if source:
            task.download_size = source.download_size
            task.install_size = source.install_size
            task.freed_size = source.freed_size

        dialog = dialogs.ChangesConfirmDialog(None, task, parent=self.main_window)
        try:
            return dialog.run() == Gtk.ResponseType.OK
        finally:
            dialog.destroy()

    def download_blocked(self, required):
        if required and not networking_available():
            dialogs.show_error(_("No Internet connection. Required packages and dependencies cannot be downloaded."),
                               self.main_window)
            return True
        return False

    def apt_info(self, name):
        key = "apt:" + name
        if key in self.installer.cache:
            return self.installer.cache[key]
        info = AptPkgInfo(key)
        info.name = name
        return info

    def on_deb_install_clicked(self, button):
        self.start_deb_action()

    def on_deb_cancel_clicked(self, button):
        job = self.operations.find("apt:" + self.current_deb_package)
        if job:
            job.request_cancel()
            self.show_deb_progress()

    def on_deb_remove_clicked(self, button):
        self.start_deb_action(remove=True)

    def start_deb_action(self, remove=False):
        path, name = self.current_deb_path, self.current_deb_package
        if not name or not path or self.operations.contains("apt:" + name):
            return

        busy = self.operations.head() is not None
        action = "deb-remove" if remove else "deb-install"
        targets = [name if remove else os.path.abspath(path)]

        def finished(error):
            if path == self.current_deb_path:
                self.on_deb_action_finished(error)
            elif error and not isinstance(error, (AuthorizationCancelled, DownloadCancelled)):
                dialogs.show_error(str(error), self.main_window)

        def start(job, done):
            self.run_apt_job(job, targets, done, finished)

        def prepare(job, ready, done):
            job.deb_path = path

            def approved(changes, remote):
                package_name = name.split(":")[0]
                if not any(package == package_name for _, package in changes):
                    kind = "to_remove" if remove else "to_install"
                    changes = [(kind, package_name), *changes]
                if self.download_blocked(remote) or not self.confirm_changes(changes):
                    done()
                    if path == self.current_deb_path:
                        self.deb_progress_box.hide()
                        self.refresh_deb_state()
                        self.deb_status_label.hide()
                    return
                if busy:
                    job.confirmed_changes = set(changes)
                ready()

            def preview():
                if busy:
                    return apt_preview(action, targets)
                return debfile.plan_action(path, name, remove)

            self.prepare_apt_job(preview, approved, done, finished)
            self.show_deb_progress()

        self.operations.add([self.apt_info(name)], start, action, prepare)

    def on_deb_action_finished(self, error):
        self.stop_progress_pulse(self.deb_progress)
        self.deb_progress_box.hide()
        self.refresh_deb_state()

        if error is None:
            self.deb_status_label.hide()
            return

        self.deb_status_label.show()
        if isinstance(error, (AuthorizationCancelled, DownloadCancelled)):
            self.deb_status_label.set_label(_("Action cancelled"))
        else:
            self.deb_status_label.set_label(_("The operation failed"))
            dialog = Gtk.MessageDialog(self.main_window,
                                       Gtk.DialogFlags.MODAL,
                                       Gtk.MessageType.ERROR,
                                       Gtk.ButtonsType.OK,
                                       _("The operation could not be completed."))
            dialog.format_secondary_text(str(error).strip()[-2000:] or _("Unknown error"))
            dialog.run()
            dialog.destroy()

    def start_add_new_flatpak_remote(self, file):
        if not self.can_leave_sources(self.start_add_new_flatpak_remote, file):
            return
        self.page_stack.set_visible_child_name(self.PAGE_GENERATING_CACHE)
        self.installer.add_remote_from_repo_file(file, self.add_new_flatpak_remote_finished)

    def add_new_flatpak_remote_finished(self, file=None, error=None):
        if error:
            if error == "exists":
                dialog = Gtk.MessageDialog(self.main_window,
                                           Gtk.DialogFlags.MODAL,
                                           Gtk.MessageType.WARNING,
                                           Gtk.ButtonsType.OK,
                                           _("The Flatpak repo you are trying to add already exists."))
                res = dialog.run()
                dialog.destroy()
            elif error == "error":
                dialog = Gtk.MessageDialog(self.main_window,
                                           Gtk.DialogFlags.MODAL,
                                           Gtk.MessageType.ERROR,
                                           Gtk.ButtonsType.OK,
                                           _("An error occurred attempting to add the Flatpak repo."))
                res = dialog.run()
                dialog.destroy()
            elif error == "no-flatpak-support":
                dialog = Gtk.MessageDialog(self.main_window,
                                           Gtk.DialogFlags.MODAL,
                                           Gtk.MessageType.ERROR,
                                           Gtk.ButtonsType.OK,
                                           _("Flatpak support is not currently available. Try installing flatpak."))
                res = dialog.run()
                dialog.destroy()
            elif error == "cancel":
                pass

            self.finish_loading_visual()
            return

        self.add_categories()
        self.installer.init(self.on_installer_ready)

    def on_pkginfo_from_uri_complete(self, pkginfo, error=None):
        if error:
            if error == "no-flatpak-support":
                dialog = Gtk.MessageDialog(self.main_window,
                                           Gtk.DialogFlags.MODAL,
                                           Gtk.MessageType.ERROR,
                                           Gtk.ButtonsType.OK,
                                           _("Flatpak support is not currently available. Try installing flatpak and gir1.2-flatpak-1.0."))
                res = dialog.run()
                dialog.destroy()
                self.finish_loading_visual()
                return
        if pkginfo:
            self.show_package(pkginfo, self.PAGE_LANDING)

    def set_default_window_size(self):
        display = Gdk.Display.get_default()
        pointer = display.get_default_seat().get_pointer()

        height = 9999

        if pointer:
            position = pointer.get_position()
            monitor = display.get_monitor_at_point(position.x, position.y)
            height = monitor.get_geometry().height

        # If it's less than our threshold than consider us 'low res'. The workarea being used is in
        # app pixels, so hidpi will also be affected here regardless of device resolution.
        if height < 800:
            print("MintInstall: low resolution detected (%dpx height), limiting window height." % (height))
            self.main_window.set_default_size(800, 550)
            return True

        return False

    def create_window(self, starting_page):
        if self.main_window is not None:
            print("MintInstall: create_window called, but we already had one!")
            return

        # Build the GUI
        self.builder = load_builder("mintinstall.glade")

        self.main_window = self.builder.get_object("main_window")
        imaging.set_scale_widget(self.main_window)
        self.main_window.set_title(_("Software Manager"))
        GLib.set_application_name(_("Software Manager"))
        self.set_default_window_size()

        self.main_window.set_icon_name("mintinstall")
        self.main_window.connect("delete_event", self.close_application)
        self.main_window.connect("key-press-event", self.on_keypress)
        self.main_window.connect("button-press-event", self.on_buttonpress)

        self.detail_view_icon = imaging.AsyncImage()
        self.detail_view_icon.show()
        self.builder.get_object("application_icon_holder").add(self.detail_view_icon)

        self.status_label = self.builder.get_object("label_ongoing")
        self.progressbar = self.builder.get_object("progressbar1")
        self.progress_box = self.builder.get_object("progress_box")
        self.action_button = self.builder.get_object("action_button")
        self.launch_button = self.builder.get_object("launch_button")
        self.single_update_button = self.builder.get_object("single_update_button")
        self.single_update_button.connect("clicked", self.on_single_update_clicked)
        self.unsafe_box = self.builder.get_object("unsafe_box")
        self.active_tasks_button = self.builder.get_object("active_tasks_button")
        self.active_tasks_spinner = self.builder.get_object("active_tasks_spinner")
        self.no_packages_found_label = self.builder.get_object("no_packages_found_label")

        self.no_packages_found_refresh_button = self.builder.get_object("no_packages_found_refresh_button")
        self.no_packages_found_refresh_button.connect("clicked", self.on_refresh_cache_clicked)

        self.progress_status, self.progress_label, self.download_cancel_button = (
            self.build_progress_header(self.on_download_cancel_clicked))
        self.progress_box.pack_start(self.progress_status, False, True, 0)

        box_reviews = self.builder.get_object("box_reviews")

        def list_header_func(row, before, user_data=None):
            if before and not row.get_header():
                row.set_header(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

        box_reviews.set_header_func(list_header_func, None)

        # Build the menu
        submenu = Gtk.Menu()

        self.installed_menuitem = Gtk.MenuItem(label=_("Show installed applications"))
        self.installed_menuitem.connect("activate", self.show_installed_apps)
        self.installed_menuitem.show()
        submenu.append(self.installed_menuitem)

        separator = Gtk.SeparatorMenuItem()
        separator.show()
        submenu.append(separator)

        software_sources_menuitem = Gtk.MenuItem(label=_("Software sources"))
        software_sources_menuitem.connect("activate", self.open_software_sources)
        software_sources_menuitem.show()
        submenu.append(software_sources_menuitem)

        self.prefs_menuitem = Gtk.MenuItem(label=_("Preferences"))
        self.prefs_menuitem.connect("activate", self.on_prefs_clicked)
        self.prefs_menuitem.show()
        self.prefs_menuitem.set_sensitive(True)
        submenu.append(self.prefs_menuitem)

        separator = Gtk.SeparatorMenuItem()
        separator.show()
        submenu.append(separator)

        self.package_help_button = self.builder.get_object("package_help_button")
        self.package_help_button.connect("clicked", self.on_package_help_clicked)
        self.package_help_popover = Gtk.Popover(relative_to=self.package_help_button)
        self.package_help_popover.add(self.builder.get_object("package_help_content_box"))

        about_menuitem = Gtk.MenuItem(label=_("About"))
        about_menuitem.connect("activate", self.open_about)
        about_menuitem.show()
        submenu.append(about_menuitem)

        menu_button = self.builder.get_object("menu_button")
        menu_button.connect("clicked", self.on_menu_button_clicked, submenu)

        self.update_button = self.builder.get_object("update_button")
        self._update_available_count = 0
        self._high_priority_update = False
        self._update_button_spinner = None
        self._update_button_icon = Gtk.Image()
        self._update_button_icon.show()
        self.update_button.set_image(self._update_button_icon)
        self.update_button.set_always_show_image(True)
        self.update_button.set_tooltip_text(_("Updates"))

        # Stay disabled until the initial update check has finished, so it can't
        # be clicked while the application is still loading.
        self.update_button.set_sensitive(False)

        self._update_submenu = Gtk.Menu()

        self._check_updates_menuitem = Gtk.MenuItem(label=_("Check for updates"))
        self._check_updates_menuitem.connect("activate", self.on_apt_refresh_clicked)
        self._check_updates_menuitem.show()
        self._update_submenu.append(self._check_updates_menuitem)

        self._install_updates_menuitem = Gtk.MenuItem(label=_("Install updates"))
        self._install_updates_menuitem.connect("activate", self.on_update_all_clicked)
        self._install_updates_menuitem.show()
        self._update_submenu.append(self._install_updates_menuitem)

        self.update_button.connect("clicked", self._on_update_button_clicked)
        self._set_update_button_icon(0)

        flowbox = Gtk.FlowBox()
        flowbox.set_min_children_per_line(3)
        flowbox.set_max_children_per_line(10)
        flowbox.set_row_spacing(0)
        flowbox.set_column_spacing(0)
        flowbox.set_homogeneous(True)
        flowbox.connect("child-activated", self.on_app_row_activated, self.PAGE_LIST)
        flowbox.connect("selected-children-changed", self.navigate_flowbox, self.builder.get_object("scrolledwindow_applications"))
        self.flowbox_applications = flowbox

        # Built on demand in on_prefs_clicked - creating the settings widgets
        # up front only delays the first window.
        self.prefs_box = self.builder.get_object("box_prefs")
        self.prefs_warning_box = self.builder.get_object("box_unverified_warning")

        box = self.builder.get_object("box_cat_page")
        box.add(self.flowbox_applications)

        self.back_button = self.builder.get_object("back_button")
        self.back_button.connect("clicked", self.on_back_button_clicked)
        self.previous_page = self.PAGE_LANDING
        self.back_button.set_sensitive(False)

        self.searchentry = self.builder.get_object("search_entry")
        self.searchentry.connect("changed", self.on_entry_text_changed)
        self.searchentry.connect("activate", self.on_search_entry_activated)

        self.search_button = self.builder.get_object("search_button")
        self.search_button.connect_object("clicked", self.on_search_entry_activated, self.searchentry)
        self.subsearch_toggle = self.builder.get_object("subsearch_toggle")
        self.subsearch_toggle.set_active(self.settings.get_boolean(prefs.SEARCH_IN_CATEGORY))
        self.subsearch_toggle.connect("toggled", self.on_subsearch_toggled)

        self.active_tasks_button.connect("clicked", self.on_active_tasks_button_clicked)
        self.update_activity_widgets()

        self.page_stack = self.builder.get_object("page_stack")
        self.page_stack.connect("draw", allocate_outgoing_page)

        # The sources page is created only when it is opened, see
        # open_software_sources().  Building it here reads the APT
        # configuration and runs gpg on every keyring, which must not delay
        # the start of the application.

        self.page_stack.set_visible_child_name(starting_page)
        self.page_stack.connect("notify::visible-child", self.update_back_button_visibility)
        self.page_stack.connect("notify::visible-child", self.update_search_button)
        self.update_back_button_visibility(self.page_stack)
        self.update_search_button(self.page_stack)

        self.addons_listbox = self.builder.get_object("box_addons")
        self.addons_listbox.set_header_func(list_header_func, None)

        self.addons_page = self.builder.get_object("addons_page")
        self.addons_content = self.builder.get_object("addons_content_frame")
        self.addons_spinner = self.builder.get_object("addons_spinner")
        self.package_details_listbox = self.builder.get_object("package_details_listbox")

        self.app_list_stack = self.builder.get_object("app_list_stack")
        self.app_list_stack.connect("draw", allocate_outgoing_page)

        self.flatpak_details_vgroup = XApp.VisibilityGroup.new(True, True,
            (
                self.builder.get_object("branch_row"),
                self.builder.get_object("remote_row")
            )
        )

        self.screenshot_controls_vgroup = XApp.VisibilityGroup.new(False, True,
            [
                self.builder.get_object("previous_ss_button"),
                self.builder.get_object("next_ss_button"),
            ]
        )

        self.search_tool_item = self.builder.get_object("search_tool_item")

        self.flowbox_featured = None
        self.flowbox_top_rated = None
        self.banner_tile = None
        self.banner_stack = None
        self.banner_dots_box = None
        self.banner_slideshow_timeout_id = 0

        self.package_type_store = Gtk.ListStore(int, str, str, str, object) # index, label, summary, icon-name, remotename, pkginfo

        box = Gtk.CellAreaBox(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        cell = Gtk.CellRendererPixbuf(stock_size=Gtk.IconSize.BUTTON)
        box.pack_start(cell, False, False, True)
        box.add_attribute(cell, "icon-name", PACKAGE_TYPE_COMBO_ICON_NAME)
        cell = Gtk.CellRendererText(xalign=0.0)
        box.pack_start(cell, False, False,  True)
        box.add_attribute(cell, "text", PACKAGE_TYPE_COMBO_LABEL)

        self.package_type_combo = NonScrollingComboBox(box)
        self.package_type_combo.set_model(self.package_type_store)
        self.package_type_combo.show_all()
        self.package_type_combo_container = self.builder.get_object("package_type_combo_container")
        self.package_type_combo_container.pack_start(self.package_type_combo, True, True, 0)
        self.single_version_package_type_box = self.builder.get_object("single_version_package_type_box")
        self.single_version_package_type_icon = self.builder.get_object("single_version_package_type_icon")
        self.single_version_package_type_label = self.builder.get_object("single_version_package_type_label")

        review_breakdown_grid = self.builder.get_object("review_breakdown_grid")
        self.star_bars = []

        for i in range(5, 0, -1):
            bar = SaneProgressBar()
            review_breakdown_grid.attach(bar, 1, i - 1, 1, 1)
            self.star_bars.append(bar)

        self.screenshot_stack = self.builder.get_object("screenshot_stack")
        self.screenshot_stack.connect("draw", allocate_outgoing_page)

        self.select_cursor = Gdk.Cursor.new_from_name(Gdk.Display.get_default(), "pointer")
        self.screenshot_window = None

        self.builder.get_object("previous_ss_button").connect("clicked", self.navigate_screenshot, Gtk.DirectionType.TAB_BACKWARD)
        self.builder.get_object("next_ss_button").connect("clicked", self.navigate_screenshot, Gtk.DirectionType.TAB_FORWARD)
        self.ss_swipe_handler = Gtk.GestureSwipe.new(self.screenshot_stack)
        self.ss_swipe_handler.connect("swipe", self.screenshot_stack_swiped, self.screenshot_stack)
        self.ss_swipe_handler.set_propagation_phase(Gtk.PropagationPhase.NONE)

        # This is only for the screenshot stack at the moment, as I can't get key events from the stack, even
        # with an event controller.
        self.main_window.connect("key-press-event", self.on_window_key_press)

        self.searchentry.grab_focus()

        box = self.builder.get_object("box_subcategories")

        self.subcat_flowbox = Gtk.FlowBox(homogeneous=True)
        self.subcat_flowbox.set_min_children_per_line(1)
        self.subcat_flowbox.set_max_children_per_line(4)
        self.subcat_flowbox.set_row_spacing(0)
        self.subcat_flowbox.set_column_spacing(0)

        box.pack_start(self.subcat_flowbox, True, True, 0)
        self.subcat_flowbox.connect("child-activated", self.on_subcategory_selected)

    def refresh_cache(self):
        if self.operations.jobs:
            self.refresh_pending = True
            return
        if not self.can_leave_sources(self.refresh_cache):
            return
        self.discard_preview()
        self.refresh_pending = False
        self.page_stack.set_visible_child_name(self.PAGE_LOADING)
        self.add_categories()
        self.installer.init(self.on_installer_ready)

    def on_prefs_clicked(self, widget, data=None):
        if not self.can_leave_sources(self.on_prefs_clicked, widget, data):
            return
        if self.prefs_widget is None:
            self.prefs_widget = prefs.PrefsWidget(self.prefs_warning_box)
            self.prefs_box.pack_start(self.prefs_widget, True, True, 0)
            self.prefs_box.show_all()

        self.previous_page = self.PAGE_LANDING
        self.search_tool_item.set_sensitive(False)
        self.back_button.set_sensitive(True)
        self.page_stack.set_visible_child_name(self.PAGE_PREFS)

    def on_refresh_cache_clicked(self, widget, data=None):
        self.refresh_cache()

    def _on_update_button_clicked(self, button):
        if self._update_available_count > 0:
            self.on_menu_button_clicked(button, self._update_submenu)
        else:
            self.on_apt_refresh_clicked(button)

    def _set_update_button_icon(self, n_updates):
        if n_updates <= 0:
            icon_name = "update-none-symbolic"
        elif self._high_priority_update:
            icon_name = "update-high-symbolic"
        else:
            icon_name = "update-medium-symbolic"
        self._update_button_icon.set_from_icon_name(icon_name, Gtk.IconSize.BUTTON)
        if self.update_button.get_image() is not self._update_button_icon:
            self.update_button.set_image(self._update_button_icon)
        self.update_button.set_tooltip_text(_("Updates"))

    def _set_update_button_loading(self):
        # The header button shows its own spinner while the check runs, so it
        # never blocks or waits for the page content.
        if self._update_button_spinner is not None:
            return
        spinner = Gtk.Spinner(active=True, visible=True)
        spinner.set_size_request(16, 16)
        self._update_button_spinner = spinner
        self.update_button.set_image(spinner)
        self.update_button.set_tooltip_text(_("Checking for updates..."))

    def _clear_update_button_loading(self):
        spinner = self._update_button_spinner
        if spinner is None:
            return
        spinner.stop()
        self._update_button_spinner = None

    def _count_all_upgradable(self):
        """Returns (count, APT package names) of upgradable packages.

        This runs in a worker thread - it must not touch widgets.  It reads the
        existing package caches and never refreshes the package lists.
        """
        apt_names = []
        try:
            import apt as _apt_mod
            cache = _apt_mod.Cache()
            apt_names = [pkg.name for pkg in cache if pkg.is_upgradable]
        except Exception as e:
            print("MintInstall: could not count APT upgradable packages:", e)

        fp_pkginfos = []
        try:
            if self.installer.have_flatpak:
                fp_pkginfos = self.installer.list_updated_flatpak_pkginfos()
        except Exception as e:
            print("MintInstall: could not count Flatpak upgradable packages:", e)

        return len(apt_names) + len(fp_pkginfos), apt_names, fp_pkginfos

    def _start_update_check(self):
        self._refresh_update_button_state()
        return False

    def _refresh_update_button_state(self):
        # Keep the button disabled until the check is done, so it can't be
        # triggered before we know the update state.
        self.update_button.set_sensitive(False)

        if self._update_check_running:
            return

        self._update_check_running = True
        self._set_update_button_loading()

        def _worker():
            result = (0, [], [])
            try:
                result = self._count_all_upgradable()
            except Exception as e:
                print("MintInstall: could not check for updates:", e)
            GLib.idle_add(self._apply_update_button_state, result)
        t = threading.Thread(target=_worker, daemon=True)
        t.start()

    def _apply_update_button_state(self, result):
        n_updates, upgradable_names, fp_pkginfos = result
        self.available_updates = [self.apt_info(name) for name in upgradable_names] + list(fp_pkginfos)
        self._update_check_running = False
        self._update_available_count = n_updates
        self._high_priority_update = any(
            name in ("linux-image-amd64", "linux-image-arm64")
            for name in upgradable_names
        )
        self._upgradable_hashes = set("apt:" + name for name in upgradable_names)
        self._upgradable_hashes.update(pkg.pkg_hash for pkg in fp_pkginfos)
        self._clear_update_button_loading()
        self._set_update_button_icon(n_updates)
        self._sync_upgradable_to_installed_category(upgradable_names, fp_pkginfos)
        self.update_button.set_sensitive(True)
        return False

    def _is_pkginfo_upgradable(self, pkginfo):
        if pkginfo is None:
            return False
        try:
            return pkginfo.pkg_hash in self._upgradable_hashes
        except AttributeError:
            return False

    def _sync_upgradable_to_installed_category(self, upgradable_names, fp_pkginfos):
        # Rebuild the installed list from the packages MintInstall knows about,
        # plus everything that has a pending update right now.  Rebuilding (and
        # not just appending) means apps disappear again as soon as their update
        # is applied, and deduplicating by pkg_hash keeps a single entry when an
        # app is both installed here and upgradable.
        try:
            pkginfos = []
            seen = set()

            hashes = list(self._installed_pkg_hashes)
            for name in upgradable_names:
                hashes.append("apt:" + name)
            for pkginfo in fp_pkginfos:
                hashes.append(pkginfo.pkg_hash)

            for pkg_hash in hashes:
                if pkg_hash in seen:
                    continue
                try:
                    pkginfo = self.installer.cache[pkg_hash]
                except KeyError:
                    continue
                seen.add(pkg_hash)
                pkginfos.append(pkginfo)

            self.installed_category.pkginfos = pkginfos
        except Exception as e:
            print("MintInstall: _sync_upgradable_to_installed_category error:", e)

        self._refresh_installed_view()

    def _refresh_installed_view(self):
        if not self.gui_ready:
            return
        if self.current_category == self.installed_category \
                and self.page_stack.get_visible_child_name() == self.PAGE_LIST:
            self.show_packages(self.installed_category.pkginfos, from_search=False)
        else:
            self.update_conditional_widgets()

    def on_apt_refresh_clicked(self, widget, data=None):
        if not self.can_leave_sources(self.on_apt_refresh_clicked, widget, data):
            return
        self.update_button.set_sensitive(False)

        # Keep the refresh visible while PackageKit updates the APT lists.
        self.page_stack.set_visible_child_name(self.PAGE_GENERATING_CACHE)

        def _do_refresh():
            try:
                import gi
                gi.require_version('PackageKitGlib', '1.0')
                from gi.repository import PackageKitGlib as pk
                client = pk.Task()
                client.refresh_cache_sync(False, None, lambda *a: None, None)
            except Exception as e:
                print("MintInstall: apt refresh error:", e)
            GLib.idle_add(self._on_apt_refresh_done)

        t = threading.Thread(target=_do_refresh, daemon=True)
        t.start()

    def _on_apt_refresh_done(self):
        self._refresh_update_button_state()
        if self.installer.have_flatpak:
            self.installer.refresh_remotes(self.installer.cache.flatpak_remote_infos, self.refresh_cache)
        else:
            self.refresh_cache()
        return False

    def on_update_all_clicked(self, widget, data=None):
        packages = [pkg for pkg in self.available_updates
                    if not self.operations.contains(pkg.pkg_hash)]
        for prefix in ("apt:", "fp:"):
            batch = [pkg for pkg in packages if pkg.pkg_hash.startswith(prefix)]
            if batch:
                self.queue_updates(batch, bulk=True)

    def on_single_update_clicked(self, button):
        self.update_single_package(self.current_pkginfo)

    def update_single_package(self, pkginfo):
        if pkginfo and not self.operations.contains(pkginfo.pkg_hash):
            self.queue_updates([pkginfo])

    def queue_updates(self, packages, bulk=False):
        flatpak = packages[0].pkg_hash.startswith("fp:")
        busy = self.operations.head(flatpak) is not None
        if self.current_pkginfo in packages:
            self.discard_preview()

        def finished(error=None):
            if error and not isinstance(error, (AuthorizationCancelled, DownloadCancelled)):
                dialogs.show_error(str(error), self.main_window)
            self.refresh_pending = True
            if self.operations.jobs and self.current_pkginfo in packages:
                self.show_package(self.current_pkginfo, self.previous_page)
            self.refresh_if_pending()

        if flatpak:
            task = None

            def prepare(job, ready, done):
                nonlocal task

                def failed(result):
                    done()
                    finished(result.error_message)

                def selected(result):
                    nonlocal task
                    task = result
                    task.parent_window = self.main_window
                    if task.info_ready_status != task.STATUS_OK:
                        task.cancel()
                        failed(task)
                    elif (self.download_blocked(task.download_size > 0)
                          or not self.confirm_changes(changes_for(task), task)):
                        task.cancel()
                        done()
                        finished()
                    else:
                        ready()

                # Preview this update without touching the currently running update task.
                task = installer.InstallerTask(None, self.installer, selected, failed,
                                               None, None, None, None, use_mainloop=True,
                                               parent_window=self.main_window)
                task.type = task.UPDATE_TASK
                task.initial_refs_to_update = [pkg.refid for pkg in packages]
                installer._flatpak.select_updates(task)

            def start(job, done):
                self.run_flatpak_job(job, task, done, finished)

        else:
            from gi.repository import PackageKitGlib as pk
            names = [pkg.name for pkg in packages]
            targets = []

            def resolve(refresh=False):
                client = pk.Client()
                if refresh:
                    client.refresh_cache(False, None, lambda *args: None, None)
                from pk_transaction import checked
                result = checked(client.get_updates(pk.FilterEnum.NONE, None, lambda *args: None, None))
                targets[:] = [pkg.get_id() for pkg in result.get_package_array()
                              if pkg.get_name() in names or "%s:%s" % (pkg.get_name(), pkg.get_arch()) in names]

            def prepare(job, ready, done):
                def preview():
                    if busy:
                        return apt_preview("update", names)
                    resolve(refresh=bulk)
                    if not targets:
                        return [], False
                    from pk_transaction import transaction
                    return transaction("update", targets)

                def approved(changes, remote):
                    if not changes or self.download_blocked(remote) or not self.confirm_changes(changes):
                        done()
                        finished()
                        return
                    if busy:
                        job.confirmed_changes = set(changes)
                    ready()

                self.prepare_apt_job(preview, approved, done, finished)

            def start(job, done):
                def execute():
                    if targets:
                        self.run_apt_job(job, targets, done, finished, autoremove=True)
                    else:
                        done()
                        finished()

                if busy:
                    def resolve_targets():
                        resolve()
                        return ()

                    self.prepare_apt_job(resolve_targets, execute, done, finished)
                else:
                    execute()

        self.operations.add(packages, start, "update", prepare)

    @staticmethod
    def compare_activity_tiles(left, right):
        # Preserve enqueue order within both groups, including batch updates.
        if left.active != right.active:
            return -1 if left.active else 1
        return left.queue_index - right.queue_index

    def mark_activity_tile(self, tile):
        job = self.operations.find(tile.pkginfo.pkg_hash)
        active = job and job.current is not None and tile.pkginfo.pkg_hash == job.current.pkg_hash
        tile.installed_mark.set_from_icon_name(
            "media-playback-start-symbolic" if active else "appointment-soon-symbolic",
            Gtk.IconSize.MENU)
        tile.installed_mark.set_tooltip_text(_("In progress") if active else _("Queued"))
        tile.installed_mark.show()
        bar = tile.builder.get_object("activity_progress")
        row = tile.builder.get_object("review_box")
        row.set_hexpand(bool(active))
        row.set_halign(Gtk.Align.FILL if active else Gtk.Align.END)
        tile.active = bool(active)
        bar.set_visible(tile.active)
        if active:
            if job.percentage < 0:
                bar.pulse()
            else:
                bar.set_fraction(job.percentage / 100)

    def _run_autoremove(self, session):
        """Best-effort cleanup in the update worker, before releasing the queue."""
        try:
            import apt
            from gi.repository import PackageKitGlib as pk
            names = {pkg.name for pkg in apt.Cache()
                     if pkg.is_installed and pkg.is_auto_removable}
            if names:
                resolved = pk.Task().resolve_sync(pk.FilterEnum.INSTALLED, sorted(names),
                                                  None, lambda *args: None, None)
                ids = [pkg.get_id() for pkg in resolved.get_package_array()
                       if pkg.get_name() in names]
                if ids:
                    session.run("remove", ids)
        except Exception as error:
            print("MintInstall: autoremove failed, continuing:", error)

    def on_appstream_changed(self, installer):
        for tile in self.picks_tiles:
            tile.repopulate_tile()
        if self.banner_tile is not None:
            self.banner_tile.repopulate_tile()

    def on_installer_ready(self):
        if self.page_stack.get_visible_child_name() != self.PAGE_SOURCES:
            self.page_stack.set_visible_child_name(self.PAGE_LOADING)
        try:
            self.process_matching_packages()

            self.apply_aliases()

            if self.review_cache is None:
                self.review_cache = reviews.ReviewCache()
                self.review_cache.connect("reviews-updated", self.load_landing_apps)
            self.load_landing_apps()
            self.load_categories_on_landing()

            self.sync_installed_apps()
            self.update_conditional_widgets()

            GLib.idle_add(self.finished_loading_packages)

            # Can take some time, don't block for it (these are categorizing packages based on apt info, not our listings)
            GLib.idle_add(self.process_unmatched_packages)

            housekeeping.run()

            self.print_startup_time()
        except Exception as e:
            print("Loading error: %s" % e)
            traceback.print_tb(e.__traceback__)
            GLib.idle_add(self.refresh_cache)

    def print_startup_time(self):
        end_time = time.time()
        print('Mintinstall startup took %0.3f ms' % ((end_time - self.start_time) * 1000.0,))

    def landing_package(self, name):
        if not name.startswith("flatpak:"):
            return self.installer.find_pkginfo(name, installer.PKG_TYPE_APT)

        app_id = name.split(":", 1)[1]
        if app_id in DEB_EQUIVS:
            apt = self.installer.find_pkginfo(DEB_EQUIVS[app_id], installer.PKG_TYPE_APT)
            if apt:
                return apt
        flatpak = self.installer.find_pkginfo(app_id, installer.PKG_TYPE_FLATPAK)
        return flatpak if flatpak and flatpak.verified else None

    @print_timing
    def load_banner(self):
        """
        Load and configure the banner display with navigation controls.
        The banner shows featured applications in a slideshow format.
        """
        # Get the main banner container
        box = self.builder.get_object("box_banner")

        # Clear existing content
        for child in box.get_children():
            child.destroy()

        # Setup main container and stack
        overlay = Gtk.Overlay()
        box.pack_start(overlay, True, True, 0)

        self.banner_stack = Gtk.Stack()
        self.banner_stack.connect("draw", allocate_outgoing_page)
        self.banner_stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        self.banner_stack.set_transition_duration(BANNER_TIMER)
        overlay.add(self.banner_stack)

        # Create navigation buttons
        left_arrow = Gtk.Button()
        right_arrow = Gtk.Button()
        left_image = Gtk.Image.new_from_icon_name("xsi-go-previous-symbolic", Gtk.IconSize.SMALL_TOOLBAR)
        right_image = Gtk.Image.new_from_icon_name("xsi-go-next-symbolic", Gtk.IconSize.SMALL_TOOLBAR)

        # Setup button styling
        button_style_override = """
            button {
                background-color: transparent;
                border: none;
                padding: 0;
                margin: 0;
                min-height: 16px;
                min-width: 16px;
            }
            button:hover image {
                color: rgb(255, 255, 255);               
            }
            button image {
                color: rgba(255, 255, 255, 0.6);
            }
        """
        css_provider = Gtk.CssProvider()
        css_provider.load_from_data(str.encode(button_style_override))

        # Apply styling to navigation elements
        for widget in (left_arrow, right_arrow, left_image, right_image):
            context = widget.get_style_context()
            context.add_provider(css_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        # Configure navigation buttons
        left_arrow.add(left_image)
        right_arrow.add(right_image)

        for button in (left_arrow, right_arrow):
            button.set_relief(Gtk.ReliefStyle.NONE)

        # Set navigation directions
        left_arrow.direction = -1
        right_arrow.direction = 1

        # Connect button signals
        left_arrow.connect("clicked", self.on_arrow_clicked, self.banner_stack)
        right_arrow.connect("clicked", self.on_arrow_clicked, self.banner_stack)

        # Create dots container (centered)
        self.banner_dots_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,
                                       spacing=4,
                                       halign=Gtk.Align.CENTER,
                                       valign=Gtk.Align.CENTER)

        # Create a background frame for navigation
        dots_frame = Gtk.EventBox()
        dots_frame.set_name("dots-frame")
        
        # Add CSS styling for the frame
        frame_box_css = """
            #dots-frame {
                background-color: rgba(0, 0, 0, 0.25);
                border-radius: 12px;
            }
        """
        css_provider = Gtk.CssProvider()
        css_provider.load_from_data(frame_box_css.encode())
        dots_frame.get_style_context().add_provider(css_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        
        # Create navigation container with arrows and dots
        nav_container = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,
                                spacing=8,
                                halign=Gtk.Align.CENTER,
                                valign=Gtk.Align.CENTER)
        
        # Add padding around navigation
        nav_container.set_margin_start(7)
        nav_container.set_margin_end(7)
        nav_container.set_margin_top(4)
        nav_container.set_margin_bottom(4)
        
        # Pack everything together
        nav_container.pack_start(left_arrow, False, False, 0)
        nav_container.pack_start(self.banner_dots_box, True, False, 0)
        nav_container.pack_start(right_arrow, False, False, 0)
        
        dots_frame.add(nav_container)
        
        frame_container = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,
                                  halign=Gtk.Align.END,
                                  valign=Gtk.Align.END,
                                  margin_bottom=7,
                                  margin_right=8)
        frame_container.pack_start(dots_frame, True, False, 0)
        overlay.add_overlay(frame_container)

        self.dots = []
        self.current_dot_index = 0

        # Load featured applications
        json_array = json.load(open("/usr/share/linuxmint/mintinstall/featured/featured.json", "r"))
        random.shuffle(json_array)

        selected_apps = set()
        num_selected = 0

        # Process featured applications
        for app_json in json_array:
            if num_selected >= 5:
                break

            name = app_json["name"]
            background = app_json["background"]
            color = app_json["text_color"]

            pkginfo = self.landing_package(name)
            name = name.replace("flatpak:", "", 1)  # Keep the original artwork filename.

            if pkginfo is None or pkginfo.pkg_hash in selected_apps:
                continue

            is_flatpak = pkginfo.pkg_hash.startswith("fp:")
            selected_apps.add(pkginfo.pkg_hash)
            num_selected += 1

            flowbox = Gtk.FlowBox()
            flowbox.set_min_children_per_line(1)
            flowbox.set_max_children_per_line(1)
            flowbox.set_row_spacing(0)
            flowbox.set_column_spacing(0)
            flowbox.set_homogeneous(True)
            flowbox.connect("child-activated", self.on_flowbox_child_activated, self.PAGE_LANDING)

            tile = BannerTile(pkginfo, self.installer, name, background, color, is_flatpak, app_json, self.on_banner_clicked)
            flowbox.insert(tile, -1)
            flowbox.show_all()
            self.banner_stack.add_named(flowbox, str(len(self.banner_stack.get_children())))

            # Create dot indicator
            dot = Gtk.DrawingArea()
            dot.set_size_request(10, 10)
            dot.index = len(self.dots)  # Store index as a property
            dot.connect("draw", self.draw_dot)
            self.dots.append(dot)
            self.banner_dots_box.pack_start(dot, False, False, 0)

        # Display the banner
        box.show_all()
        self.update_dots(0)
        self.start_slideshow_timer()

    def draw_dot(self, widget, cr):
        """
        Draw a circular dot indicator with outline
        """
        # Get the dot's dimensions
        width = widget.get_allocated_width()
        height = widget.get_allocated_height()
        
        # Calculate center and radius
        center_x = width / 2
        center_y = height / 2
        radius = min(width, height) / 2 - 1
        
        # Draw outline circle
        cr.set_line_width(1)
        cr.arc(center_x, center_y, radius, 0, 2 * math.pi)
        cr.set_source_rgba(0, 0, 0, 0.25)  # Semi-transparent black outline
        cr.stroke_preserve()
        
        # Fill circle
        if widget.index == self.current_dot_index:
            cr.set_source_rgba(1, 1, 1, 1)  # Active dot: solid white
        else:
            cr.set_source_rgba(1, 1, 1, 0.40) # Inactive dot: semi-transparent white
        
        cr.fill()
        return False

    def update_dots(self, current_index):
        """
        Update the appearance of dots based on the current banner index
        """
        self.current_dot_index = current_index
        for dot in self.dots:
            dot.queue_draw()

    def on_arrow_clicked(self, button, banner_stack):
        current_index = int(self.banner_stack.get_visible_child_name())
        direction = getattr(button, "direction", 1)

        if direction == 1:  # next
            self.banner_stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT)
            new_index = (current_index + 1) % len(self.banner_stack.get_children())
        else:  # previous
            self.banner_stack.set_transition_type(Gtk.StackTransitionType.SLIDE_RIGHT)
            new_index = (current_index - 1) % len(self.banner_stack.get_children())
            
        self.banner_stack.set_visible_child_name(str(new_index))
        self.update_dots(new_index)
        self.start_slideshow_timer()

    def start_slideshow_timer(self):
        self.stop_slideshow_timer()
        if self.banner_stack and len(self.banner_stack.get_children()) > 1:
            self.banner_slideshow_timeout_id = GLib.timeout_add_seconds(5, self.on_slideshow_timeout)

    def stop_slideshow_timer(self):
        if self.banner_slideshow_timeout_id > 0:
            GLib.source_remove(self.banner_slideshow_timeout_id)
            self.banner_slideshow_timeout_id = 0

    def on_slideshow_timeout(self):
        current_index = int(self.banner_stack.get_visible_child_name())
        self.banner_stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT)
        new_index = (current_index + 1) % len(self.banner_stack.get_children())
        self.banner_stack.set_visible_child_name(str(new_index))
        self.update_dots(new_index)
        return True

    def on_banner_clicked(self, button, pkginfo):
        self.show_package(pkginfo, self.PAGE_LANDING)

    @print_timing
    def load_top_rated(self):
        box = self.builder.get_object("box_top_rated")

        label = self.builder.get_object("label_top_rated")
        label.set_text(_("Top Rated"))
        label.show()

        if self.flowbox_top_rated is None:
            flowbox = Gtk.FlowBox()
            flowbox.set_min_children_per_line(3)
            flowbox.set_max_children_per_line(3)
            flowbox.set_row_spacing(0)
            flowbox.set_column_spacing(0)
            flowbox.set_homogeneous(False)
            flowbox.connect("child-activated", self.on_flowbox_child_activated, self.PAGE_LANDING)
            flowbox.connect("selected-children-changed", self.navigate_flowbox, self.builder.get_object("scrolledwindow_landing"))
            self.flowbox_top_rated = flowbox
            box.add(flowbox)

        for child in self.flowbox_top_rated:
            child.destroy()

        apps = []
        for info in (self.all_category.pkginfos + self.flatpak_category.pkginfos):
            if info.refid == "" or info.refid.startswith("app"):
                if not info.verified:
                    continue
                if info.pkg_hash.startswith("fp:") and self.get_deb_for_flatpak(info):
                    continue

                if info.name != self.banner_app_name and info.name not in self.featured_app_names:
                    if info.get_icon(imaging.FEATURED_ICON_SIZE) is not None:
                        apps.append(info)
        apps = self.sort_packages(apps, attrgetter("installed", "score_desc", "name"), check_installed=True)
        apps = apps[0:30]
        random.shuffle(apps)

        size_group = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
        for pkginfo in apps:
            if self.review_cache and pkginfo.verified:
                review_info = self.review_cache[pkginfo.name]
            else:
                review_info = None
            tile = PackageTile(pkginfo, self.installer, show_package_type=True, review_info=review_info,
                           upgradable=self._is_pkginfo_upgradable(pkginfo))
            size_group.add_widget(tile)
            self.flowbox_top_rated.insert(tile, -1)
            self.picks_tiles.append(tile)
        box.show_all()

    @print_timing
    def load_featured(self):
        box = self.builder.get_object("box_featured")

        label = self.builder.get_object("label_featured")
        label.set_text(_("Featured"))
        label.show()

        if self.flowbox_featured is None:
            flowbox = Gtk.FlowBox()
            flowbox.set_min_children_per_line(3)
            flowbox.set_max_children_per_line(3)
            flowbox.set_row_spacing(0)
            flowbox.set_column_spacing(0)
            flowbox.set_homogeneous(False)
            flowbox.connect("child-activated", self.on_flowbox_child_activated, self.PAGE_LANDING)
            flowbox.connect("selected-children-changed", self.navigate_flowbox, self.builder.get_object("scrolledwindow_landing"))
            self.flowbox_featured = flowbox
            box.add(flowbox)

        for child in self.flowbox_featured:
            child.destroy()

        apps = []
        featured_list = self.file_to_array("/usr/share/linuxmint/mintinstall/categories/picks.list")
        for name in featured_list:
            pkginfo = self.landing_package(name)
            if pkginfo is None or pkginfo in apps:
                continue
            if pkginfo.name == self.banner_app_name:
                continue
            if self.installer.pkginfo_is_installed(pkginfo):
                continue
            if pkginfo.refid == "" or pkginfo.refid.startswith("app"):
                apps.append(pkginfo)

        random.shuffle(apps)
        apps = apps[0:9]

        size_group = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
        self.featured_app_names = []
        for pkginfo in apps:
            if self.review_cache and pkginfo.verified:
                review_info = self.review_cache[pkginfo.name]
            else:
                review_info = None
            tile = PackageTile(pkginfo, self.installer, show_package_type=True, review_info=review_info,
                           upgradable=self._is_pkginfo_upgradable(pkginfo))
            # Wrapped labels make the landing page reserve extra lines
            # even when the three-column flowbox ellipsizes them.
            tile.package_label.set_line_wrap(False)
            tile.package_summary.set_line_wrap(False)
            size_group.add_widget(tile)
            self.flowbox_featured.insert(tile, -1)
            self.picks_tiles.append(tile)
            self.featured_app_names.append(pkginfo.name)
        box.show_all()

    @print_timing
    def load_categories_on_landing(self):
        box = self.builder.get_object("box_categories")
        for child in box.get_children():
            child.destroy()

        label = self.builder.get_object("label_categories_landing")
        label.set_text(_("Categories"))
        label.show()

        flowbox = Gtk.FlowBox()
        flowbox.set_min_children_per_line(4)
        flowbox.set_max_children_per_line(4)
        flowbox.set_row_spacing(0)
        flowbox.set_column_spacing(0)
        flowbox.set_homogeneous(True)
        flowbox.connect("selected-children-changed", self.navigate_flowbox, self.builder.get_object("scrolledwindow_landing"))

        for name in sorted(self.root_categories.keys()):
            category = self.root_categories[name]
            button = CategoryButton(category)
            button.connect("clicked", self.category_button_clicked, category)
            flowbox.insert(button, -1)

        if self.installer.list_flatpak_remotes():
            # Add flatpaks
            button = CategoryButton(self.flatpak_category)
            button.connect("clicked", self.category_button_clicked, self.flatpak_category)
            flowbox.insert(button, -1)

        button = CategoryButton(self.all_category)
        button.connect("clicked", self.category_button_clicked, self.all_category)
        flowbox.insert(button, -1)

        box.pack_start(flowbox, True, True, 0)
        box.show_all()

    def load_landing_apps(self, rcache=None):
        self.picks_tiles = []
        self.load_banner()
        self.load_featured()
        self.load_top_rated()

    def can_leave_sources(self, navigate, *args):
        if self.sources_page is None or self.page_stack.get_visible_child_name() != self.PAGE_SOURCES:
            return True

        def resume_after_save():
            # Refresh on return to the home page without losing the requested destination.
            self.refresh_pending = True
            navigate(*args)

        if not self.sources_page.confirm_leave(resume_after_save):
            return False
        self.search_tool_item.set_sensitive(True)
        return True

    def open_software_sources(self, _widget):
        if self.page_stack.get_visible_child_name() == self.PAGE_SOURCES:
            return
        # Shows the APT repositories and their signing keys in this window.
        # Saving asks for authorization (pkexec) only when it is needed.
        if self.sources_page is None:
            # Deferred from create_window(): reading the sources and describing
            # the keyrings with gpg is slow and only needed on this page.
            self.sources_page = apt_sources.SourcesPage()
            self.sources_page.connect("saved", self.on_sources_saved)
            self.page_stack.add_named(self.sources_page, self.PAGE_SOURCES)
        else:
            self.sources_page.reload()
        self.previous_page = self.PAGE_LANDING
        self.search_tool_item.set_sensitive(False)
        self.back_button.set_sensitive(True)
        self.page_stack.set_visible_child_name(self.PAGE_SOURCES)

    def on_sources_saved(self, dialog):
        self.refresh_cache()

    def should_show_pkginfo(self, pkginfo):
        if pkginfo is None:
            return False
        if pkginfo.pkg_hash.startswith("apt"):
            return True

        if not self.settings.get_boolean(prefs.ALLOW_UNVERIFIED_FLATPAKS):
            return pkginfo.verified

        return pkginfo.refid.startswith("app/")

    def update_conditional_widgets(self):
        self.update_search_button(self.page_stack)

        if not self.gui_ready:
            self.installed_menuitem.set_sensitive(False)
            return

        sensitive = len(self.installed_category.pkginfos) > 0 \
                    and not ((self.page_stack.get_visible_child_name() == self.PAGE_LIST) \
                    and (self.current_category == self.installed_category))

        self.installed_menuitem.set_sensitive(sensitive)

    def update_search_button(self, stack, _property=None):
        in_category = (self.search_category is not None
                       and stack.get_visible_child_name() in (self.PAGE_LIST, self.PAGE_SEARCHING))

        self.subsearch_toggle.set_visible(in_category)
        self.search_button.set_visible(not in_category)
        self.subsearch_toggle.set_sensitive(self.gui_ready)
        self.search_button.set_sensitive(self.gui_ready)

    def refresh_if_pending(self):
        if self.refresh_pending and not self.operations.jobs:
            self.stop_progress_pulse()
            self.refresh_cache()

    def update_activity_widgets(self):
        num_tasks = len(self.operations.jobs)
        if not num_tasks:
            if self.background:
                GLib.idle_add(self.quit_if_background)
            elif self.refresh_pending:
                GLib.idle_add(self.refresh_if_pending)

        if num_tasks > 0:
            self.active_tasks_button.show()

            count = len(self.operations.packages())
            text = gettext.ngettext("%d package in progress or queued",
                                    "%d packages in progress or queued", count) % count

            self.active_tasks_button.set_tooltip_text(text)
            self.active_tasks_spinner.start()
        else:
            self.active_tasks_button.hide()
            self.active_tasks_spinner.stop()

        if self.current_pkginfo and self.page_stack.get_visible_child_name() == self.PAGE_DETAILS:
            self.show_operation(self.current_pkginfo)
        if not num_tasks:
            XApp.set_window_progress(self.main_window, 0)

        if self.current_category == self.active_tasks_category \
                                    and self.page_stack.get_visible_child_name() == self.PAGE_LIST:
            self.show_active_tasks() # Refresh the view, remove old items

    def update_state(self, pkginfo):
        self.update_activity_widgets()

        installed_packages = self.settings.get_strv(prefs.INSTALLED_APPS)
        if self.installer.pkginfo_is_installed(pkginfo):
            if pkginfo.pkg_hash not in installed_packages:
                installed_packages.append(pkginfo.pkg_hash)
                if pkginfo not in self.installed_category.pkginfos:
                    self.installed_category.pkginfos.append(pkginfo)
        else:
            if pkginfo.pkg_hash in installed_packages:
                installed_packages.remove(pkginfo.pkg_hash)
                for iter_package in self.installed_category.pkginfos:
                    if iter_package.pkg_hash == pkginfo.pkg_hash:
                        self.installed_category.pkginfos.remove(iter_package)

        self.settings.set_strv(prefs.INSTALLED_APPS, installed_packages)
        self._installed_pkg_hashes = list(installed_packages)

        if self.current_pkginfo is not None and self.current_pkginfo.pkg_hash == pkginfo.pkg_hash:
            # flatpaks added by flatpakref files auto-remove their remotes when uninstalled
            # (this doesn't apply to flatpakref files that were refs off of an already-existing
            # remote - like those installed from flathub, for instance.)  So, we can't assume
            # the remote still exists, and will get errors if we try to display the app.  We will
            # just remove it from the cache at this point.
            can_show = False
            if pkginfo.pkg_hash.startswith("f"):
                remotes = self.installer.list_flatpak_remotes()
                for remote in remotes:
                    if remote.name == pkginfo.remote:
                        can_show = True
                        break
            else:
                can_show = True

            if can_show:
                if self.recursion_buster:
                    self.recursion_buster = False
                    return
                self.show_package(self.current_pkginfo, self.previous_page)
            else:
                del self.installer.cache[pkginfo.pkg_hash]
                self.previous_page = self.PAGE_LANDING
                self.go_back_action()

        for tile in (self.picks_tiles + self.category_tiles):
            if tile.pkginfo == pkginfo:
                tile.refresh_state()

        for tile in self.flowbox_applications.get_children():
            try:
                tile.refresh_state()
            except Exception as e:
                print(e)

    def modernize_installed_list(self, packages):
        """
        We can not rely on just the name of a package to guarantee uniqueness.
        This works for apt but not flatpaks.  So we need to upgrade existing keys
        to store pkg_hashes rather than simple names.
        """
        return_list = []

        for item in packages:
            if item.startswith(("apt:", "fp:")):
                # pkg_hashes start with apt: or fp:, if items have this, they're up-to-date.
                return_list.append(item)
                continue

            # Must be an old one, look it up by name (possibly incorrectly if there have been multiple remotes added)
            pkginfo = self.installer.find_pkginfo(item)

            if pkginfo:
                return_list.append(pkginfo.pkg_hash)
                continue

        return return_list

    def sync_installed_apps(self):
        """ garbage collect any stale packages in this list (uninstalled somewhere else) """

        installed_packages = self.installer.cache.get_manually_installed_packages()
        if not installed_packages:
            installed_packages = self.settings.get_strv(prefs.INSTALLED_APPS)
            installed_packages = self.modernize_installed_list(installed_packages)

        new_installed_packages = []
        for pkg_hash in installed_packages:
            try:
                pkginfo = self.installer.cache[pkg_hash]
            except KeyError:
                continue

            if self.installer.pkginfo_is_installed(pkginfo):
                if pkginfo not in self.installed_category.pkginfos:
                    self.installed_category.pkginfos.append(pkginfo)
                new_installed_packages.append(pkg_hash)
            else:
                try:
                    self.installed_category.pkginfos.remove(pkginfo)
                except ValueError:
                    pass

        self.settings.set_strv(prefs.INSTALLED_APPS, new_installed_packages)
        self._installed_pkg_hashes = new_installed_packages

    def show_installed_apps(self, menuitem):
        self.show_category(self.installed_category)

    def add_screenshots(self, pkginfo):
        self.screenshot_downloader = imaging.ScreenshotDownloader(
            self, pkginfo, self.main_window.get_scale_factor())
        self.screenshot_downloader.start()

    def add_screenshot(self, pkginfo, ss_path, n):
        if pkginfo != self.current_pkginfo:
            return

        if ss_path is not None:
            image = imaging.get_image_for_screenshot(str(ss_path), imaging.SCREENSHOT_WIDTH, imaging.SCREENSHOT_HEIGHT)
            self.pending_screenshots[image] = None
            image.connect("image-loaded", self.on_screenshot_ready, pkginfo, True)
            image.connect("image-failed", self.on_screenshot_ready, pkginfo, False)
            return

        spinner = self.screenshot_stack.get_child_by_name("spinner")
        if spinner:
            spinner.destroy()
        if self.screenshot_stack.get_children():
            return
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, valign=Gtk.Align.CENTER)
        image = Gtk.Image(icon_name="xsi-face-uncertain-symbolic", icon_size=Gtk.IconSize.DIALOG)
        label = Gtk.Label(label=_("No screenshots available"))
        box.pack_start(image, False, False, 0)
        box.pack_start(label, False, False, 0)
        box.show_all()
        self.screenshot_stack.add_named(box, "no-screenshots")
        self.screenshot_stack.get_window().set_cursor(None)

    def on_screenshot_ready(self, image, pkginfo, success):
        if pkginfo != self.current_pkginfo or image not in self.pending_screenshots:
            return
        # Keep the spinner until a decoded image can replace it. Preserve
        # gallery order when two decoder threads finish out of order.
        self.pending_screenshots[image] = success
        while self.pending_screenshots:
            screenshot, loaded = next(iter(self.pending_screenshots.items()))
            if loaded is None:
                break
            del self.pending_screenshots[screenshot]
            if not loaded:
                screenshot.destroy()
                continue
            self.show_screenshot(screenshot)
        if not self.pending_screenshots and not self.screenshot_stack.last:
            self.add_screenshot(pkginfo, None, 0)

    def show_screenshot(self, screenshot):
        spinner = self.screenshot_stack.get_child_by_name("spinner")
        if spinner:
            spinner.destroy()
        placeholder = self.screenshot_stack.get_child_by_name("no-screenshots")
        if placeholder:
            placeholder.destroy()
        n = len(self.screenshot_stack.get_children()) + 1
        self.screenshot_stack.add_named(screenshot, str(n))
        self.screenshot_stack.last = n
        self.screenshot_stack.show_all()
        self.ss_swipe_handler.set_propagation_phase(Gtk.PropagationPhase.BUBBLE)
        self.screenshot_controls_vgroup.set_visible(n > 1)
        self.screenshot_stack.get_window().set_cursor(self.select_cursor)

    def navigate_screenshot(self, button, direction):
        new = current = int(self.screenshot_stack.get_visible_child_name())

        if direction == Gtk.DirectionType.TAB_BACKWARD:
            new = current - 1 if current > 1 else self.screenshot_stack.last
            trans = Gtk.StackTransitionType.SLIDE_RIGHT
        elif direction == Gtk.DirectionType.TAB_FORWARD:
            new = current + 1 if current < self.screenshot_stack.last else 1
            trans = Gtk.StackTransitionType.SLIDE_LEFT

        self.screenshot_stack.set_visible_child_full(str(new), trans)

    def screenshot_stack_swiped(self, handler, vx, vy, stack):
        if vx == 0 and vy == 0:
            if self.screenshot_window is None or not self.screenshot_window.get_visible():
                self.enlarge_screenshot(stack.get_visible_child())
            return

        if vx < 0:
            self.navigate_screenshot(None, Gtk.DirectionType.TAB_FORWARD)
        elif vx > 0:
            self.navigate_screenshot(None, Gtk.DirectionType.TAB_BACKWARD)

    def on_window_key_press(self, stack, event, data=None):
        if self.page_stack.get_visible_child_name() != self.PAGE_DETAILS:
            return Gdk.EVENT_PROPAGATE
        if not self.screenshot_controls_vgroup.get_visible():
            return Gdk.EVENT_PROPAGATE

        got_keyval, keyval = event.get_keyval()
        direction = None

        if got_keyval:
            if keyval in (Gdk.KEY_Left, Gdk.KEY_KP_Left):
                direction = Gtk.DirectionType.TAB_BACKWARD
            elif keyval in (Gdk.KEY_Right, Gdk.KEY_KP_Right):
                direction = Gtk.DirectionType.TAB_FORWARD

        if direction is not None:
            self.navigate_screenshot(None, direction)
            return Gdk.EVENT_STOP

        return Gdk.EVENT_PROPAGATE

    def get_screenshot_source_from_metadata(self, screenshot):
        file = Gio.File.new_for_path(screenshot.icon_string)

        try:
            info = file.query_info("metadata::mintinstall-screenshot-source-url", Gio.FileQueryInfoFlags.NONE, None)
            url = info.get_attribute_string("metadata::mintinstall-screenshot-source-url")
            if url is not None:
                return url
        except GLib.Error as e:
            print("Could not retrieve source metadata for screenshot (%s): %s" % (screenshot.icon_string, e.message))

        return None

    def enlarge_screenshot(self, screenshot):
        source_url = self.get_screenshot_source_from_metadata(screenshot)
        if source_url is not None:
            image_location = source_url
        else:
            image_location = screenshot.icon_string

        if self.screenshot_window is not None:
            if self.screenshot_window.has_image(image_location):
                self.screenshot_window.show_all()
                self.screenshot_window.present()
                return
        else:
            multiple_images = len(self.installer.get_screenshots(self.current_pkginfo)) > 1 or \
                                  self.screenshot_stack.last > 1
            self.screenshot_window = ScreenshotWindow(self.main_window, multiple_images)
            self.screenshot_window.stack.connect("draw", allocate_outgoing_page)
            self.screenshot_window.connect("next-image", self.next_enlarged_screenshot_requested)
            self.screenshot_window.connect("destroy", self.enlarged_screenshot_window_destroyed)

        monitor = Gdk.Display.get_default().get_monitor_at_window(self.main_window.get_window())

        work_area = monitor.get_workarea()
        enlarged = imaging.get_image_for_screenshot(image_location, int(work_area.width * .8), int(work_area.height * .8))
        enlarged.connect("image-loaded", self.enlarged_image_ready, self.screenshot_window)
        enlarged.connect("image-failed", self.enlarged_image_failed, self.screenshot_window)
        return Gdk.EVENT_STOP

    def enlarged_image_ready(self, image, window):
        if window is not self.screenshot_window:
            image.destroy()
            return
        window.add_image(image, image.icon_string)

    def enlarged_image_failed(self, image, window):
        image.destroy()
        if window is not self.screenshot_window:
            return
        window.set_busy(False)
        if not window.any_images():
            window.destroy()

    def enlarged_screenshot_window_destroyed(self, window):
        self.screenshot_window = None

    def next_enlarged_screenshot_requested(self, window, direction):
        if len(self.screenshot_stack.get_children()) < 2:
            self.screenshot_window.destroy()
            return False

        self.navigate_screenshot(None, direction)
        screenshot = self.screenshot_stack.get_visible_child()
        source_url = self.get_screenshot_source_from_metadata(screenshot)

        if source_url is not None:
            image_location = source_url
        else:
            image_location = screenshot.icon_string

        if self.screenshot_window.has_image(image_location):
            self.screenshot_window.show_image(image_location)
            return False

        self.enlarge_screenshot(screenshot)
        return True

    def destroy_screenshot_window(self):
        if self.screenshot_window is not None:
            self.screenshot_window.destroy()
            self.screenshot_window = None

    def category_button_clicked(self, button, category):
        self.show_category(category)

    def on_menu_button_clicked(self, button, menu):
        menu.popup_at_pointer(None)

    def on_subsearch_toggled(self, button):
        self.settings.set_boolean(prefs.SEARCH_IN_CATEGORY, button.get_active())

        self.on_search_entry_activated(self.searchentry)

    def on_search_entry_activated(self, searchentry):
        terms = searchentry.get_text()
        if not terms:
            return

        if self.search_changed_timer > 0:
            GLib.source_remove(self.search_changed_timer)
            self.search_changed_timer = 0

        self.show_search_results(terms)

    def on_entry_text_changed(self, entry):
        if self.search_changed_timer > 0:
            GLib.source_remove(self.search_changed_timer)
            self.search_changed_timer = 0

        self.search_changed_timer = GLib.timeout_add(175, self.on_search_changed, entry)

    def on_search_changed(self, searchentry):
        if self.page_stack.get_visible_child_name() == self.PAGE_SOURCES:
            self.search_changed_timer = 0
            return False
        terms = searchentry.get_text()

        if (terms == "" and self.search_category is not None
                and self.page_stack.get_visible_child_name() in (self.PAGE_LIST, self.PAGE_SEARCHING)):
            self.show_category(self.search_category)
        elif terms != "" and len(terms) >= 3:
            self.show_search_results(terms)

        self.search_changed_timer = 0
        return False

    def set_search_filter(self, checkmenuitem, key):
        self.settings.set_boolean(key, checkmenuitem.get_active())

        terms = self.searchentry.get_text()

        if (self.searchentry.get_text() != ""):
            self.show_search_results(terms)

    def set_package_type_preference(self, radiomenuitem, value):
        if radiomenuitem.get_active():
            self.settings.set_string(prefs.PACKAGE_TYPE_PREFERENCE, value)

            terms = self.searchentry.get_text()
            if terms != "":
                self.show_search_results(terms)

    def on_package_help_clicked(self, button):
        self.package_help_popover.popup()

    def open_about(self, widget):
        dlg = Gtk.AboutDialog()
        dlg.set_transient_for(self.main_window)
        dlg.set_title(_("About"))
        dlg.set_program_name("mintinstall")
        dlg.set_comments(_("Software Manager"))
        try:
            with open('/usr/share/common-licenses/GPL', 'r') as h:
                gpl = h.read()
            dlg.set_license(gpl)
        except Exception as e:
            print(e)

        dlg.set_version("__DEB_VERSION__")
        dlg.set_icon_name("mintinstall")
        dlg.set_logo_icon_name("mintinstall")

        def close(w, res):
            if res == Gtk.ResponseType.CANCEL or res == Gtk.ResponseType.DELETE_EVENT:
                w.hide()
        dlg.connect("response", close)
        dlg.show()

    def export_listing(self, flatpak_only=False):
        if not flatpak_only:
            for filename in os.listdir("/var/lib/apt/lists/"):
                if "i18n" in filename and not filename.endswith("-en"):
                    print("Your APT cache is localized. Please remove all translations first.")
                    print("sudo rm -rf /var/lib/apt/lists/*Translation%s" % filename[-3:])
                    return 1
        if (os.getenv('LANGUAGE') != "C"):
            print("Please prefix this command with LANGUAGE=C, to prevent content from being translated in the host's locale.")
            return 1
        self.locale = "C"

        self.installer = CatalogInstaller()

        self.installer.cache = PackageIndex(None, have_flatpak=self.installer.have_flatpak)
        self.installer.cache.force_new_cache()

        self.installer.backend_table = {}

        self.installer.initialize_appstream()

        self.add_categories()
        self.process_matching_packages()
        self.process_unmatched_packages()

        if flatpak_only:
            pkginfos = self.installer.cache.get_subset_of_type("f")
        else:
            pkginfos = self.installer.cache

        for pkg_hash in pkginfos.keys():
            pkginfo = self.installer.cache[pkg_hash]

            description = self.installer.get_description(pkginfo)
            description = description.replace("\r\n", "<br>")
            description = description.replace("\n", "<br>")

            summary = pkginfo.get_summary()
            url = ""
            try:
                url = self.installer.get_homepage_url(pkginfo)
            except:
                pass

            categories = []
            for category in pkginfo.categories:
                categories.append(category.name)

            try:
                output = "#~#".join([pkginfo.name, url, summary, description, ":::".join(categories)])
            except Exception as e:
                print (e)
                print(pkginfo.name, url, summary, description)
                return 1
            print(output)

        return 0

    def quit_if_background(self):
        if self.background and not self.operations.jobs:
            self.close_application(self.main_window)
        return False

    def close_application(self, window, event=None):
        if not self.can_leave_sources(self.close_application, window):
            return True
        if self.operations.jobs and self.page_stack.get_visible_child_name() == self.PAGE_SOURCES:
            self.page_stack.set_visible_child_name(self.PAGE_LANDING)
        if self.operations.jobs:
            # Keep the registered Gtk.Application alive for the old FIFO.
            # A later activation may enqueue work, but cannot inherit its pkexec.
            self.operations.detach()
            self.background = True
            if self.page_stack.get_visible_child_name() == self.PAGE_DETAILS:
                self.show_active_tasks()
            self.stop_progress_pulse()
            if self.deb_files_window:
                self.deb_files_window.hide()
            window.hide()
            return True

        if self.deb_files_temp_dir is not None:
            shutil.rmtree(self.deb_files_temp_dir, ignore_errors=True)

        # kill -9 won't kill mp subprocesses, we have to do them ourselves.
        housekeeping.kill()
        if self.review_cache:
            self.review_cache.kill()

        # Not happy with Python when it comes to closing threads, so here's a radical method to get what we want.
        os.system("kill -9 %s &" % os.getpid())

    def on_action_button_clicked(self, button, task, deferred=False):
        if task.info_ready_status == task.STATUS_UNKNOWN:
            self.show_package(self.current_pkginfo, self.previous_page)
            return

        accepted = self.queue_apt_task(task, deferred=True) if deferred else self.queue_task(task)
        if accepted and self.current_task is task:
            self.current_task = None
            self.task_cancellable = None
            self.show_operation(task.pkginfo)

    def queue_task(self, task):
        if task.info_ready_status != task.STATUS_OK or self.operations.contains(task.pkginfo.pkg_hash):
            return False
        changes = changes_for(task)
        if not changes:
            kind = "to_remove" if task.type == task.UNINSTALL_TASK else "to_install"
            changes = [(kind, task.pkginfo.name)]
        if self.download_blocked(task.download_size > 0) or not self.confirm_changes(changes, task):
            if task.pkginfo != self.current_pkginfo:
                self.installer.cancel_task(task)
            return False

        if task.pkginfo.pkg_hash.startswith("apt:"):
            return self.queue_apt_task(task)

        def start(job, done):
            callback = task.client_finished_cb

            def finish():
                if callback is None or (task.cancellable.is_cancelled() and callback == self.on_installer_finished):
                    self.finish_package_action(task.pkginfo)
                else:
                    callback(task)

            self.run_flatpak_job(job, task, done, finish)

        return self.operations.add([task.pkginfo], start, task.type)

    def prepare_apt_job(self, preview, approved, done, finished):
        def deliver(result=None, error=None):
            if error:
                done()
                finished(error)
            else:
                try:
                    approved(*result)
                except Exception as error:
                    done()
                    finished(error)

        def worker():
            try:
                result = preview()
            except Exception as error:
                GLib.idle_add(deliver, None, error)
            else:
                GLib.idle_add(deliver, result)

        threading.Thread(target=worker, daemon=True).start()

    def run_apt_job(self, job, targets, done, finished, autoremove=False):
        repairing = False

        def progress(package_id, percentage, phase="", can_cancel=False):
            nonlocal repairing
            if phase == "repair":
                repairing = True
            cancel = job.session.cancel_download if can_cancel and phase == "download" else None
            GLib.idle_add(self.set_operation_progress, job, percentage, phase, cancel,
                          package_id.split(";")[0] if package_id else None)

        def finish(error=None):
            done()
            finished(error)

        def execute():
            try:
                job.session.run(job.action, targets, progress)
                if autoremove:
                    self._run_autoremove(job.session)
                installer._apt.sync_cache_installed_states()
            except Exception as error:
                if repairing:
                    # Recovery may have configured packages despite the original error.
                    try:
                        installer._apt.sync_cache_installed_states()
                    except Exception:
                        traceback.print_exc()
                GLib.idle_add(finish, error)
            else:
                GLib.idle_add(finish)

        def start():
            self.set_operation_progress(job, -1, "", None)
            threading.Thread(target=execute, daemon=True).start()

        if job.confirmed_changes is None:
            start()
            return

        # The previous transaction may have changed the dependency plan.
        from pk_transaction import transaction

        def checked(changes, remote):
            new_changes = set(changes) - job.confirmed_changes
            if self.download_blocked(remote) or (new_changes and not self.confirm_changes(changes)):
                finish(AuthorizationCancelled())
                return
            start()

        self.prepare_apt_job(lambda: transaction(job.action, targets), checked, done, finished)

    def queue_apt_task(self, task, deferred=False):
        from gi.repository import PackageKitGlib as pk
        info, action = task.pkginfo, task.type

        def finished(error):
            if error and not isinstance(error, (AuthorizationCancelled, DownloadCancelled)):
                dialogs.show_error(str(error), self.main_window)
            self.finish_package_action(info)

        def start(job, done):
            if self.installer.pkginfo_is_installed(info) == (action == "install"):
                done()
                finished(None)
                return
            package = installer._apt.get_apt_cache()[info.name]
            package_id = pk.Package.id_build(package.shortname, "", package.architecture(), "")
            self.run_apt_job(job, [package_id], done, finished)

        def prepare(job, ready, done):
            def approved(changes, remote):
                if self.download_blocked(remote) or not self.confirm_changes(changes):
                    done()
                    finished(None)
                    return
                job.confirmed_changes = set(changes)
                ready()

            self.prepare_apt_job(lambda: apt_preview(action, [info.name]), approved, done, finished)

        if not deferred:
            task.client_finished_cb = None
            self.installer.cancel_task(task)
        return self.operations.add([info], start, action, prepare if deferred else None)

    def run_flatpak_job(self, job, task, done, finish):
        transaction = task.transaction.transaction
        backend = task.transaction
        # libflatpak reports the transfer phase in its localized status text.
        messages = ("Downloading: %s/%s", "Downloading extra data: %s/%s",
                    "Downloading files: %d/%d %s", "Downloading metadata: %u/(estimating) %s",
                    "Pulling OCI image %s")
        prefixes = tuple({message.split("%", 1)[0] for message in messages} |
                         {gettext.dgettext("flatpak", message).split("%", 1)[0] for message in messages})
        prefixes = tuple(prefix for prefix in prefixes if prefix)

        downloading = False

        def cancel():
            if downloading:
                task.cancel()

        def new_operation(tx, operation, progress):
            def changed(progress):
                nonlocal downloading
                percent = progress.get_progress()
                status = progress.get_status() or ""
                downloading = percent < 100 and status.startswith(prefixes)
                if downloading:
                    phase = "download"
                elif status or percent == 100:
                    phase = "apply"
                else:
                    phase = ""
                total = (backend.current_count * 100 + percent) // max(backend.item_count, 1)
                GLib.idle_add(self.set_operation_progress, job,
                              -1 if progress.get_is_estimating() else total, phase,
                              cancel if downloading else None, operation.get_ref())

            progress.connect("changed", changed)
            changed(progress)

        def operation_done(tx, operation, commit, result):
            nonlocal downloading
            downloading = False
            percent = backend.current_count * 100 // max(backend.item_count, 1)
            GLib.idle_add(self.set_operation_progress, job, percent, "apply", None, operation.get_ref())

        def finished(result):
            done()
            finish()

        transaction.connect("new-operation", new_operation)
        transaction.connect("operation-done", operation_done)
        if task.client_progress_cb is None:
            task.client_progress_cb = lambda *args: None
        task.finished_cleanup_cb = self.installer._task_finished
        task.error_cleanup_cb = self.installer._task_error
        task.client_finished_cb = finished
        self.set_operation_progress(job, -1, "", None)
        try:
            self.installer.execute_task(task)
        except Exception:
            task.client_finished_cb = None
            self.installer.cancel_task(task)
            self.installer._task_error(task)
            raise

    def on_launch_button_clicked(self, button, task):
        if task.exec_string is not None:
            exec_array = task.exec_string.split()
            for element in exec_array:
                if element.startswith('%'):
                    exec_array.remove(element)
            if "sh" in exec_array:
                print("Launching app with OS: " % " ".join(exec_array))
                os.system("%s &" % " ".join(exec_array))
            else:
                print("Launching app with Popen: %s" % " ".join(exec_array))
                subprocess.Popen(exec_array)

    def file_to_array(self, filename):
        array = []

        with open(filename) as f:
            for line in f:
                line = line.replace("\n", "").replace("\r", "").strip()
                if line != "":
                    array.append(line)

        return array

    @print_timing
    def add_categories(self):
        self.categories = []
        self.sections = {}
        self.root_categories = {}

        self.installed_category = Category(_("Installed Applications"), None, self.categories)
        self.installed_category.matchingPackages = self.settings.get_strv(prefs.INSTALLED_APPS)

        self.active_tasks_category = Category(_("Currently working on the following packages"), None, None)

        self.flatpak_category = Category("Flatpak", None, self.categories, "mintinstall-package-flatpak-symbolic")

        # INTERNET
        category = Category(_("Internet"), None, self.categories, "mintinstall-web-symbolic")

        subcat = Category(_("Web"), category, self.categories, "mintinstall-web-symbolic")
        self.sections["web"] = subcat
        self.sections["net"] = subcat
        subcat.matchingPackages = self.file_to_array("/usr/share/linuxmint/mintinstall/categories/internet-web.list")

        subcat = Category(_("Email"), category, self.categories, "mintinstall-email-symbolic")
        self.sections["mail"] = subcat
        subcat.matchingPackages = self.file_to_array("/usr/share/linuxmint/mintinstall/categories/internet-email.list")

        subcat = Category(_("Chat"), category, self.categories, "mintinstall-chat-symbolic")
        subcat.matchingPackages = self.file_to_array("/usr/share/linuxmint/mintinstall/categories/internet-chat.list")

        subcat = Category(_("File sharing"), category, self.categories, "mintinstall-share-symbolic")
        subcat.matchingPackages = self.file_to_array("/usr/share/linuxmint/mintinstall/categories/internet-filesharing.list")

        self.root_categories[category.name] = category

        # SOUND AND VIDEO
        category = Category(_("Sound and video"), None, self.categories, "mintinstall-music-symbolic")
        category.matchingPackages = self.file_to_array("/usr/share/linuxmint/mintinstall/categories/sound-video.list")
        subcat = Category(_("Sound"), category, self.categories, "mintinstall-music-symbolic")
        self.sections["sound"] = subcat
        subcat = Category(_("Video"), category, self.categories, "mintinstall-video-symbolic")
        self.sections["video"] = subcat
        self.root_categories[category.name] = category

        # GRAPHICS
        category = Category(_("Graphics"), None, self.categories, "mintinstall-drawing-symbolic")
        self.sections["graphics"] = category
        category.matchingPackages = self.file_to_array("/usr/share/linuxmint/mintinstall/categories/graphics.list")

        subcat = Category(_("3D"), category, self.categories, "mintinstall-3d-symbolic")
        subcat.matchingPackages = self.file_to_array("/usr/share/linuxmint/mintinstall/categories/graphics-3d.list")
        subcat = Category(_("Drawing"), category, self.categories, "mintinstall-drawing-symbolic")
        subcat.matchingPackages = self.file_to_array("/usr/share/linuxmint/mintinstall/categories/graphics-drawing.list")
        subcat = Category(_("Photography"), category, self.categories, "mintinstall-photo-symbolic")
        subcat.matchingPackages = self.file_to_array("/usr/share/linuxmint/mintinstall/categories/graphics-photography.list")
        subcat = Category(_("Publishing"), category, self.categories, "mintinstall-publishing-symbolic")
        subcat.matchingPackages = self.file_to_array("/usr/share/linuxmint/mintinstall/categories/graphics-publishing.list")
        subcat = Category(_("Scanning"), category, self.categories, "mintinstall-scanning-symbolic")
        subcat.matchingPackages = self.file_to_array("/usr/share/linuxmint/mintinstall/categories/graphics-scanning.list")
        subcat = Category(_("Viewers"), category, self.categories, "mintinstall-viewers-symbolic")
        subcat.matchingPackages = self.file_to_array("/usr/share/linuxmint/mintinstall/categories/graphics-viewers.list")
        self.root_categories[category.name] = category

        # OFFICE
        category = Category(_("Office"), None, self.categories, "mintinstall-office-symbolic")
        self.sections["office"] = category
        self.sections["editors"] = category
        self.root_categories[category.name] = category

        # GAMES
        category = Category(_("Games"), None, self.categories, "mintinstall-games-symbolic")
        self.sections["games"] = category
        category.matchingPackages = self.file_to_array("/usr/share/linuxmint/mintinstall/categories/games.list")

        subcat = Category(_("Board games"), category, self.categories, "mintinstall-board-symbolic")
        subcat.matchingPackages = self.file_to_array("/usr/share/linuxmint/mintinstall/categories/games-board.list")
        subcat = Category(_("First-person"), category, self.categories, "mintinstall-fps-symbolic")
        subcat.matchingPackages = self.file_to_array("/usr/share/linuxmint/mintinstall/categories/games-fps.list")
        subcat = Category(_("Real-time strategy"), category, self.categories, "mintinstall-rts-symbolic")
        subcat.matchingPackages = self.file_to_array("/usr/share/linuxmint/mintinstall/categories/games-rts.list")
        subcat = Category(_("Turn-based strategy"), category, self.categories, "mintinstall-tbs-symbolic")
        subcat.matchingPackages = self.file_to_array("/usr/share/linuxmint/mintinstall/categories/games-tbs.list")
        subcat = Category(_("Emulators"), category, self.categories, "mintinstall-emulator-symbolic")
        subcat.matchingPackages = self.file_to_array("/usr/share/linuxmint/mintinstall/categories/games-emulators.list")
        subcat = Category(_("Simulation and racing"), category, self.categories, "mintinstall-sim-symbolic")
        subcat.matchingPackages = self.file_to_array("/usr/share/linuxmint/mintinstall/categories/games-simulations.list")
        self.root_categories[category.name] = category

        # ACCESSORIES
        category = Category(_("Accessories"), None, self.categories, "mintinstall-accessories-symbolic")
        self.sections["accessories"] = category
        self.sections["utils"] = category
        self.root_categories[category.name] = category

        # SYSTEM TOOLS
        category = Category(_("System tools"), None, self.categories, "mintinstall-system-symbolic")
        self.sections["system"] = category
        self.sections["admin"] = category
        category.matchingPackages = self.file_to_array("/usr/share/linuxmint/mintinstall/categories/system-tools.list")
        self.root_categories[category.name] = category

        # FONTS
        category = Category(_("Fonts"), None, self.categories, "mintinstall-fonts-symbolic")
        self.sections["fonts"] = category
        category.matchingPackages = self.file_to_array("/usr/share/linuxmint/mintinstall/categories/fonts.list")
        self.root_categories[category.name] = category

        # EDUCATION
        category = Category(_("Science and Education"), None, self.categories, "mintinstall-science-symbolic")
        subcat = Category(_("Science"), category, self.categories, "mintinstall-science-symbolic")
        self.sections["science"] = subcat
        subcat = Category(_("Maths"), category, self.categories, "mintinstall-maths-symbolic")
        self.sections["math"] = subcat
        subcat = Category(_("Education"), category, self.categories, "mintinstall-education-symbolic")
        self.sections["education"] = subcat
        subcat = Category(_("Electronics"), category, self.categories, "mintinstall-electronic-symbolic")
        self.sections["electronics"] = subcat
        category.matchingPackages = self.file_to_array("/usr/share/linuxmint/mintinstall/categories/education.list")
        self.root_categories[category.name] = category

        # PROGRAMMING
        category = Category(_("Programming"), None, self.categories, "mintinstall-programming-symbolic")
        self.sections["devel"] = category
        subcat = Category(_("Java"), category, self.categories, "mintinstall-java-symbolic")
        self.sections["java"] = subcat
        subcat = Category(_("PHP"), category, self.categories, "mintinstall-php-symbolic")
        self.sections["php"] = subcat
        subcat = Category(_("Python"), category, self.categories, "mintinstall-python-symbolic")
        self.sections["python"] = subcat
        subcat = Category(_("Essentials"), category, self.categories, "xsi-favorites-app-symbolic")
        subcat.matchingPackages = self.file_to_array("/usr/share/linuxmint/mintinstall/categories/development-essentials.list")
        self.root_categories[category.name] = category

        # ALL
        self.all_category = Category(_("All Applications"), None, self.categories, "mintinstall-all-symbolic")
        for cat in self.categories:
            self.all_category.matchingPackages.extend(cat.matchingPackages)
        sorted(self.all_category.matchingPackages)

    def add_pkginfo_to_category(self, pkginfo, category):
            try:
                if category not in pkginfo.categories:
                    pkginfo.categories.append(category)
                    category.pkginfos.append(pkginfo)

                    if category.parent:
                        self.add_pkginfo_to_category(pkginfo, category.parent)
            except AttributeError:
                pass

    def finished_loading_packages(self):
        self.finish_loading_visual()
        self.start_slideshow_timer()

        self.gui_ready = True
        self.update_conditional_widgets()

        # The update check runs on its own thread and only updates the header
        # button - start it once the landing page is on screen so it can't
        # delay any of the page content.
        GLib.timeout_add(500, self._start_update_check)

        if self.install_on_startup_file is not None:
            self.handle_command_line_install(self.install_on_startup_file)
            self.install_on_startup_file = None

        missing = set(self.installer.cache.missing) - self.checked_remotes
        if missing and networking_available():
            self.checked_remotes.update(missing)
            # Warm the disk cache for the next catalog load. Reinitializing
            # here would interrupt navigation and discard any active preview.
            self.installer.refresh_remotes(missing)

        return False

    def get_installed_package_hashes(self):
        if self.installer.have_flatpak:
            installed_fp_refs = installer._flatpak.get_fp_sys().list_installed_refs(None)
            fp_hashes = [installer._flatpak.make_pkg_hash(ref) for ref in installed_fp_refs]
        else:
            fp_hashes = []

        apt_cache = installer._apt.get_apt_cache()
        apt_hashes = [installer._apt.make_pkg_hash(pkg) for pkg in apt_cache if pkg.installed]

        return apt_hashes + fp_hashes

    @print_timing
    def process_matching_packages(self):
        # Process matching packages
        for category in self.categories:
            for package_name in category.matchingPackages:
                if package_name.startswith("fp"):
                    continue
                pkginfo = self.installer.find_pkginfo(package_name, installer.PKG_TYPE_APT)

                self.add_pkginfo_to_category(pkginfo, category)

        for package_name in self.installed_category.matchingPackages:
            if not package_name.startswith("fp"):
                continue
            pkginfo = self.installer.find_pkginfo(package_name, installer.PKG_TYPE_FLATPAK)
            self.add_pkginfo_to_category(pkginfo,
                                         self.installed_category)

        self.flatpak_remote_categories = {}
        self.flatpak_category.subcategories = []

        for key in self.installer.cache.get_subset_of_type("f"):
            remote_name = self.installer.cache[key].remote
            remote_info = self.installer.cache.flatpak_remote_infos[remote_name]

            self.add_pkginfo_to_category(self.installer.cache[key],
                                         self.flatpak_category)

            # Remotes marked noenumerate don't get a category, their apps show only in
            # the installed category and the main flatpak category.  They are auto-removed
            # then the app is uninstalled generally (usually they're -origin remotes, only added
            # when a .flatpakref file is installed.)  However, their addition/removal, purposely,
            # will not trigger a rebuild of the cache, so we don't want to be caught showing an
            # empty category as a reuslt.
            if remote_info.noenumerate:
                continue

            if remote_name not in self.flatpak_remote_categories.keys():
                self.flatpak_remote_categories[remote_name] = Category(remote_info.title, self.flatpak_category, None)

            self.add_pkginfo_to_category(self.installer.cache[key],
                                         self.flatpak_remote_categories[remote_name])

    @print_timing
    def process_unmatched_packages(self):
        cache_sections = self.installer.cache.sections

        for section in self.sections.keys():
            if section in cache_sections.keys():
                for pkg_hash in cache_sections[section]:
                    self.add_pkginfo_to_category(self.installer.cache[pkg_hash],
                                                 self.sections[section])

    def apply_aliases(self):
        for pkg_name in ALIASES.keys():
            pkginfo = self.installer.cache.find_pkginfo(pkg_name, installer.PKG_TYPE_APT) # aliases currently only apply to apt

            if pkginfo:
                # print("Applying aliases: ", ALIASES[pkg_name], self.installer.get_display_name(pkginfo))
                pkginfo.display_name = ALIASES[pkg_name]

    def finish_loading_visual(self):
        if self.page_stack.get_visible_child_name() not in (self.PAGE_LANDING, self.PAGE_SOURCES):
            self.page_stack.set_visible_child_name(self.PAGE_LANDING)

    #Copied from the Cinnamon Project cinnamon-settings.py
    #Goes back when the Backspace or Home key on the keyboard is typed
    def on_keypress(self, widget, event):
        if not isinstance(self.main_window.get_focus(), Gtk.Editable) and (event.keyval in [Gdk.KEY_BackSpace, Gdk.KEY_Home]):
            self.go_back_action()
            return True
        return False

    #Copied from the Cinnamon Project cinnamon-settings.py
    #Goes back when the back button on the mouse is clicked
    def on_buttonpress(self, widget, event):
        if event.button == MOUSE_BACK_BUTTON:
            self.go_back_action()
            return True
        return False

    def reset_scroll_view(self, scrolledwindow):
        adjustment = scrolledwindow.get_vadjustment()
        adjustment.set_value(adjustment.get_lower())

    def on_active_tasks_button_clicked(self, button):
        self.show_active_tasks()

    def show_active_tasks(self):
        self.discard_preview()
        self.current_pkginfo = None

        self.active_tasks_category.pkginfos = self.operations.packages()

        self.show_category(self.active_tasks_category)

    def on_back_button_clicked(self, button):
        self.go_back_action()

    def update_back_button_visibility(self, stack, _property=None):
        self.back_button.set_visible(stack.get_visible_child_name() != self.PAGE_LANDING)

    def discard_preview(self):
        # A preview belongs to the details page. Once queued, the job owns it.
        if (self.current_task and not self.operations.contains(self.current_task.pkginfo.pkg_hash)
                and not self.installer.task_running(self.current_task)):
            self.current_task.client_finished_cb = None
            self.installer.cancel_task(self.current_task)
        elif self.task_cancellable and not (self.current_pkginfo and
                                           self.operations.contains(self.current_pkginfo.pkg_hash)):
            self.task_cancellable.cancel()
        self.current_task = None
        self.task_cancellable = None

    def go_back_action(self):
        if not self.can_leave_sources(self.go_back_action):
            return
        XApp.set_window_progress(self.main_window, 0)
        self.stop_progress_pulse()

        if self.addons_cancellable is not None:
            self.addons_cancellable.cancel()
            self.addons_cancellable = None
            self.addons_spinner.stop()

        self.discard_preview()
        if self.search_idle_timer > 0:
            GLib.source_remove(self.search_idle_timer)
            self.search_idle_timer = 0

        if self.page_stack.get_visible_child_name() in (self.PAGE_PREFS, self.PAGE_SOURCES):
            self.search_tool_item.set_sensitive(True)

        self.current_pkginfo = None
        self.page_stack.set_visible_child_name(self.previous_page)
        if self.previous_page == self.PAGE_LANDING:
            self.back_button.set_sensitive(False)
            self.searchentry.grab_focus()
            self.searchentry.set_text("")
            self.current_category = None
            self.search_category = None
            if self.one_package_idle_timer > 0:
                GLib.source_remove(self.one_package_idle_timer)
                self.one_package_idle_timer = 0
            try:
                tile = self.flowbox_top_rated.get_selected_children()[0]
                tile.grab_focus()
            except IndexError:
                pass

            self.start_slideshow_timer()

        if self.previous_page == self.PAGE_LIST:
            self.previous_page = self.PAGE_LANDING
            if self.current_category == self.installed_category:
                # special case, when going back to the installed-category, refresh it in case we removed something
                self.show_category(self.installed_category)
            elif self.current_category == self.active_tasks_category:
                self.show_active_tasks()
            else:
                try:
                    tile = self.flowbox_applications.get_selected_children()[0]
                    tile.grab_focus()
                except IndexError:
                    pass

        if self.screenshot_stack.get_realized():
            self.screenshot_stack.get_window().set_cursor(None)
        self.update_conditional_widgets()
        if self.page_stack.get_visible_child_name() == self.PAGE_LANDING:
            self.refresh_if_pending()

    def show_category(self, category):
        if not self.can_leave_sources(self.show_category, category):
            return
        if self.search_idle_timer > 0:
            GLib.source_remove(self.search_idle_timer)
            self.search_idle_timer = 0
        self.current_pkginfo = None

        cat_box = self.builder.get_object("box_cat_label")
        label = self.builder.get_object("label_cat_name")

        self.current_category = category
        self.search_category = category

        self.page_stack.set_visible_child_name(self.PAGE_LIST)
        self.previous_page = self.PAGE_LANDING
        self.back_button.set_sensitive(True)

        label.set_text(self.current_category.name)

        if category.parent:
            self.show_subcategories(category.parent)
        else:
            self.show_subcategories(category)

        label.show()
        cat_box.show()

        self.show_packages(category.pkginfos, from_search=False)

        self.update_conditional_widgets()

    def show_subcategories(self, category):
        # Load subcategories
        for child in self.subcat_flowbox.get_children():
            child.destroy()

        if category == self.flatpak_category or len(category.subcategories) == 0:
            self.subcat_flowbox.hide()
            return

        child = SubcategoryFlowboxChild(category, is_all=True, active=self.current_category == category)
        self.subcat_flowbox.add(child)

        for cat in category.subcategories:
            if len(cat.pkginfos) > 0:
                child = SubcategoryFlowboxChild(cat, is_all=False, active=self.current_category == cat)
                self.subcat_flowbox.add(child)

        subcat_box = self.builder.get_object("box_subcategories")
        subcat_box.show()
        self.subcat_flowbox.show_all()

    def on_subcategory_selected(self, flowbox, child, data=None):
        self.show_category(child.category)

    def get_application_icon_string(self, pkginfo, size):
        string = pkginfo.get_icon(size, self.installer.get_appstream_pkg_for_pkginfo(pkginfo))

        if not string:
            string = imaging.FALLBACK_PACKAGE_ICON_PATH

        return string

    def get_application_icon(self, pkginfo, size):
        icon_string = self.get_application_icon_string(pkginfo, size)

        return imaging.get_icon(icon_string, size)

    @print_timing
    def show_search_results(self, terms):
        page = self.page_stack.get_visible_child_name()
        if not self.gui_ready or page == self.PAGE_SOURCES:
            return False

        label = self.builder.get_object("box_cat_label")
        label.hide()

        XApp.set_window_progress(self.main_window, 0)
        self.stop_progress_pulse()
        self.current_pkginfo = None

        for child in self.flowbox_applications.get_children():
            child.destroy()

        if page not in (self.PAGE_LIST, self.PAGE_SEARCHING):
            self.search_category = None

        self.current_category = self.search_category if self.subsearch_toggle.get_active() else None
        listing = self.current_category.pkginfos if self.current_category is not None else self.installer.cache.values()

        subcat_box = self.builder.get_object("box_subcategories")
        subcat_box.hide()
        self.back_button.set_sensitive(True)
        self.previous_page = self.PAGE_LANDING
        if page != self.PAGE_SEARCHING:
            self.page_stack.set_visible_child_name(self.PAGE_SEARCHING)
        self.update_conditional_widgets()

        termsUpper = terms.upper()
        termsSplit = re.split(r'\W+', termsUpper)

        searched_packages = []

        if self.search_idle_timer > 0:
            GLib.source_remove(self.search_idle_timer)
            self.search_idle_timer = 0

        search_in_summary = self.settings.get_boolean(prefs.SEARCH_IN_SUMMARY)
        search_in_description = self.settings.get_boolean(prefs.SEARCH_IN_DESCRIPTION)

        package_type_preference = self.settings.get_string(prefs.PACKAGE_TYPE_PREFERENCE)
        hidden_packages = set()

        def check_match(pkginfo):
            flatpak = pkginfo.pkg_hash.startswith("f")
            is_match = False

            while True:
                if not self.should_show_pkginfo(pkginfo):
                    break

                if all(piece in pkginfo.name.upper() for piece in termsSplit):
                    is_match = True
                    pkginfo.search_tier = 0
                    break
                # pkginfo.name for flatpaks is their id (org.foo.BarMaker), which
                # may not actually contain the app's name. In this case their display
                # names are better. The 'name' is still checked first above, because
                # it's static - get_display_name() may involve a lookup with appstream.
                if flatpak and all(piece in pkginfo.get_display_name().upper() for piece in termsSplit):
                    is_match = True
                    pkginfo.search_tier = 0
                    break

                if termsUpper in pkginfo.get_keywords().upper():
                    is_match = True
                    pkginfo.search_tier = 50
                    break

                if (search_in_summary and termsUpper in pkginfo.get_summary().upper()):
                    is_match = True
                    pkginfo.search_tier = 100
                    break
                if(search_in_description and termsUpper in self.installer.get_description(pkginfo, for_search=True).upper()):
                    is_match = True
                    pkginfo.search_tier = 200
                    break
                break

            if is_match:
                searched_packages.append(pkginfo)
                if package_type_preference == prefs.PACKAGE_TYPE_PREFERENCE_APT and not flatpak:
                    hidden_packages.add(FLATPAK_EQUIVS.get(pkginfo.name))
                elif package_type_preference == prefs.PACKAGE_TYPE_PREFERENCE_FLATPAK and flatpak:
                    hidden_packages.add(DEB_EQUIVS.get(pkginfo.name))

        packages = iter(tuple(listing))

        def search_batch():
            # Yield regularly so typing and cancelling stay responsive even
            # with full description search enabled.
            deadline = time.monotonic() + 0.005
            for pkginfo in packages:
                check_match(pkginfo)
                if time.monotonic() >= deadline:
                    return True

            self.search_idle_timer = 0

            if package_type_preference == prefs.PACKAGE_TYPE_PREFERENCE_APT:
                results = [p for p in searched_packages if not (p.pkg_hash.startswith("f") and p.name in hidden_packages)]
            elif package_type_preference == prefs.PACKAGE_TYPE_PREFERENCE_FLATPAK:
                results = [p for p in searched_packages if not (p.pkg_hash.startswith("a") and p.name in hidden_packages)]
            else:
                results = searched_packages

            self.on_search_results_complete(results)
            return False

        self.search_idle_timer = GLib.idle_add(search_batch)

    def on_search_results_complete(self, results):
        if self.page_stack.get_visible_child_name() != self.PAGE_SEARCHING:
            return
        self.page_stack.set_visible_child_name(self.PAGE_LIST)
        self.show_packages(results, from_search=True)
        self.update_conditional_widgets()

    def show_preferred_package(self, pkginfo, previous_page):
        # Only catalog and AppStream navigation choose a source automatically.
        if pkginfo.pkg_hash.startswith("fp:"):
            apt, flatpak = self.get_deb_for_flatpak(pkginfo), pkginfo
        else:
            apt, flatpak = pkginfo, self.get_flatpak_for_deb(pkginfo)

        if apt and flatpak:
            installed = self.installer.pkginfo_is_installed
            pkginfo = flatpak if installed(flatpak) and not installed(apt) else apt
        self.show_package(pkginfo, previous_page)

    def on_app_row_activated(self, listbox, row, previous_page):
        if (self.current_category in (self.installed_category, self.active_tasks_category, self.flatpak_category)
                or self.current_category in self.flatpak_remote_categories.values()):
            self.show_package(row.pkginfo, previous_page)
        else:
            self.show_preferred_package(row.pkginfo, previous_page)

    def on_flowbox_item_clicked(self, tile, data=None):
        # This ties the GtkButton.clicked signal for the Tile class
        # to the flowbox mechanics.  Clicks would be handled by
        # GtkFlowBox.child-activated if we weren't using a GtkButton
        # as each flowbox entry.  This could probably fixed eventually
        # but we like the button styling and highlighting.
        tile.get_parent().activate()

    def on_flowbox_child_activated(self, flowbox, child, previous_page):
        flowbox.select_child(child)
        if previous_page == self.PAGE_LIST and self.current_category == self.active_tasks_category:
            self.show_package(child.pkginfo, previous_page)
        else:
            self.show_preferred_package(child.pkginfo, previous_page)

    def navigate_flowbox(self, flowbox, scrolled_window):
        try:
            selected = flowbox.get_selected_children()[0]
        except IndexError:
            return

        adj = scrolled_window.get_vadjustment()
        current = adj.get_value()
        sel_box = selected.get_allocation()
        fb_box = flowbox.get_allocation()
        sw_box = scrolled_window.get_allocation()

        unit = sel_box.height
        if (sel_box.y + sw_box.y + fb_box.y + unit) > (current + sw_box.height):
            adj.set_value((sel_box.y + fb_box.y + unit) - sw_box.height)
        elif sel_box.y + fb_box.y < current:
            adj.set_value(sel_box.y + fb_box.y)

    def capitalize(self, string):
        if len(string) > 1:
            return (string[0].upper() + string[1:])
        else:
            return (string)

    @print_timing
    def sort_packages(self, pkgs, key_func, check_installed=False):
        sort_pkgs = []
        installed_hashes = set(self.get_installed_package_hashes()) if check_installed else set()

        for pkg in pkgs:
            sort_pkg = SortPackage(pkg)
            sort_pkg.installed = pkg.pkg_hash in installed_hashes

            # A flatpak's 'name' may not even have the app's name in it.
            # It's better to compare by their display names
            if pkg.pkg_hash.startswith("f"):
                sort_pkg.name = pkg.get_display_name()

            if self.review_cache and pkg.name in self.review_cache:
                sort_pkg.score_desc = -self.review_cache[pkg.name].score

            sort_pkgs.append(sort_pkg)

        sort_pkgs.sort(key=key_func)

        return [pkg.pkg for pkg in sort_pkgs]

    def show_packages(self, pkginfos, from_search=False):
        self.stop_slideshow_timer()

        if self.one_package_idle_timer > 0:
            GLib.source_remove(self.one_package_idle_timer)
            self.one_package_idle_timer = 0

        for child in self.flowbox_applications.get_children():
            child.destroy()

        self.category_tiles = []
        if len(pkginfos) == 0:
            self.app_list_stack.set_visible_child_name("no-results")

            if self.current_category == self.active_tasks_category:
                text = _("All operations complete")
                self.no_packages_found_refresh_button.hide()
            else:
                if from_search:
                    text = _("No matching packages found")
                    self.no_packages_found_refresh_button.hide()
                else:
                    text = _("No packages to show.\nThis may indicate a problem - try refreshing the cache.")
                    self.no_packages_found_refresh_button.show()

            self.no_packages_found_label.set_markup("<big><b>%s</b></big>" % text)
        else:
            self.app_list_stack.set_visible_child_name("results")

        if self.current_category == self.active_tasks_category:
            apps = list(pkginfos)
        elif self.current_category == self.installed_category:
            # Installed category we want to show all apps even if they're 'unverified'.
            # Keep a single entry per package, and put apps with a pending update first.
            unique = []
            seen = set()
            for info in pkginfos:
                if info.pkg_hash in seen:
                    continue
                seen.add(info.pkg_hash)
                unique.append(info)

            apps = [info for info in unique if info.refid == "" or info.refid.startswith("app")]
            apps = self.sort_packages(apps, lambda sort_pkg: (0 if sort_pkg.pkg.pkg_hash in self._upgradable_hashes else 1, sort_pkg.name))
        else:
            if from_search:
                apps = [info for info in pkginfos] # should_show_pkginfo was applied during search matching
                apps = self.sort_packages(apps, attrgetter("unverified", "search_tier", "score_desc", "name"))
            else:
                apps = [info for info in pkginfos if self.should_show_pkginfo(info)]
                apps = self.sort_packages(apps, attrgetter("unverified", "score_desc", "name"))
            apps = apps[0:201]

        self.flowbox_applications.set_sort_func(
            self.compare_activity_tiles if self.current_category == self.active_tasks_category else None)
        self.one_package_idle_timer = GLib.idle_add(self.idle_show_one_package, iter(apps),
                                                    priority=GLib.PRIORITY_LOW)

        self.flowbox_applications.show_all()

    def idle_show_one_package(self, pkginfos):
        try:
            pkginfo = next(pkginfos)
        except StopIteration:
            self.reset_scroll_view(self.builder.get_object("scrolledwindow_applications"))
            self.one_package_idle_timer = 0
            return False

        if self.review_cache:
            review_info = self.review_cache[pkginfo.name]
        else:
            review_info = None

        tile = PackageTile(pkginfo, self.installer, show_package_type=True, review_info=review_info,
                           upgradable=self._is_pkginfo_upgradable(pkginfo))
        if self.current_category == self.active_tasks_category:
            tile.queue_index = len(self.category_tiles)
            self.mark_activity_tile(tile)
        self.flowbox_applications.insert(tile, -1)
        self.category_tiles.append(tile)

        return GLib.SOURCE_CONTINUE

    def on_tile_keypress(self, row, event, data=None):
        if event.keyval in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            self.searchentry.grab_focus()
            return Gdk.EVENT_STOP

        return Gdk.EVENT_PROPAGATE

    def package_type_combo_changed(self, combo):
        iter = combo.get_active_iter()
        if iter:
            pkginfo = combo.get_model().get_value(iter, PACKAGE_TYPE_COMBO_PKGINFO)
            self.show_package(pkginfo, self.previous_page)

    @print_timing
    def show_package(self, pkginfo, previous_page):
        if not self.can_leave_sources(self.show_package, pkginfo, previous_page):
            return
        self.discard_preview()
        self.page_stack.set_visible_child_name(self.PAGE_DETAILS)
        self.stop_slideshow_timer()
        self.builder.get_object("details_notebook").set_current_page(0)
        self.previous_page = previous_page
        self.back_button.set_sensitive(True)

        self.update_conditional_widgets()

        # Reset the position of our scrolled window back to the top
        self.reset_scroll_view(self.builder.get_object("scrolled_details"))

        self.current_pkginfo = pkginfo
        self.stop_progress_pulse()
        is_flatpak = pkginfo.pkg_hash.startswith("fp:")

        # Set to busy while the installer figures out what to do
        self.builder.get_object("action_stack").set_visible_child_name("spinner")

        # Set source-agnostic things

        icon_string = self.get_application_icon_string(pkginfo, imaging.DETAILS_ICON_SIZE)
        self.detail_view_icon.set_icon_string(icon_string)

        self.package_type_combo.set_button_sensitivity(Gtk.SensitivityType.AUTO)

        try:
            self.package_type_combo.disconnect_by_func(self.package_type_combo_changed)
        except TypeError:
            pass

        self.package_type_store.clear()

        i = 0
        to_use_iter = None
        row_pkginfo = None
        row = None
        tooltip = None

        # add system if this is a system package, or one exists in our match table.
        if not is_flatpak:
            row_pkginfo = pkginfo
        else:
            match = self.get_deb_for_flatpak(pkginfo)
            if match is not None:
                row_pkginfo = match

        if row_pkginfo:
            row = [i, _("System Package"), _("Your system's package manager"), "linuxmint-logo-badge-symbolic", row_pkginfo]
            iter = self.package_type_store.append(row)
            if pkginfo == row_pkginfo:
                to_use_iter = iter
                tooltip = row[PACKAGE_TYPE_COMBO_SUMMARY]
            i += 1

        a_flatpak = pkginfo if is_flatpak else self.get_flatpak_for_deb(pkginfo)
        if a_flatpak is not None:
            for remote in self.installer.list_flatpak_remotes():
                row_pkginfo = self.installer.find_pkginfo(a_flatpak.name, installer.PKG_TYPE_FLATPAK, remote=remote.name)
                if row_pkginfo:
                    row = [i, _("Flatpak (%s)") % remote.title, remote.summary, "mintinstall-package-flatpak-symbolic", row_pkginfo]
                    iter = self.package_type_store.append(row)
                    if pkginfo == row_pkginfo:
                        to_use_iter = iter
                        tooltip = row[PACKAGE_TYPE_COMBO_SUMMARY]
                    i += 1

        if is_flatpak and to_use_iter is None:
            row = [i, _("Flatpak (%s)") % pkginfo.remote, pkginfo.remote,
                   "mintinstall-package-flatpak-symbolic", pkginfo]
            to_use_iter = self.package_type_store.append(row)
            tooltip = pkginfo.remote
            i += 1

        if i == 1:
            self.package_type_combo.hide()
            self.single_version_package_type_box.show()
            self.single_version_package_type_label.set_label(row[PACKAGE_TYPE_COMBO_LABEL])
            self.single_version_package_type_icon.set_from_icon_name(row[PACKAGE_TYPE_COMBO_ICON_NAME], Gtk.IconSize.BUTTON)
            self.single_version_package_type_box.set_tooltip_text(row[PACKAGE_TYPE_COMBO_SUMMARY])
        else:
            self.single_version_package_type_box.hide()
            self.package_type_combo.show()
            self.package_type_combo.set_active_iter(to_use_iter)
            self.package_type_combo.set_tooltip_text(tooltip)

        self.package_help_button.set_visible(i > 1 or is_flatpak)

        self.unsafe_box.hide()
        self.builder.get_object("application_dev_name").set_label("")

        if is_flatpak:
            self.flatpak_details_vgroup.show()
            # We don't know flatpak versions until the task reports back, apt we know immediately.
            self.builder.get_object("application_version").set_label("")

            dev_name = self.installer.get_developer(pkginfo)
            if dev_name != "":
                self.builder.get_object("application_dev_name").set_label(_("by %s") % dev_name)
            else:
                self.builder.get_object("application_dev_name").set_label(_("Unknown maintainer"))

            if not pkginfo.verified:
                self.unsafe_box.show()
                self.builder.get_object("application_dev_name").set_label("")

        else:
            self.flatpak_details_vgroup.hide()
            self.builder.get_object("application_version").set_label(self.installer.get_version(pkginfo))

        self.package_type_combo.connect("changed", self.package_type_combo_changed)

        app_name = pkginfo.get_display_name()

        self.builder.get_object("application_name").set_label(app_name)
        self.builder.get_object("application_summary").set_label(pkginfo.get_summary())
        self.builder.get_object("application_package").set_label(pkginfo.name)
        self.builder.get_object("application_size").set_markup("")
        self.builder.get_object("application_remote").set_markup("")
        self.builder.get_object("application_branch").set_markup("")

        if not self.show_operation(pkginfo):
            self.prepare_package_actions(pkginfo)

        self.builder.get_object("application_description").hide()
        self.builder.get_object("application_homepage").hide()
        self.builder.get_object("application_help_page").hide()
        self.builder.get_object("reviews_page").hide()
        self.builder.get_object("details_review_box").hide()
        # Screenshots
        self.destroy_screenshot_window()
        self.screenshot_downloader = None
        for image in self.pending_screenshots:
            image.destroy()
        self.pending_screenshots.clear()
        for child in self.screenshot_stack.get_children():
            child.destroy()

        self.ss_swipe_handler.set_propagation_phase(Gtk.PropagationPhase.NONE)
        self.screenshot_stack.last = 0
        self.screenshot_stack.add_named(Gtk.Spinner(active=True), "spinner")
        self.screenshot_controls_vgroup.set_visible(False)
        self.screenshot_stack.show_all()

        if self.addons_cancellable:
            self.addons_cancellable.cancel()
        self.addons_page.hide()
        if self.details_idle_id:
            GLib.source_remove(self.details_idle_id)
        self.details_idle_id = GLib.idle_add(self.populate_package_details, pkginfo,
                                             priority=GLib.PRIORITY_DEFAULT_IDLE)

    def populate_package_details(self, pkginfo):
        self.details_idle_id = 0
        if self.current_pkginfo != pkginfo or self.page_stack.get_visible_child_name() != self.PAGE_DETAILS:
            return
        is_flatpak = pkginfo.pkg_hash.startswith("fp:")
        homepage_url = self.installer.get_homepage_url(pkginfo)
        if homepage_url not in ('', None):
            self.builder.get_object("application_homepage").show()
            homepage_label = _("Homepage")
            self.builder.get_object("application_homepage").set_markup("<a href='%s'>%s</a>" % (homepage_url, homepage_label))
            self.builder.get_object("application_homepage").set_tooltip_text(homepage_url)
        else:
            self.builder.get_object("application_homepage").hide()

        helppage_url = self.installer.get_help_url(pkginfo)
        if helppage_url not in ('', None):
            self.builder.get_object("application_help_page").show()
            helppage_label = _("Documentation")
            self.builder.get_object("application_help_page").set_markup("<a href='%s'>%s</a>" % (helppage_url, helppage_label))
            self.builder.get_object("application_help_page").set_tooltip_text(helppage_url)
        else:
            self.builder.get_object("application_help_page").hide()

        description = self.installer.get_description(pkginfo)

        app_description = self.builder.get_object("application_description")

        if description not in (None, ''):
            app_description.set_label(description)
            app_description.show()
        else:
            app_description.hide()

        box_reviews = self.builder.get_object("box_reviews")

        for child in box_reviews.get_children():
            box_reviews.remove(child)

        if self.review_cache and (not is_flatpak or pkginfo.verified):
            review_info = self.review_cache[pkginfo.name]

            label_num_reviews = self.builder.get_object("application_num_reviews")

            # TRANSLATORS: showing specific number of reviews in the list view and the header of the package details.
            review_text = gettext.ngettext("%d Review", "%d Reviews", review_info.num_reviews) % review_info.num_reviews
            label_num_reviews.set_label(review_text)

            self.builder.get_object("application_avg_rating").set_label(str(review_info.avg_rating))

            box_stars = self.builder.get_object("box_stars")
            for child in box_stars.get_children():
                box_stars.remove(child)
            rating = review_info.avg_rating
            remaining_stars = 5
            while rating >= 1.0:
                box_stars.pack_start(Gtk.Image(icon_name="xsi-starred-symbolic", pixel_size=16), False, False, 0)
                rating -= 1
                remaining_stars -= 1
            if rating > 0.0:
                box_stars.pack_start(Gtk.Image(icon_name="xsi-semi-starred-symbolic", pixel_size=16), False, False, 0)
                remaining_stars -= 1
            for i in range(remaining_stars):
                box_stars.pack_start(Gtk.Image(icon_name="xsi-non-starred-symbolic", pixel_size=16), False, False, 0)

            box_stars.show_all()

            for i in range(0, 5):
                self.star_bars[i].set_fraction(0.0)
                self.builder.get_object("stars_count_%d" % (i + 1)).set_label("")

            reviews = review_info.reviews
            stars = [0, 0, 0, 0, 0]
            n_reviews = len(reviews)

            if n_reviews:
                for review in nlargest(10, reviews, key=attrgetter("date")):
                    comment = self.capitalize(review.comment.strip())
                    review_date = datetime.fromtimestamp(review.date).strftime("%Y.%m.%d")
                    box_reviews.add(ReviewTile(review.username, review_date, comment, review.rating))
                for review in reviews:
                    stars[review.rating - 1] += 1

                for i in range(0, 5):
                    widget_idx = i + 1
                    label = self.builder.get_object("stars_count_%s" % widget_idx)

                    label.set_label(str(stars[i]))
                    self.star_bars[i].set_fraction(stars[i] / n_reviews)

            add_your_own = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
            add_your_own.set_margin_start(12)
            add_your_own.set_margin_end(12)
            add_your_own.set_margin_top(12)
            add_your_own.set_margin_bottom(12)

            community_link = "https://community.linuxmint.com/software/view/%s" % pkginfo.name
            label = Gtk.Label(xalign=0.0, use_markup=True, label=_("Click <a href='%s'>here</a> to add your own review.") % community_link)
            add_your_own.pack_start(label, True, True, 0)
            box_reviews.add(add_your_own)
            box_reviews.show_all()
            self.builder.get_object("reviews_page").show()
            self.builder.get_object("details_review_box").show()
        else:
            self.builder.get_object("reviews_page").hide()
            self.builder.get_object("details_review_box").hide()

        self.add_screenshots(pkginfo)
        if is_flatpak:
            self.populate_addons(pkginfo)

    def prepare_package_actions(self, pkginfo):
        # PackageKit serializes simulations behind active transactions. Use the
        # local installed state to offer the action immediately while busy.
        if pkginfo.pkg_hash.startswith("apt:") and self.operations.head():
            task = installer.InstallerTask(pkginfo, self.installer, None, None, None, None, None, None)
            task.type = (task.UNINSTALL_TASK if self.installer.pkginfo_is_installed(pkginfo)
                         else task.INSTALL_TASK)
            task.set_version(self.installer)
            task.info_ready_status = task.STATUS_OK
            self.on_installer_info_ready(task, deferred=True)
            return

        self.task_cancellable = self.installer.select_pkginfo(
            pkginfo, self.on_installer_info_ready, self.on_installer_info_error,
            self.on_installer_finished, None, use_mainloop=True)

    def on_package_type_button_clicked(self, button, pkginfo):
        self.show_package(pkginfo, self.previous_page)

    def get_flatpak_for_deb(self, pkginfo):
        try:
            fp_name = FLATPAK_EQUIVS[pkginfo.name]
            flatpak_pkginfo = self.installer.find_pkginfo(fp_name, installer.PKG_TYPE_FLATPAK)
            if self.should_show_pkginfo(flatpak_pkginfo):
                return flatpak_pkginfo
        except:
            return None

    def get_deb_for_flatpak(self, pkginfo):
        try:
            deb_name = DEB_EQUIVS[pkginfo.name]
            return self.installer.find_pkginfo(deb_name, installer.PKG_TYPE_APT)
        except:
            return None

    def on_installer_info_error(self, task):
        if task.pkginfo != self.current_pkginfo or task.cancellable.is_cancelled():
            return
        if networking_available():
            if task.info_ready_status != task.STATUS_FORBIDDEN:
                dialogs.show_error(task.error_message)
        else:
            dialogs.show_error(_("Unable to communicate with servers. Check your Internet connection and try again."))

        self.recursion_buster = True
        # The error ui changes can be handled in the normal callback
        self.on_installer_info_ready(task)

    def on_installer_info_ready(self, task, deferred=False):
        pkginfo = task.pkginfo
        if pkginfo != self.current_pkginfo or task.cancellable.is_cancelled():
            if not self.installer.task_running(task):
                task.client_finished_cb = None
                self.installer.cancel_task(task)
            return
        self.current_task = task
        self.task_cancellable = None

        running = self.installer.task_running(task)
        if not running:
            task.parent_window = self.main_window

        # Load package info
        style_context = self.action_button.get_style_context()

        action_button_description = ""
        action_button_icon = None

        if task.info_ready_status == task.STATUS_OK:
            if task.type == "remove":
                action_button_label = _("Remove")
                action_button_icon = None
                style_context.remove_class("suggested-action")
                style_context.add_class("destructive-action")
                action_button_description = _("Installed")
                self.action_button.set_sensitive(True)
                self.progress_label.set_text(_("Removing"))
            else:
                action_button_label = _("Install")
                if pkginfo.pkg_hash.startswith("f"):
                    action_button_icon = "mintinstall-package-flatpak-symbolic"
                else:
                    action_button_icon = "linuxmint-logo-badge-symbolic"

                style_context.remove_class("destructive-action")
                style_context.add_class("suggested-action")
                action_button_description = _("Not installed")
                self.action_button.set_sensitive(True)
                self.progress_label.set_text(_("Installing"))

        else:
            if task.info_ready_status == task.STATUS_FORBIDDEN:
                if task.type == "remove":
                    action_button_label = _("Cannot remove")
                    action_button_description = _("Removing this package could cause irreparable damage to your system.")
                else:
                    action_button_label = _("Cannot install")
                    action_button_description = _("Installing this package could cause irreparable damage to your system.")

                    style_context.remove_class("suggested-action")
                    style_context.add_class("destructive-action")

                self.action_button.set_sensitive(False)
                self.progress_label.set_text("")
            elif task.info_ready_status == task.STATUS_BROKEN:
                action_button_label = _("Not available")
                style_context.remove_class("destructive-action")
                style_context.remove_class("suggested-action")
                if task.type == "install":
                    action_button_description = _("Please use apt-get to install this package.")
                else:
                    action_button_description = _("Use apt-get to remove this package.")

                self.action_button.set_sensitive(False)
            else:
                task.info_ready_status = task.STATUS_UNKNOWN
                action_button_label = _("Try again")
                style_context.remove_class("destructive-action")
                style_context.add_class("suggested-action")
                action_button_description = _("Something went wrong. Click to try again.")
                self.action_button.set_sensitive(True)
                self.progress_label.set_text("")
            action_button_icon = None

        self.action_button.set_label(action_button_label)
        self.action_button.show()
        self.builder.get_object("action_stack").set_visible_child_name("progress" if running else "action")
        self.action_button.set_tooltip_text(action_button_description)

        # While a package can be updated, the Update action takes the place of
        # Launch instead of being shown as an additional button.
        has_update = (task.info_ready_status == task.STATUS_OK
                      and self.installer.pkginfo_is_installed(pkginfo)
                      and self._is_pkginfo_upgradable(pkginfo))
        self.single_update_button.set_visible(has_update)
        queued = self.operations.contains(pkginfo.pkg_hash)
        self.single_update_button.set_sensitive(not queued)
        if queued:
            self.action_button.set_sensitive(False)
            self.action_button.set_label(_("Queued"))

        try:
            self.builder.get_object("application_remote").set_label(self.flatpak_remote_categories[task.remote].name)
        except (KeyError, AttributeError):
            self.builder.get_object("application_remote").set_label(task.remote)

        self.builder.get_object("application_branch").set_label(task.branch)

        try:
            self.builder.get_object("application_version").set_label(task.version)
        except TypeError:
            self.builder.get_object("application_version").set_label("")

        sizeinfo = ""

        if self.installer.pkginfo_is_installed(pkginfo):
            if task.freed_size > 0:
                sizeinfo = get_size_for_display(task.freed_size)
            elif task.install_size > 0:
                sizeinfo = _("%(localSize)s of disk space required") \
                                 % {'localSize': get_size_for_display(task.install_size)}
        else:
            if task.freed_size > 0:
                sizeinfo = _("%(downloadSize)s to download, %(localSize)s of disk space freed") \
                               % {'downloadSize': get_size_for_display(task.download_size), 'localSize': get_size_for_display(task.freed_size)}
            else:
                sizeinfo = _("%(downloadSize)s to download, %(localSize)s of disk space required") \
                               % {'downloadSize': get_size_for_display(task.download_size), 'localSize': get_size_for_display(task.install_size)}

        if task.info_ready_status != task.STATUS_UNKNOWN:
            self.builder.get_object("application_size").set_label("" if deferred else sizeinfo)
            self.flatpak_details_vgroup.set_visible(task.branch != "")


        if self.action_button_signal_id > 0:
            self.action_button.disconnect(self.action_button_signal_id)
            self.action_button_signal_id = 0

        self.action_button_signal_id = self.action_button.connect(
            "clicked", self.on_action_button_clicked, task, deferred)

        bin_name = pkginfo.name.replace(":i386", "")
        exec_string = None

        if self.installer.pkginfo_is_installed(pkginfo):
            if pkginfo.pkg_hash.startswith("a"):
                for desktop_file in [
                    # foo.desktop
                    "/usr/share/applications/%s.desktop" % bin_name,
                    # foo in foo-bar.desktop or foo_bar.desktop
                    "/usr/share/applications/%s.desktop" % bin_name.split("-")[0],
                    "/usr/share/applications/%s.desktop" % bin_name.split("_")[0],
                    # foo-bar package with foo_bar.desktop
                    "/usr/share/applications/%s.desktop" % bin_name.replace("-", "_"),
                    # foo in org.bar.Foo.desktop
                    "/usr/share/applications/%s.desktop" % bin_name.split(".")[-1],
                    "/usr/share/app-install/desktop/%s:%s.desktop" % (bin_name, bin_name)
                    ]:

                    if os.path.exists(desktop_file):
                        try:
                            info = Gio.DesktopAppInfo.new_from_filename(desktop_file)
                            exec_string = info.get_commandline()
                            if exec_string is not None:
                                break
                        except Exception as e:
                            print(e)
                if exec_string is None and os.path.exists("/usr/bin/%s" % bin_name):
                    exec_string = "/usr/bin/%s" % bin_name
            else:
                launchables = self.installer.get_flatpak_launchables(pkginfo)
                if launchables:
                    for desktop_id in launchables:
                        desktop_file = os.path.join(self.installer.get_flatpak_root_path(), "exports/share/applications", desktop_id)
                        try:
                            info = Gio.DesktopAppInfo.new_from_filename(desktop_file)
                        except TypeError:
                            info = Gio.DesktopAppInfo.new_from_filename(desktop_file + ".desktop")
                        exec_string = info.get_commandline()
                        break
                else:
                    desktop_file = os.path.join(self.installer.get_flatpak_root_path(), "exports/share/applications", pkginfo.name)
                    info = None
                    try:
                        info = Gio.DesktopAppInfo.new_from_filename(desktop_file)
                    except TypeError:
                        try:
                            info = Gio.DesktopAppInfo.new_from_filename(desktop_file + ".desktop")
                        except:
                            pass
                    if info is not None:
                        exec_string = info.get_commandline()

        if exec_string is not None:
            task.exec_string = exec_string

            if self.launch_button_signal_id > 0:
                self.launch_button.disconnect(self.launch_button_signal_id)
                self.launch_button_signal_id = 0

            self.launch_button_signal_id = self.launch_button.connect("clicked",
                                                                      self.on_launch_button_clicked,
                                                                      task)

        # Launch is only shown when there is something to launch and no update
        # is waiting, since the Update button replaces it in that case.
        self.launch_button.set_visible(exec_string is not None and not has_update)

    def populate_addons(self, pkginfo):
        if self.addons_cancellable is not None:
            self.addons_cancellable.cancel()
        self.addons_cancellable = Gio.Cancellable()

        for row in self.addons_listbox.get_children():
            row.destroy()

        self.addons_content.hide()
        self.addons_spinner.show()
        self.addons_spinner.start()
        self.addons_page.show()

        thread = threading.Thread(
            target=self._populate_addons_thread,
            args=(pkginfo, self.addons_cancellable),
            daemon=True,
        )
        thread.start()

    def _populate_addons_thread(self, pkginfo, cancellable):
        addons = self.installer.get_addons(pkginfo)
        if addons:
            addons.sort(key=lambda a: a.get_display_name().casefold())
        GLib.idle_add(self._populate_addons_finished, pkginfo, addons, cancellable)

    def _populate_addons_finished(self, pkginfo, addons, cancellable):
        if cancellable.is_cancelled():
            return False

        self.addons_spinner.stop()
        self.addons_spinner.hide()

        if not addons:
            self.addons_page.hide()
            return False

        name_size_group = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
        button_size_group = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)

        for addon in addons:
            row = FlatpakAddonRow(self, pkginfo, addon, name_size_group, button_size_group)
            self.addons_listbox.insert(row, -1)

        self.addons_content.show_all()
        return False

    def set_operation_progress(self, job, percentage, phase, cancel, package=None):
        if job not in self.operations.jobs:
            return
        previous = job.current
        if package:
            job.current = next((info for info in job.packages if package in (info.name, info.refid)),
                               job.current)
        if not job.flatpak:
            # PackageKit's APT backend reports 0–100 for each phase.
            if phase == "repair":
                job.percentage = -1
            elif phase == "download":
                job.had_download = True
                if percentage >= 0:
                    percentage //= 2
            elif phase == "apply" and job.had_download:
                percentage = 50 + max(0, percentage) // 2
            elif phase != "apply":
                percentage = -1
        if percentage >= 0:
            job.percentage = max(job.percentage, min(percentage, 100))
        job.phase = phase
        job.cancel = cancel

        if self.current_pkginfo and self.operations.find(self.current_pkginfo.pkg_hash) is job:
            self.show_operation(self.current_pkginfo)
        if (job.deb_path and job.deb_path == self.current_deb_path
                and self.page_stack.get_visible_child_name() == self.PAGE_DEB):
            self.show_deb_progress()
        if self.current_category == self.active_tasks_category:
            for tile in self.category_tiles:
                self.mark_activity_tile(tile)
            if job.current is not previous:
                self.flowbox_applications.invalidate_sort()
        if percentage >= 0:
            XApp.set_window_progress(self.main_window, job.percentage)

    def build_progress_header(self, on_cancel):
        label = Gtk.Label()
        cancel = Gtk.Button(label=_("Cancel"))
        cancel.connect("clicked", on_cancel)
        header = Gtk.Stack()
        header.add(label)
        header.add(cancel)
        header.show_all()
        return header, label, cancel

    def render_operation_progress(self, job, header, label, cancel, bar):
        label.set_text(self.operation_label(job) if job.current else _("Queued"))
        cancel.set_sensitive(not job.cancel_requested)
        header.set_visible_child(cancel if job.cancel is not None else label)
        bar.set_visible(job.current is not None)
        if not job.current:
            self.stop_progress_pulse(bar)
        elif job.percentage < 0:
            self.start_progress_pulse(bar)
        else:
            self.stop_progress_pulse(bar)
            bar.set_fraction(job.percentage / 100)

    def operation_label(self, job):
        if job.cancel is not None:
            return ""
        if job.phase == "repair":
            return _("Repairing packages")
        if job.phase != "apply":
            return _("Waiting")
        if job.action in ("remove", "deb-remove"):
            return _("Removing")
        if job.action == "update":
            return _("Updating")
        return _("Installing")

    def on_download_cancel_clicked(self, button):
        if self.current_pkginfo:
            job = self.operations.find(self.current_pkginfo.pkg_hash)
            if job:
                job.request_cancel()
                self.show_operation(self.current_pkginfo)

    def show_operation(self, pkginfo):
        job = self.operations.find(pkginfo.pkg_hash)
        if job is None:
            return False

        action_stack = self.builder.get_object("action_stack")
        self.single_update_button.hide()
        self.launch_button.hide()
        if job.current is None:
            self.stop_progress_pulse()
            self.action_button.set_label(_("Queued"))
            self.action_button.set_sensitive(False)
            action_stack.set_visible_child_name("action")
        else:
            action_stack.set_visible_child_name("progress")
            self.render_operation_progress(job, self.progress_status, self.progress_label,
                                           self.download_cancel_button,
                                           self.builder.get_object("application_progress"))
        return True

    def show_deb_progress(self):
        if not self.current_deb_package:
            return
        job = self.operations.find("apt:" + self.current_deb_package)
        if job is None or job.deb_path != self.current_deb_path:
            return

        self.deb_install_button.hide()
        self.deb_remove_button.hide()
        self.deb_status_label.hide()
        self.deb_progress_box.show()
        self.render_operation_progress(job, self.deb_progress_status, self.deb_progress_label,
                                       self.deb_cancel_button, self.deb_progress)

    def on_installer_finished(self, task):
        if task.cancellable.is_cancelled():
            return
        self.finish_package_action(task.pkginfo)

    def finish_package_action(self, pkginfo):
        if self.current_pkginfo is not None and self.current_pkginfo.pkg_hash == pkginfo.pkg_hash:
            self.stop_progress_pulse()
            self.builder.get_object("action_stack").set_visible_child_name("action")
            self.builder.get_object("application_progress").set_fraction(0 / 100.0)
            XApp.set_window_progress(self.main_window, 0)

        self.update_state(pkginfo)

    def start_progress_pulse(self, bar):
        if self.pulsing_bar is bar:
            return
        self.stop_progress_pulse()
        self.pulsing_bar = bar
        bar.pulse()
        self.installer_pulse_timer = GLib.timeout_add(1050, self.installer_pulse_tick)

    def installer_pulse_tick(self):
        self.pulsing_bar.pulse()
        return GLib.SOURCE_CONTINUE

    def stop_progress_pulse(self, bar=None):
        if self.installer_pulse_timer and (bar is None or self.pulsing_bar is bar):
            GLib.source_remove(self.installer_pulse_timer)
            self.installer_pulse_timer = 0
            self.pulsing_bar = None

if __name__ == "__main__":
    try:
        xapp.os.add_network_proxy_to_env()
    except Exception as e:
        print("Network proxy support unavailable: %s", str(e))

    os.system("mkdir -p %s" % imaging.SCREENSHOT_DIR)
    if os.environ.get("RAYON_NUM_THREADS") is None:
        os.environ["RAYON_NUM_THREADS"] = "2"

    app = Application()
    app.run(sys.argv)
