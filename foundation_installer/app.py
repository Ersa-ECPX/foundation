"""The installer window, laid out like the macOS installer: a centred page, Go Back and Continue below.

Pages: welcome, choose a disk, (confirm dialog), install, done. There is no sidebar of steps.

Pages are plain Gtk.Stack children so the flow is easy to follow in one file. Nothing here decides
whether a disk is allowed; the service says so (`usable`, `reason`, `possible`, `problems`).
"""

import json
import threading
import math
import os

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Graphene, Gsk, Gtk  # noqa: E402

from . import __version__, model  # noqa: E402
from foundation.gbackend import Backend, ClientError  # noqa: E402
from foundation import recovery  # noqa: E402
from foundation.i18n import Domain

_ = Domain("ersa-installer")

APP_ID = "org.ersa.Installer"
HERE = os.path.dirname(os.path.abspath(__file__))


# The look of the first-run setup that follows: the same column, type, corners and Ersa's portfolio palette.
CSS = """
window { background-color: @ersa_bg; color: @ersa_text; font-family: "Inter", sans-serif; }
headerbar { background: transparent; box-shadow: none; }
button { border-radius: 8px; min-height: 40px; }
button.circular, windowcontrols button { border-radius: 9999px; min-height: 24px; }
entry, row, .card, list.boxed-list { border-radius: 8px; }
list.boxed-list { background: none; box-shadow: none; }
list.boxed-list > row { background-color: @ersa_block; border: none; border-radius: 8px; margin-bottom: 8px;
                        min-height: 56px; box-shadow: none; }
list.boxed-list > row.activatable:hover { background-color: @ersa_block_hover; }
list.boxed-list > row:selected { background-color: #e9a34b; color: #1b2628; }
.title-1, .greeting { font-family: "Inter Tight", "Inter", sans-serif; font-size: 48px; font-weight: 200; letter-spacing: -1px; }
.subtitle-line, .title-3 { color: @ersa_muted; font-size: 16px; font-weight: 300; }
.step { min-width: 48px; min-height: 4px; border-radius: 2px; background-color: @ersa_block_hover; }
.step.done { background-color: #e9a34b; }
.ersa-nav button { min-width: 112px; min-height: 46px; padding: 0 24px; font-size: 15px; font-weight: 500;
                   border: 1px solid transparent; box-shadow: none; }
.ersa-nav button:not(.suggested-action):not(.destructive-action) { background: transparent; border-color: @ersa_line; }
.ersa-nav button:not(.suggested-action):not(.destructive-action):hover { background: @ersa_block; }
button.scheme { min-width: 40px; min-height: 40px; padding: 0; }
button:focus:focus-visible { outline: 2px solid alpha(@ersa_text, 0.6); outline-offset: -4px; }
button.suggested-action:focus:focus-visible { outline-color: alpha(@accent_fg_color, 0.6); }
entry:focus-within, row.entry:focus-within, list.boxed-list > row:focus:focus-visible { outline: 2px solid alpha(#e9a34b, 0.6); outline-offset: -2px; }
.install-progress trough, .install-progress progress { min-height: 6px; border-radius: 3px; }
flowbox { padding: 0; }
flowboxchild { padding: 0; border-radius: 8px; background-color: @ersa_block; transition: background-color 180ms ease; }
flowboxchild:hover { background-color: @ersa_block_hover; }
flowboxchild:selected { background-color: #e9a34b; color: #1b2628; }
.disk-card { padding: 20px; min-height: 144px; }
.disk-card.unusable { opacity: 0.5; }
"""
_COLORS = ("ersa_bg", "ersa_surface", "ersa_block", "ersa_block_hover", "ersa_text", "ersa_muted", "ersa_line", "accent_color")
_SHARED = {"accent_bg_color": "#e9a34b", "accent_fg_color": "#1b2628"}


def _palette(*values):
    """The colour definitions of one variant, with libadwaita's own names mapped onto it."""
    colors = dict(zip(_COLORS, values), **_SHARED)
    colors.update(window_bg_color=colors["ersa_bg"], window_fg_color=colors["ersa_text"],
                  view_bg_color=colors["ersa_block"], view_fg_color=colors["ersa_text"],
                  card_bg_color=colors["ersa_block"], card_fg_color=colors["ersa_text"],
                  dialog_bg_color=colors["ersa_surface"], popover_bg_color=colors["ersa_surface"])
    return "".join(f"@define-color {name} {value};\n" for name, value in colors.items())


DARK = _palette("#1b2628", "#243133", "#2b3839", "#354446", "#eef2ed", "#b9c9c4", "rgba(238,242,237,0.14)", "#f3b562")
LIGHT = _palette("#eef2ed", "#ffffff", "#dde5e0", "#cbd9d4", "#1b2628", "#47585a", "rgba(27,38,40,0.16)", "#8a5610")
STEPS = ("welcome", "language", "timezone", "disks", "encryption", "progress")
SAME_STEP = {"review": "encryption", "done": "progress"}


def _tween(widget, setter, start, end, duration=420, delay=0, easing=Adw.Easing.EASE_OUT_CUBIC, done=None):
    """Animate a number from start to end, calling setter(value) every frame. Adw skips straight to the end
    when the user has turned animations off. Returns the animation."""
    animation = Adw.TimedAnimation.new(widget, start, end, duration, Adw.CallbackAnimationTarget.new(setter))
    animation.set_easing(easing)
    if done is not None:
        animation.connect("done", lambda _a: done())
    if delay:
        GLib.timeout_add(delay, lambda: animation.play() and False)
    else:
        animation.play()
    return animation


def _reveal(widgets, step=70, duration=450):
    """Fade widgets in one after another."""
    for index, widget in enumerate(widgets):
        widget.set_opacity(0)
        _tween(widget, widget.set_opacity, 0.0, 1.0, duration, index * step, done=lambda w=widget: w.set_opacity(1))


def _children(widget):
    child, found = widget.get_first_child(), []
    while child is not None:
        found.append(child)
        child = child.get_next_sibling()
    return found


class CheckMark(Gtk.Widget):
    """A circle that draws itself, then a tick; `progress` runs from 0 to 1. Drawn with GTK's own path API,
    so it needs no cairo bindings."""
    __gtype_name__ = "ErsaCheckMark"

    def __init__(self, size=112):
        super().__init__(halign=Gtk.Align.START, width_request=size, height_request=size)
        self.progress = 0.0

    def set_progress(self, value):
        self.progress = value
        self.queue_draw()

    def play(self, delay=150):
        self.set_progress(0.0)
        _tween(self, self.set_progress, 0.0, 1.0, 1000, delay, Adw.Easing.EASE_IN_OUT_CUBIC,
               done=lambda: self.set_progress(1.0))

    def do_snapshot(self, snapshot):
        width, height = self.get_width(), self.get_height()
        centre_x, centre_y, radius = width / 2, height / 2, min(width, height) / 2 - 6
        colour = Gdk.RGBA()
        colour.parse(_SHARED["accent_bg_color"])
        stroke = Gsk.Stroke.new(6.0)
        stroke.set_line_cap(Gsk.LineCap.ROUND)
        stroke.set_line_join(Gsk.LineJoin.ROUND)
        circle = min(1.0, self.progress / 0.65)
        if circle > 0:
            builder = Gsk.PathBuilder.new()
            steps = max(2, int(96 * circle))
            for step in range(steps + 1):
                angle = -math.pi / 2 + 2 * math.pi * circle * step / steps
                point = (centre_x + radius * math.cos(angle), centre_y + radius * math.sin(angle))
                (builder.move_to if step == 0 else builder.line_to)(*point)
            snapshot.append_stroke(builder.to_path(), stroke, colour)
        tick = max(0.0, (self.progress - 0.55) / 0.45)
        if tick > 0:
            points = [(centre_x - radius * 0.38, centre_y + radius * 0.02),
                      (centre_x - radius * 0.10, centre_y + radius * 0.30),
                      (centre_x + radius * 0.42, centre_y - radius * 0.28)]
            first, second = 0.4, 0.6          # share of the tick's length drawn by each stroke
            builder = Gsk.PathBuilder.new()
            builder.move_to(*points[0])
            share = min(1.0, tick / first)
            builder.line_to(points[0][0] + (points[1][0] - points[0][0]) * share,
                            points[0][1] + (points[1][1] - points[0][1]) * share)
            if tick > first:
                share = min(1.0, (tick - first) / second)
                builder.line_to(points[1][0] + (points[2][0] - points[1][0]) * share,
                                points[1][1] + (points[2][1] - points[1][1]) * share)
            snapshot.append_stroke(builder.to_path(), stroke, colour)


class GreetingFlow(Gtk.Fixed):
    """The macOS-style welcome: a greeting drifts in from the left, rests, drifts out to the right, and the
    next language follows. Runs only while the widget is on screen."""

    DRIFT = 32  # pixels travelled while fading in and out

    def __init__(self, greetings):
        super().__init__(height_request=110, hexpand=True)
        self.greetings, self.index, self.timer, self.animation = greetings, 0, 0, None
        self.label = Gtk.Label(label=greetings[0])
        self.label.add_css_class("greeting")
        self.put(self.label, 0, 0)
        self.label.set_opacity(0)
        self.connect("map", lambda _w: self.start())
        self.connect("unmap", lambda _w: self.stop())

    def _place(self, offset):
        """offset -1 (arriving, left), 0 (at rest), +1 (leaving, right)."""
        natural = self.label.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
        start = (self.get_width() or 640) - natural if self.get_direction() == Gtk.TextDirection.RTL else 0
        self.move(self.label, start + offset * self.DRIFT, 16)
        self.label.set_opacity(max(0.0, 1.0 - abs(offset) ** 1.6))

    def start(self):
        self.stop()
        self._place(-1)
        self._arrive()

    def stop(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        if self.animation is not None:
            self.animation.pause()
            self.animation = None

    def _arrive(self):
        self.label.set_label(self.greetings[self.index % len(self.greetings)])
        self._place(-1)
        self.animation = _tween(self, self._place, -1.0, 0.0, 900, easing=Adw.Easing.EASE_OUT_CUBIC,
                                done=lambda: self._rest())

    def _rest(self):
        self._place(0.0)
        self.timer = GLib.timeout_add(1500, self._leave)

    def _leave(self):
        self.timer = 0
        self.animation = _tween(self, self._place, 0.0, 1.0, 700, easing=Adw.Easing.EASE_IN_CUBIC,
                                done=lambda: self._next())
        return False

    def _next(self):
        self.index += 1
        self._arrive()


def _gutter(*widgets):
    """Keep a page's contents clear of its scrollbar."""
    for widget in widgets:
        widget.set_margin_start(16)
        widget.set_margin_end(16)


def _page(title, description, icon, *widgets, visual=None):
    """A status page: an icon (or `visual`), the title, the description and extra widgets, all on the left
    edge. The parts are exposed as .parts so the window can reveal them one by one."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, valign=Gtk.Align.CENTER, vexpand=True)
    mark = visual or Gtk.Image(icon_name=icon, pixel_size=64, halign=Gtk.Align.START, css_classes=["dim-label"])
    heading = Gtk.Label(label=title, wrap=True, xalign=0, css_classes=["title-1"])
    text = Gtk.Label(label=description, wrap=True, xalign=0, css_classes=["subtitle-line"])
    parts = [mark, heading, text]
    for widget in widgets:
        parts.append(widget)
    for part in parts:
        box.append(part)
    _gutter(box)
    box.parts, box.mark, box.heading, box.text = parts, mark, heading, text
    return box


def _button(label, handler, style=None):
    button = Gtk.Button(label=label, halign=Gtk.Align.START)
    if style:
        button.add_css_class(style)
    button.connect("clicked", lambda _b: handler())
    return button


class InstallerWindow(Adw.ApplicationWindow):
    """One column in the middle: step marks, the page, then Go Back on the left and Continue on the right."""

    FOOTER_PAGES = ("welcome", "language", "timezone", "disks", "encryption", "review", "done")

    def __init__(self, app, backend):
        super().__init__(application=app, title=_("Install {product}").format(product=model.PRODUCT), default_width=928, default_height=720)
        self.backend = backend
        self.disks, self.selected, self.plan, self.installing = [], None, None, False
        self.version, self.started_at = "", 0.0
        self.language, self.timezone = model.DEFAULT_LANGUAGE, model.current_timezone()
        _.set_language(self.language)
        self.timezone_chosen = False          # true once the person picked a zone: detection never overrides it
        self.encrypt, self.tpm, self.passphrase, self.passphrase_again, self.recovery_key = True, False, "", "", ""   # encryption is the default
        self._back_target, self._next_handler = None, None
        style = Adw.StyleManager.get_default()
        style.set_color_scheme(Adw.ColorScheme.FORCE_DARK)        # dark unless asked otherwise, like the setup
        self._provider = Gtk.CssProvider()
        self._paint()
        style.connect("notify::dark", lambda *_: self._paint())
        Gtk.StyleContext.add_provider_for_display(self.get_display(), self._provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vexpand=True, hexpand=True)
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar(show_title=False))
        # As tall as the window, so the marks and buttons never move; only the page between them scrolls.
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24, margin_top=8, margin_bottom=32,
                         margin_start=16, margin_end=16)
        top = Gtk.Box(spacing=8, margin_start=16, margin_end=16)
        marks = Gtk.Box(spacing=8, hexpand=True, valign=Gtk.Align.CENTER)
        self.step_marks = [Gtk.Box(css_classes=["step"]) for _step in STEPS]
        for mark in self.step_marks:
            marks.append(mark)
        self.marks = marks
        self.scheme_btn = Gtk.Button(css_classes=["flat", "scheme"])
        self.scheme_btn.connect("clicked", lambda _b: style.set_color_scheme(
            Adw.ColorScheme.FORCE_LIGHT if style.get_dark() else Adw.ColorScheme.FORCE_DARK))
        top.append(marks)
        top.append(self.scheme_btn)
        column.append(top)
        column.append(Gtk.ScrolledWindow(child=self.stack, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.footer = Gtk.Box(spacing=8, margin_start=16, margin_end=16, css_classes=["ersa-nav"])
        self.back_btn = Gtk.Button(label=_("Go Back"))
        self.back_btn.connect("clicked", lambda _b: self._back())
        self.next_btn = Gtk.Button(label=_("Continue"))
        self.next_btn.add_css_class("suggested-action")
        self.next_btn.connect("clicked", lambda _b: self._next())
        self.refresh_btn = Gtk.Button(label=_("Refresh Disks"), visible=False)
        self.refresh_btn.connect("clicked", lambda _b: self._load_disks())
        self.footer.append(self.back_btn)
        self.customize_btn = Gtk.Button(label=_("Customize…"), visible=False, sensitive=False)
        self.customize_btn.connect("clicked", lambda _b: self._go_review(review=True))
        self.footer.append(self.refresh_btn)
        self.footer.append(self.customize_btn)
        self.footer.append(Gtk.Box(hexpand=True))
        self.footer.append(self.next_btn)
        column.append(self.footer)
        view.set_content(Adw.Clamp(maximum_size=912, tightening_threshold=912, child=column))
        self.set_content(view)
        self.connect("close-request", lambda _w: self.installing)  # never close in the middle of a write
        self._build_welcome()
        self._build_language()
        self._build_timezone()
        self._build_disks()
        self._build_encryption()
        self._build_review()
        self._build_progress()
        self._set_scheme_button()
        self.show("loading")
        self._probe()

    def _paint(self):
        dark = Adw.StyleManager.get_default().get_dark()
        self._provider.load_from_data(((DARK if dark else LIGHT) + CSS).encode())
        if hasattr(self, "scheme_btn"):
            self._set_scheme_button()

    def _set_scheme_button(self):
        dark = Adw.StyleManager.get_default().get_dark()
        self.scheme_btn.set_icon_name("weather-clear-symbolic" if dark else "weather-clear-night-symbolic")
        self.scheme_btn.set_tooltip_text(_("Switch between light and dark"))

    # -- navigation ----------------------------------------------------------------------------

    ORDER = ("loading", "welcome", "language", "timezone", "disks", "encryption", "review", "progress", "done")

    def show(self, name):
        previous = self.stack.get_visible_child_name()
        if previous in self.ORDER and name in self.ORDER and previous != name:
            forward = self.ORDER.index(name) > self.ORDER.index(previous)
            self.stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT if forward
                                           else Gtk.StackTransitionType.SLIDE_RIGHT)
        else:
            self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(320)
        self.stack.set_visible_child_name(name)
        page = self.stack.get_child_by_name(name)
        parts = getattr(page, "parts", None) or _children(page)
        _reveal([part for part in parts if not isinstance(part, GreetingFlow)])
        self.footer.set_visible(name in self.FOOTER_PAGES)
        step = SAME_STEP.get(name, name)
        self.marks.set_opacity(1 if step in STEPS else 0)
        if step in STEPS:
            for index, mark in enumerate(self.step_marks):
                (mark.add_css_class if index <= STEPS.index(step) else mark.remove_css_class)("done")
        if name == "welcome":
            self.set_default_widget(self.next_btn)           # Enter continues
        self.refresh_btn.set_visible(name == "disks")
        self.customize_btn.set_visible(name == "disks")

    def _nav(self, back=None, label=None, handler=None, sensitive=True, style="suggested-action"):
        """Configure the footer: where Go Back leads (None hides it) and what Continue does."""
        self._back_target, self._next_handler = back, handler
        self.back_btn.set_visible(back is not None)
        self.next_btn.set_label(label if label is not None else _("Continue"))
        self.next_btn.set_sensitive(sensitive)
        for css in ("suggested-action", "destructive-action"):
            self.next_btn.remove_css_class(css)
        self.next_btn.add_css_class(style)

    def _back(self):
        if self._back_target:
            self._back_target()

    def _next(self):
        if self._next_handler:
            self._next_handler()

    # -- pages ---------------------------------------------------------------------------------

    def _build_welcome(self):
        spinner = Gtk.Spinner(spinning=True, halign=Gtk.Align.CENTER, width_request=32, height_request=32)
        self.stack.add_named(_page(model.PRODUCT, _("Starting…"), "system-software-install-symbolic", spinner),
                             "loading")
        self.logo = Gtk.Image(pixel_size=64, halign=Gtk.Align.START)
        self.greeting = GreetingFlow(model.GREETINGS)
        self.welcome_title = Gtk.Label(wrap=True, xalign=0, css_classes=["title-3"])
        self.welcome_body = Gtk.Label(wrap=True, xalign=0, css_classes=["dim-label"])
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, valign=Gtk.Align.CENTER, vexpand=True)
        page.parts = [self.logo, self.greeting, self.welcome_title, self.welcome_body]
        for part in page.parts:
            page.append(part)
        _gutter(page)
        self.stack.add_named(page, "welcome")
        self._set_logo()
        Adw.StyleManager.get_default().connect("notify::dark", lambda *_: self._set_logo())

    def _set_logo(self):
        name = "ersa-mark-dark.svg" if Adw.StyleManager.get_default().get_dark() else "ersa-mark-light.svg"
        self.logo.set_from_paintable(Gdk.Texture.new_from_filename(os.path.join(HERE, name)))

    def _heading(self, title_text, hint):
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        for text, style in ((title_text, "title-1"), (hint, "subtitle-line")):
            label = Gtk.Label(label=text, xalign=0, wrap=True, css_classes=[style])
            _gutter(label)
            outer.append(label)
        return outer

    def _chooser(self, title, hint, items, current, on_pick):
        """A page with a search box and a list; items are (name, detail, value)."""
        outer = self._heading(title, hint)
        search = Gtk.SearchEntry(placeholder_text=_("Search"))
        _gutter(search)
        outer.append(search)
        listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE, valign=Gtk.Align.START)
        listbox.add_css_class("boxed-list")
        rows = []
        for name, detail, value in items:
            row = Adw.ActionRow(title=GLib.markup_escape_text(name), subtitle=GLib.markup_escape_text(detail))
            row.value, row.search = value, f"{name} {detail}".lower()
            listbox.append(row)
            rows.append(row)
            if value == current:
                listbox.select_row(row)
        listbox.set_filter_func(lambda row: search.get_text().lower() in row.search)
        search.connect("search-changed", lambda _e: listbox.invalidate_filter())
        listbox.connect("row-selected", lambda _l, row: on_pick(row.value) if row is not None else None)
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        _gutter(listbox)
        scroll.set_child(listbox)
        outer.append(scroll)
        return outer, listbox, rows

    def _build_language(self):
        items = [(name, code.split(".")[0], code) for name, code in model.LANGUAGES]
        outer, self.language_list, self.language_rows = self._chooser(
            _("Select your language"), _("This sets the language of the installed system."), items, self.language,
            self._pick_language)
        self.stack.add_named(outer, "language")

    def _pick_language(self, value):
        if value == self.language:
            return
        self.language = value
        _.set_language(value)
        Gtk.Widget.set_default_direction(Gtk.TextDirection.RTL if value.split("_")[0] in
                                         {"ar", "he", "fa", "ur", "ps", "sd"} else Gtk.TextDirection.LTR)
        current = self.stack.get_visible_child_name()
        chosen, disks = self.selected, list(self.disks)
        # These pages contain static text; rebuilding also updates their search hints and rows.
        for name, builder in (("language", self._build_language), ("timezone", self._build_timezone),
                              ("disks", self._build_disks), ("encryption", self._build_encryption), ("review", self._build_review),
                              ("progress", self._build_progress)):
            old = self.stack.get_child_by_name(name)
            self.stack.remove(old)
            builder()
        if disks:
            self._fill_disks(disks)
            for index, disk in enumerate(self.disks):
                if disk["path"] == chosen:
                    self.flow.select_child(self.flow.get_child_at_index(index))
                    break
        if self.plan and getattr(self, "_show_review", False):
            self._fill_partitions(self.plan)
        self.set_title(_("Install {product}").format(product=model.PRODUCT))
        self.back_btn.set_label(_("Go Back"))
        self.refresh_btn.set_label(_("Refresh Disks"))
        self.customize_btn.set_label(_("Customize…"))
        self._set_welcome_text()
        self._set_scheme_button()
        if current == "language":
            self._nav(back=self._go_welcome, handler=self._go_timezone)
        self.show(current)

    def _build_timezone(self):
        items = []
        for zone in model.timezones():
            region, _slash, city = zone.partition("/")
            items.append((city.replace("_", " ") if city else zone, region if city else "", zone))
        outer, self.timezone_list, self.timezone_rows = self._chooser(
            _("Select your time zone"), _("This sets the clock of the installed system."), items, self.timezone,
            self._pick_timezone)
        self.timezone_note = Gtk.Label(label="", xalign=0, css_classes=["dim-label"], visible=False)
        _gutter(self.timezone_note)
        outer.insert_child_after(self.timezone_note, outer.get_first_child().get_next_sibling())
        self.stack.add_named(outer, "timezone")
        threading.Thread(target=self._detect_timezone, daemon=True).start()

    def _pick_timezone(self, value):
        if not getattr(self, "_detecting", False):
            self.timezone_chosen = True
            self.timezone_note.set_visible(False)
        self.timezone = value

    def _detect_timezone(self):
        zone = model.detect_timezone(model.timezones(), url=model.timezone_service(model.installer_settings()))
        if zone:
            GLib.idle_add(self._apply_detected_timezone, zone)

    def _apply_detected_timezone(self, zone):
        if self.timezone_chosen:
            return False
        for row in self.timezone_rows:
            if row.value == zone:
                self._detecting = True
                try:
                    self.timezone_list.select_row(row)
                finally:
                    self._detecting = False
                self.timezone_note.set_label(_("Detected from your network. Change it if it is wrong."))
                self.timezone_note.set_visible(True)
                break
        return False

    def _reveal_selected(self, listbox):
        row = listbox.get_selected_row()
        if row is not None:
            GLib.idle_add(lambda: row.grab_focus() and False)

    def _build_disks(self):
        outer = self._heading(_("Select the disk where you want to install"),
                              _("{product} is installed on the whole disk. Nothing is changed until you confirm.").format(product=model.PRODUCT))
        self.flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.SINGLE, max_children_per_line=3,
                                min_children_per_line=2, homogeneous=True, row_spacing=8, column_spacing=8,
                                valign=Gtk.Align.START)
        self.flow.connect("selected-children-changed", lambda _f: self._picked())
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        _gutter(self.flow)
        scroll.set_child(self.flow)
        outer.append(scroll)
        self.disks_empty = Gtk.Label(label=_("No disks were found."), xalign=0, visible=False)
        _gutter(self.disks_empty)
        outer.append(self.disks_empty)
        self.stack.add_named(outer, "disks")

    def _build_encryption(self):
        outer = self._heading(_("Protect your data"),
                              _("Encryption keeps your files and settings private if this computer is lost or stolen."))
        group = Adw.PreferencesGroup()
        self.encrypt_row = Adw.SwitchRow(title=_("Encrypt your data"),
                                         subtitle=_("Your files and settings can only be read with this computer's key or your recovery key."))
        self.encrypt_row.set_active(self.encrypt)
        self.encrypt_row.connect("notify::active", lambda row, _p: self._encryption_changed())
        group.add(self.encrypt_row)
        self.encryption_note = Gtk.Label(label="", wrap=True, xalign=0, css_classes=["dim-label"])
        self.pass_group = Adw.PreferencesGroup(title=_("Passphrase"))
        self.pass_entry = Adw.PasswordEntryRow(title=_("Passphrase"))
        self.pass_again_entry = Adw.PasswordEntryRow(title=_("Confirm passphrase"))
        self.pass_entry.set_text(self.passphrase)
        self.pass_again_entry.set_text(self.passphrase_again)
        for entry in (self.pass_entry, self.pass_again_entry):
            entry.connect("changed", lambda _e: self._encryption_changed())
            self.pass_group.add(entry)
        self.pass_hint = Gtk.Label(label="", wrap=True, xalign=0, css_classes=["dim-label"])
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin_top=6)
        for widget in (group, self.encryption_note, self.pass_group, self.pass_hint):
            box.append(widget)
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        _gutter(box)
        scroll.set_child(box)
        outer.append(scroll)
        self.stack.add_named(outer, "encryption")
        self._encryption_view()

    def _encryption_view(self):
        """Show what the current choice means, and whether the page may be left."""
        need_passphrase = self.encrypt and not self.tpm
        if not self.encrypt:
            note = _("Without encryption, anyone who has the disk can read your files and settings.")
        elif self.tpm:
            note = _("This computer unlocks your data by itself with its security chip (TPM). You also get a recovery key.")
        else:
            note = _("Your data is unlocked with a passphrase each time the computer starts. You also get a recovery key.")
        self.encryption_note.set_label(note)
        self.pass_group.set_visible(need_passphrase)
        problem = model.passphrase_problem(self.passphrase, self.passphrase_again) if need_passphrase else ""
        hint = {"short": _("Use at least 8 characters."), "mismatch": _("The passphrases do not match.")}.get(problem, "")
        self.pass_hint.set_label(hint if self.passphrase or self.passphrase_again else "")
        self.pass_hint.set_visible(need_passphrase and bool(self.pass_hint.get_label()))
        if self._next_handler == self._after_encryption:
            self.next_btn.set_sensitive(model.encryption_ready(self.encrypt, self.tpm, self.passphrase, self.passphrase_again))

    def _encryption_changed(self):
        self.encrypt = self.encrypt_row.get_active()
        self.passphrase, self.passphrase_again = self.pass_entry.get_text(), self.pass_again_entry.get_text()
        self._encryption_view()

    def _go_encryption(self):
        self.tpm = bool((self.plan or {}).get("tpm"))
        self._nav(back=self._go_disks_keep, label=_("Install"), handler=self._after_encryption, style="destructive-action",
                  sensitive=model.encryption_ready(self.encrypt, self.tpm, self.passphrase, self.passphrase_again))
        self._encryption_view()
        self.show("encryption")

    def _after_encryption(self):
        if getattr(self, "_show_review", False):
            self._fill_partitions(self.plan)
        else:
            self._confirm()

    def _build_review(self):
        outer = self._heading(_("Ready to install"), _("Review what will happen."))
        self.review_banner = Adw.Banner(revealed=True)
        _gutter(self.review_banner)
        outer.append(self.review_banner)
        self.problem_label = Gtk.Label(xalign=0, wrap=True, visible=False)
        self.problem_label.add_css_class("error")
        _gutter(self.problem_label)
        outer.append(self.problem_label)
        self.partition_group = Adw.PreferencesGroup(title=_("What will be installed"))
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        _gutter(self.partition_group)
        scroll.set_child(self.partition_group)
        outer.append(scroll)
        self._partition_rows = []
        self.stack.add_named(outer, "review")

    def _build_progress(self):
        self.progress_bar = Gtk.ProgressBar()
        self.progress_bar.add_css_class("install-progress")
        self.progress_step = Gtk.Label(label=_("Preparing…"), xalign=0)
        self.progress_left = Gtk.Label(label="", xalign=0)
        self.progress_left.add_css_class("dim-label")
        self.progress_icon = Gtk.Image(icon_name="drive-harddisk-symbolic", pixel_size=64, halign=Gtk.Align.START,
                                       css_classes=["dim-label"])
        self._breath = self._bar_anim = None
        self.stack.add_named(_page(_("Installing {product}").format(product=model.PRODUCT), _("Do not turn off the computer or remove the disk."),
                                   None, self.progress_bar, self.progress_step, self.progress_left,
                                   visual=self.progress_icon), "progress")

    def _start_breathing(self):
        """The disk icon gently pulses while the install runs."""
        self._stop_breathing()
        animation = Adw.TimedAnimation.new(self.progress_icon, 0.45, 1.0, 1400,
                                           Adw.CallbackAnimationTarget.new(self.progress_icon.set_opacity))
        animation.set_easing(Adw.Easing.EASE_IN_OUT_SINE)
        animation.set_repeat_count(0)
        animation.set_alternate(True)
        animation.play()
        self._breath = animation

    def _breathe_if_installing(self):
        if self.installing:
            self._start_breathing()
        return False

    def _stop_breathing(self):
        if self._breath is not None:
            self._breath.pause()
            self._breath = None
        self.progress_icon.set_opacity(1)

    # -- flow ----------------------------------------------------------------------------------

    def _probe(self):
        def got(values, error):
            if error is not None:
                self._fatal(model.failure_text(error))
                return
            info = values[0]
            os_info = info.get("os", {}) if isinstance(info, dict) else {}
            self.version = os_info.get("image_version", "") if isinstance(os_info, dict) else ""
            self.backend.call("Manager", "GetStatus", None, None, self._status)
        self.backend.call("Manager", "GetSystemInfo", None, None, got)

    def _status(self, values, error):
        if error is not None:
            self._fatal(model.failure_text(error))
            return
        if "deploy" not in values[0].get("capabilities", []):
            self._fatal(_("This system's management service cannot install to a disk."))
            return
        self._set_welcome_text()
        self._nav(handler=self._go_language)
        self.show("welcome")

    def _set_welcome_text(self):
        version = f" {self.version}" if self.version else ""
        self.welcome_title.set_label(_("Install {product}{version}").format(product=model.PRODUCT, version=version))
        self.welcome_body.set_label(
            _("This installs the system on a disk in this computer. You choose the disk next, and you see exactly what will be erased before anything is changed."))

    def _fatal(self, message):
        self._replace("fatal", _page(_("The installer cannot start"), message, "dialog-error-symbolic",
                                     _button(_("Try Again"), self._retry), _button(_("Quit"), self.close)))
        self.show("fatal")

    def _retry(self):
        self.show("loading")
        self._probe()

    def _go_language(self):
        self._nav(back=self._go_welcome, handler=self._go_timezone)
        self.show("language")
        self._reveal_selected(self.language_list)

    def _go_timezone(self):
        self._nav(back=self._go_language, handler=self._go_disks)
        self.show("timezone")
        self._reveal_selected(self.timezone_list)

    def _go_disks(self):
        self._nav(back=self._go_timezone, label=_("Install"), handler=self._go_review, sensitive=False)
        self.show("disks")
        self._load_disks()

    def _go_welcome(self):
        self._nav(handler=self._go_language)
        self.show("welcome")

    def _load_disks(self):
        def got(values, error):
            if error is not None:
                self._fatal(model.failure_text(error))
                return
            self._fill_disks(values[0])
        self.backend.call("Deploy", "ListDisks", None, None, got)

    def _disk_card(self, disk):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.add_css_class("disk-card")
        if not disk["usable"]:
            box.add_css_class("unusable")
        icon = Gtk.Image(icon_name="media-removable-symbolic" if disk.get("removable") else "drive-harddisk-symbolic",
                         pixel_size=48, halign=Gtk.Align.START,
                         margin_bottom=12)
        name = Gtk.Label(label=model.disk_title(disk), wrap=True, xalign=0)
        name.add_css_class("heading")
        detail = Gtk.Label(label=f"{model.human_size(disk['size'])} · {disk['path']}", wrap=True, xalign=0)
        detail.add_css_class("dim-label")
        for widget in (icon, name, detail):
            box.append(widget)
        if not disk["usable"]:
            reason = Gtk.Label(label=disk.get("reason") or _("cannot be used"), wrap=True, xalign=0)
            reason.add_css_class("caption")
            box.append(reason)
        return box

    def _fill_disks(self, disks):
        self.disks = sorted(disks, key=lambda d: (not d["usable"], d["path"]))
        self.selected = None
        self.next_btn.set_sensitive(False)
        self.flow.remove_all()
        self.flow.set_max_children_per_line(3)
        for disk in self.disks:
            self.flow.append(self._disk_card(disk))
            self.flow.get_child_at_index(self.flow.get_last_child().get_index()).set_sensitive(disk["usable"])
        self.disks_empty.set_visible(not disks)
        _reveal([self.flow.get_child_at_index(i) for i in range(len(self.disks))], step=90)

    def _picked(self):
        chosen = self.flow.get_selected_children()
        self.selected = self.disks[chosen[0].get_index()]["path"] if chosen else None
        if self._next_handler == self._go_review:
            self.next_btn.set_sensitive(self.selected is not None)
        self.customize_btn.set_sensitive(self.selected is not None)

    def _go_review(self, review=False):
        """Ask the service for a plan; show the review page (Customize) or go straight to the erase dialog."""
        if not self.selected:
            return
        self._show_review = review
        self.next_btn.set_sensitive(False)

        def got(values, error):
            if error is not None:
                self._fatal(model.failure_text(error))
                return
            self._fill_review(values[0])
        self.backend.call("Deploy", "PlanDeploy", "(s)", (self.selected,), got)

    def _fill_review(self, plan):
        self.plan = plan
        self.next_btn.set_sensitive(True)
        problems = plan.get("problems", [])
        if not plan["possible"]:
            dialog = Adw.AlertDialog(heading=_("This disk cannot be used"),
                                     body="\n".join(problems) or _("The service refused this disk."))
            dialog.add_response("ok", _("OK"))
            dialog.present(self)
            return
        self._go_encryption()

    def _fill_partitions(self, plan):
        self.review_banner.set_title(model.erase_summary(plan))
        self.problem_label.set_visible(False)
        for row in self._partition_rows:
            self.partition_group.remove(row)
        self._partition_rows = []
        for title, value in ((_("Language"), model.language_name(self.language)), (_("Time zone"), self.timezone),
                             (_("Encryption"), _("On") if self.encrypt else _("Off"))):
            row = Adw.ActionRow(title=title)
            row.add_suffix(Gtk.Label(label=value, css_classes=["dim-label"]))
            self.partition_group.add(row)
            self._partition_rows.append(row)
        for part in plan["partitions"]:
            row = Adw.ActionRow(title=model.partition_title(part["label"]), subtitle=part["note"])
            row.add_suffix(Gtk.Label(label=model.partition_size(part), css_classes=["dim-label"]))
            self.partition_group.add(row)
            self._partition_rows.append(row)
        self._nav(back=self._go_disks_keep, label=_("Install"), handler=self._confirm, style="destructive-action")
        self.show("review")

    def _go_disks_keep(self):
        """Back from the review page to the disk list, keeping the choice."""
        self._nav(back=self._go_timezone, label=_("Install"), handler=self._go_review, sensitive=self.selected is not None)
        self.show("disks")

    def _confirm(self):
        plan = self.plan
        dialog = Adw.AlertDialog(heading=_("Erase {disk}?").format(disk=model.disk_title(plan)), body=model.erase_summary(plan))
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("install", _("Erase and Install"))
        dialog.set_response_appearance("install", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", lambda _d, response: self._install() if response == "install" else None)
        dialog.present(self)

    def _install(self):
        disk = self.plan["disk"]
        self.installing = True
        self.started_at = GLib.get_monotonic_time() / 1e6
        if self._bar_anim is not None:
            self._bar_anim.pause()
        if self._bar_anim is not None:
            self._bar_anim.pause()
        self.progress_bar.set_fraction(0)
        self.progress_step.set_label(_("Preparing…"))
        self.progress_left.set_label("")
        self.show("progress")
        GLib.timeout_add(700, self._breathe_if_installing)
        GLib.timeout_add(700, lambda: self.installing and self._start_breathing() and False)

        def start(callback):
            def got(values, error):
                callback(values[0] if error is None else None, error)
            text = model.installer_preseed()
            if self.encrypt:        # the recovery key is made here and travels as a file descriptor: the service never sends a secret back
                self.recovery_key = recovery.new_recovery_key()
                descriptor = os.memfd_create("ecp-secrets", os.MFD_CLOEXEC)
                os.write(descriptor, json.dumps({"recovery_key": self.recovery_key,
                                                 "passphrase": "" if self.tpm else self.passphrase}).encode())
                os.lseek(descriptor, 0, os.SEEK_SET)
                fds = Gio.UnixFDList.new()
                index = fds.append(descriptor)
                os.close(descriptor)
                self.backend.call("Deploy", "DeployEncrypted", "(sssssh)", (disk, disk, self.language, self.timezone, text, index), got,
                                  600_000, fds=fds)
            elif text:              # the medium's default settings (and any admin's file) go into the installed system
                self.backend.call("Deploy", "DeployPreseeded", "(sssss)", (disk, disk, self.language, self.timezone, text), got, 600_000)
            else:
                self.backend.call("Deploy", "Deploy", "(ssss)", (disk, disk, self.language, self.timezone), got, 600_000)

        self.backend.follow(start, self._event, self._finished)

    def _event(self, kind, *args):
        if kind == "step":
            self.progress_step.set_label(args[1])
        elif kind == "progress":
            fraction = max(0.0, min(1.0, args[0]))
            if self._bar_anim is not None:
                self._bar_anim.pause()
            self._bar_anim = _tween(self.progress_bar, self.progress_bar.set_fraction, self.progress_bar.get_fraction(),
                                    fraction, 700, done=lambda f=fraction: self.progress_bar.set_fraction(f))
            self.progress_left.set_label(model.remaining_text(GLib.get_monotonic_time() / 1e6 - self.started_at, fraction))

    def _finished(self, job, error):
        self.installing = False
        self._stop_breathing()
        if error is not None:
            self._show_failure(model.failure_text(error), None)
        elif job.ok:
            self._show_done()
        else:
            self._show_failure(model.failure_text(job), job.path)

    def _show_done(self):
        check = CheckMark()
        extra = []
        if self.encrypt and self.recovery_key:
            key = Gtk.Label(label=self.recovery_key, selectable=True, wrap=True, xalign=0,
                            css_classes=["monospace", "title-4"])
            warning = Gtk.Label(label=_("Write this key down and keep it somewhere safe, away from this computer. It is the only way to unlock "
                                        "your data if the security chip or your passphrase cannot."),
                                wrap=True, xalign=0, css_classes=["dim-label"])
            saved = Gtk.CheckButton(label=_("I have saved my recovery key"), halign=Gtk.Align.START)
            saved.connect("toggled", lambda button: self.next_btn.set_sensitive(button.get_active()))
            extra = [Gtk.Label(label=_("Your recovery key"), css_classes=["heading"], xalign=0), key, warning, saved]
        self._replace("done", _page(_("Installation complete"),
                                    _("Remove the installation medium, then restart to start the new system."),
                                    None, *extra, visual=check))
        self._nav(label=_("Restart"), handler=self._restart, sensitive=not extra)
        self.show("done")
        check.play(350)

    def _show_failure(self, message, job_path):
        details = Gtk.Label(label="", xalign=0, wrap=True, selectable=True, visible=False)
        details.add_css_class("monospace")
        toggle = Gtk.Button(label=_("Show Details"), halign=Gtk.Align.START, visible=job_path is not None)

        def reveal(_b):
            details.set_visible(not details.get_visible())
            toggle.set_label(_("Hide Details") if details.get_visible() else _("Show Details"))
            if details.get_visible() and not details.get_label() and job_path:
                self.backend.call("Job", "Logs", "(i)", (60,), lambda v, e: details.set_label(
                    "\n".join(v[0]) if e is None else model.failure_text(e)), 10_000, job_path)
        toggle.connect("clicked", reveal)
        self._replace("failed", _page(
            _("Installation failed"),
            _("{message}\n\nThe disk may have been erased and will not start. It is safe to try again.").format(message=message),
            "dialog-error-symbolic", toggle, details,
            _button(_("Choose a Disk"), self._go_disks, "suggested-action"), _button(_("Quit"), self.close)))
        self.show("failed")

    def _replace(self, name, page):
        old = self.stack.get_child_by_name(name)
        if old is not None:
            self.stack.remove(old)
        self.stack.add_named(page, name)

    def _restart(self):
        def done(_values, error):
            if error is not None:
                self._show_failure(model.failure_text(error), None)
        self.backend.call("Boot", "Reboot", "(b)", (False,), done)


class InstallerApp(Adw.Application):
    def __init__(self, bus="system"):
        super().__init__(application_id=APP_ID)
        self.bus = bus
        self.window = None
        self.connect("activate", self._activate)

    def _activate(self, _app):
        if self.window is None:
            try:
                backend = Backend(self.bus)
            except ClientError as error:
                backend = None
                message = error.message
            self.window = InstallerWindow(self, backend) if backend else None
            if self.window is not None:
                self.window.maximize()                  # the column sits in the middle of the screen
            if self.window is None:
                dialog = Adw.AlertDialog(heading=_("The installer cannot start"), body=message)
                dialog.add_response("quit", _("Quit"))
                dialog.connect("response", lambda *_: self.quit())
                holder = Adw.ApplicationWindow(application=self)
                holder.present()
                dialog.present(holder)
                return
        self.window.present()


def main(argv=None):
    import argparse
    import sys
    parser = argparse.ArgumentParser(prog="ersa-installer", description=_("{product} installer").format(product=model.PRODUCT))
    parser.add_argument("--version", action="version", version=f"ersa-installer {__version__}")
    parser.add_argument("--bus", choices=("system", "session"), default="system", help=argparse.SUPPRESS)
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    GLib.set_application_name(_("{product} Installer").format(product=model.PRODUCT))
    return InstallerApp(args.bus).run([sys.argv[0]])
