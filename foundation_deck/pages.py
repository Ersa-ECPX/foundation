"""Deck's pages. Each is a scrolling column of groups that loads itself from foundationd when shown (`load`) and holds no policy.

A page gets the window (`win`) for the shared plumbing: win.ask (a call whose reply feeds a handler), win.run_job (a job that is followed
to its end), win.confirm, win.toast and win.open_fd (a descriptor for a file the person chose; the service never opens a path).
"""

import os
import socket
import threading
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from foundation import identity  # noqa: E402

from foundation.i18n import Domain

_ = Domain("ersa-deck")
from . import icons, model, providers  # noqa: E402


def clear(group):
    for row in list(getattr(group, "_rows", [])):
        group.remove(row)
    group._rows = []


def add_row(group, row):
    group.add(row)
    group._rows = getattr(group, "_rows", []) + [row]


def flat_button(icon, tip, handler):
    button = icons.button(icon, tip, valign=Gtk.Align.CENTER)
    button.connect("clicked", lambda _b: handler())
    return button


def spacer():
    """An invisible stand-in for a flat icon button, so rows with and without one keep their switches in one column."""
    ghost = icons.button("user-trash-symbolic", "", valign=Gtk.Align.CENTER)
    ghost.set_opacity(0)
    ghost.set_sensitive(False)
    ghost.set_focusable(False)
    ghost.set_can_target(False)
    return ghost


def text_button(label, handler, *css):
    button = Gtk.Button(label=label, valign=Gtk.Align.CENTER, css_classes=list(css))
    button.connect("clicked", lambda _b: handler())
    return button


def hero_box():
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_bottom=8)


class Page(Gtk.ScrolledWindow):
    """A scrolling column whose contents start at its left edge; add() appends to it."""
    loaded = False

    def __init__(self, win):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        self.win = win
        self.column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24, margin_top=32, margin_bottom=32,
                              margin_start=32, margin_end=32)
        self.set_child(Adw.Clamp(maximum_size=880, tightening_threshold=880, child=self.column))
        self.error = Adw.Banner(title="", revealed=False, css_classes=["page-error"])
        self.column.append(self.error)
        self.heading, self.blurb, self.actions = None, None, None
        name = getattr(type(self), "PAGE", None)
        if name in model.PAGE_BLURBS:                   # every page opens the same way: headline, one line, then its main actions
            self.build_header(next(t for n, t, _i in model.PAGES if n == name), model.PAGE_BLURBS[name])

    def build_header(self, title, blurb):
        header = hero_box()
        self.heading = Gtk.Label(label=title, css_classes=["title-1"], halign=Gtk.Align.START)
        self.blurb = Gtk.Label(label=blurb, css_classes=["dim-label", "page-blurb"], wrap=True, justify=Gtk.Justification.LEFT, xalign=0,
                               max_width_chars=44)
        self.actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10, halign=Gtk.Align.START, margin_top=10, visible=False)
        for widget in (self.heading, self.blurb, self.actions):
            header.append(widget)
        self.column.append(header)

    def add_action(self, button):
        """A main action of the page, shown under the headline (suggested-action pill for the primary one)."""
        self.actions.append(button)
        self.actions.set_visible(True)
        return button

    def ask(self, interface, method, signature, args, handler=None, failed=None, **kwargs):
        """win.ask, but a failure is shown on this page (a banner at its top) instead of a toast that follows you around."""
        self.win.ask(interface, method, signature, args, handler, failed or self.show_error, **kwargs)

    def show_error(self, error):
        self.error.set_title(model.error_text(error.name, error.message))
        self.error.set_revealed(True)

    def reload(self):
        self.error.set_revealed(False)
        self.load()

    def add(self, widget):
        self.column.append(widget)

    def group(self, title=None, description=None, suffix=None):
        group = Adw.PreferencesGroup(title=title or "", description=description or "")
        if suffix is not None:
            group.set_header_suffix(suffix)
        self.add(group)
        return group

    def load(self):
        """(Re)load from foundationd. Subclasses override."""

    def empty(self, group, text):
        add_row(group, Adw.ActionRow(title=text, css_classes=["dim-label"]))


# -- Overview ------------------------------------------------------------------------------------

class Overview(Page):
    """The running version and whether this start was good, then the system's facts."""

    def __init__(self, win):
        super().__init__(win)
        hero = hero_box()
        self.hero_logo = Gtk.Image(pixel_size=88, halign=Gtk.Align.START)
        self.version_label = Gtk.Label(label=_("\u2026"), css_classes=["hero-version"], xalign=0)
        self.slot_label = Gtk.Label(label="", css_classes=["dim-label"], xalign=0)
        self.pill = Gtk.Label(label="", halign=Gtk.Align.START, margin_top=4, css_classes=["status-pill", "unknown"])
        for widget in (self.hero_logo, Gtk.Label(label=model.PRODUCT.upper(), css_classes=["hero-product"], margin_top=8, xalign=0),
                       self.version_label, self.slot_label, self.pill):
            hero.append(widget)
        self.add(hero)
        self.system = self.group(_("This system"))
        self.facts = {}
        self._taps, self._last_tap = 0, 0.0
        tap = Gtk.GestureClick()
        tap.connect("released", lambda *_a: self.version_tapped())
        self.version_label.add_controller(tap)

    TAPS_TO_UNLOCK = 7

    def version_tapped(self):
        """Seven quick taps on the version turn developer options on (the way phones hide theirs). Asking for the administrator's
        password happens in the call, not here."""
        now = time.monotonic()
        self._taps = self._taps + 1 if now - self._last_tap < 2.0 else 1
        self._last_tap = now
        left = self.TAPS_TO_UNLOCK - self._taps
        if self.win.developer:
            if self._taps == 1:
                self.win.toast(_("Developer options are already on."))
            return
        if 0 < left <= 3:
            self.win.toast(_.ngettext("{count} more tap to turn on developer options", "{count} more taps to turn on developer options", left).format(count=left))
        elif left <= 0:
            self._taps = 0
            self.ask("Config", "Set", "(sv)", ("system.developer_mode", GLib.Variant.new_boolean(True)),
                     lambda _v=None: (self.win.toast(_("Developer options are on.")), self.win.update_developer()),
                     lambda error: self.win.toast(model.error_text(error.name, error.message)))

    def load(self):
        self.facts = {}

        def state(value):
            self.version_label.set_label(value.get("running_version") or "\u2014")
            self.slot_label.set_label(model.running_subtitle(value))
            style, text = model.assessment(value)
            for css in ("good", "pending", "unknown"):
                self.pill.remove_css_class(css)
            self.pill.add_css_class(style)
            self.pill.set_label(text)

        def show():
            clear(self.system)
            for label, value in model.about_rows(self.facts.get("info", {}), self.facts.get("status", {})):
                add_row(self.system, Adw.ActionRow(title=label, subtitle=value, subtitle_selectable=True))

        def got(key):
            return lambda value: (self.facts.update({key: value}), show())
        self.ask("Boot", "GetBootState", None, None, state)
        self.ask("Manager", "GetSystemInfo", None, None, got("info"))
        self.ask("Manager", "GetStatus", None, None, got("status"))


# -- Updates -------------------------------------------------------------------------------------

class Updates(Page):
    def __init__(self, win):
        super().__init__(win)
        self.available, self.pending = {}, {}
        self.status = self.blurb                       # the line under the headline is the update state
        self.status.add_css_class("update-status")
        self.check_button = text_button(_("Check for Updates"), self.check, "pill")
        self.install_button = text_button(_("Install"), self.install, "pill", "suggested-action")
        self.restart_button = text_button(_("Restart…"), win.ask_restart, "pill", "suggested-action")
        self.install_button.set_visible(False)
        self.restart_button.set_visible(False)
        for button in (self.check_button, self.install_button, self.restart_button):
            self.add_action(button)
        # While an update installs this is all the page shows: the real progress, and the step it is on.
        self.installing, self._pulse = False, 0
        self.progress_bar = Gtk.ProgressBar(hexpand=True, css_classes=["update-progress"])
        self.progress_percent = Gtk.Label(label="", css_classes=["update-percent"], halign=Gtk.Align.START)
        # the step changes with a crossfade; the bar and the percentage move together, eased, instead of jumping
        self.progress_step = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=250,
                                       hhomogeneous=False, vhomogeneous=False, halign=Gtk.Align.START)
        self._step_flip, self._step_text = 0, ""
        self._shown, self._animation = 0.0, None
        self.progress_note = Gtk.Label(label=_("Nothing restarts the computer by itself."), css_classes=["dim-label", "caption"],
                                       halign=Gtk.Align.START)
        self.progress = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, visible=False, margin_top=8)
        for widget in (self.progress_percent, self.progress_bar, self.progress_step, self.progress_note):
            self.progress.append(widget)
        self.add(self.progress)
        auto = self.group(_("Automatic updates"), _("Nothing restarts the computer by itself."))
        self.auto_group = auto
        self.switches = {}
        for key, title in (("ota.auto_check", _("Check automatically")), ("ota.auto_update", _("Install automatically"))):
            row = Adw.SwitchRow(title=title)
            row.connect("notify::active", lambda r, _p, k=key: self.set_switch(r, k))
            self.switches[key] = row
            auto.add(row)
        # Less common ways to update are behind one button, so the page keeps to checking, installing and restarting.
        self.advanced_button = text_button(_("Advanced"), self.show_advanced, "pill")
        self.advanced_button.set_halign(Gtk.Align.START)
        self.add(self.advanced_button)

    def show_advanced(self):
        dialog = Adw.Dialog(title=_("Advanced"), content_width=480)
        group = Adw.PreferencesGroup(description=_("Other ways to update. Every update is checked against the trusted keys."))
        row = Adw.ActionRow(title=_("Install from a file"), subtitle=_("An update archive (.tar.zst) you built or were given."), activatable=True)
        row.add_suffix(icons.image("go-next-symbolic"))
        row.connect("activated", lambda _r: (dialog.close(), self.choose_file()))
        group.add(row)
        page = Adw.PreferencesPage()
        page.add(group)
        toolbar = Adw.ToolbarView(content=page)
        toolbar.add_top_bar(Adw.HeaderBar())
        dialog.set_child(toolbar)
        dialog.present(self.win)

    def set_switch(self, row, key):
        if getattr(row, "_loading", False):
            return
        value = row.get_active()

        def failed(_e):
            self.load_switch(key, row)
        self.ask("Config", "Set", "(sv)", (key, GLib.Variant.new_boolean(value)), None, failed)

    def load_switch(self, key, row):
        def got(value):
            if isinstance(value, bool):
                row._loading = True
                row.set_active(value)
                row._loading = False
        self.ask("Config", "Get", "(s)", (key,), got)

    def load(self):
        for key, row in self.switches.items():
            self.load_switch(key, row)

        def pending(value):
            self.pending = value
            self.show()

        def available(value):
            self.available = value
            self.show()
        self.ask("Updates", "Pending", None, None, pending)
        self.ask("Updates", "Available", None, None, available)
        self.adopt_running_install()

    def show(self):
        if self.installing:                      # the install view owns the page until the job ends
            return
        style, text = model.update_status(self.available, self.pending)
        self.status.remove_css_class("available")
        if style:
            self.status.add_css_class(style)
        self.status.set_label(text)
        self.install_button.set_visible(bool(self.available.get("available")) and not self.pending)
        self.restart_button.set_visible(bool(self.pending))

    # -- the install view --------------------------------------------------------------------

    def begin_install(self):
        """Hide everything but the progress, and show it. Called when an install starts here or is found already running."""
        if self.installing:
            return
        self.installing = True
        self.error.set_revealed(False)
        self.actions.set_visible(False)
        for group in (self.auto_group, self.advanced_button):
            group.set_visible(False)
        self.status.remove_css_class("available")
        self.status.set_label(model.installing_title(self.available.get("version", "") if self.available.get("available") else ""))
        self._show_fraction(0.0)
        self.progress_percent.set_label("")
        self._set_step(_("Starting…"), animate=False)
        self.progress.set_visible(True)
        self._pulse = GLib.timeout_add(150, self._pulse_tick)

    def _pulse_tick(self):
        if not self.installing:
            return False
        if self._fraction < 0:
            self.progress_bar.pulse()
        return True

    _fraction = -1.0

    def job_event(self, kind, *args):
        """The job's step and progress, as the daemon reports them (the fraction covers the whole install, download included)."""
        if kind == "step":
            self._set_step(args[1])
        elif kind == "progress":
            self._fraction = args[0]
            self._ease_to(max(0.0, min(1.0, args[0])))

    def _set_step(self, text, animate=True):
        """Show the step the install is on; a new step fades in over the old one."""
        if text == self._step_text:
            return
        self._step_text = text
        self._step_flip += 1
        label = Gtk.Label(label=text, css_classes=["dim-label"], wrap=True, justify=Gtk.Justification.LEFT, xalign=0)
        name = f"step{self._step_flip}"
        previous = self.progress_step.get_visible_child()
        self.progress_step.add_named(label, name)
        if not animate:
            self.progress_step.set_transition_type(Gtk.StackTransitionType.NONE)
        self.progress_step.set_visible_child(label)
        self.progress_step.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        if previous is not None:
            GLib.timeout_add(400, lambda: self.progress_step.remove(previous) and False)

    def _show_fraction(self, fraction):
        self._shown = fraction
        self.progress_bar.set_fraction(fraction)
        self.progress_percent.set_label(model.percent_text(fraction) if self._fraction >= 0 else "")

    def _ease_to(self, target):
        """Move the bar and the percentage to `target` over a moment (longer for a bigger jump), never backwards."""
        if self._animation is not None:
            self._animation.skip()
        target = max(target, self._shown)
        if target == self._shown:
            return
        self._animation = Adw.TimedAnimation.new(
            self.progress_bar, self._shown, target, model.ease_milliseconds(target - self._shown),
            Adw.CallbackAnimationTarget.new(self._show_fraction))
        self._animation.set_easing(Adw.Easing.EASE_OUT_CUBIC)
        self._animation.play()

    def job_finished(self, problem):
        """The install ended: bring the page back. A problem is shown on the page; a success is shown by the reloaded state."""
        self.installing = False
        self._fraction = -1.0
        if self._animation is not None:
            self._animation.skip()
            self._animation = None
        self._shown, self._step_text = 0.0, ""
        self.progress.set_visible(False)
        self.actions.set_visible(True)
        for group in (self.auto_group, self.advanced_button):
            group.set_visible(True)
        if problem:
            self.error.set_title(problem)
            self.error.set_revealed(True)
        # the buttons follow what is available: load() sets them again

    def adopt_running_install(self):
        """An update that is already installing (the automatic one, or started elsewhere) shows here too."""
        if self.installing:
            return

        def listed(paths):
            for path in paths or []:
                self.win.backend.properties(path, lambda props, error, p=path: props and self.adopt(p, props))
        self.ask("Manager", "ListJobs", None, None, listed, lambda _e: None)

    def adopt(self, path, props):
        if self.installing or props.get("State") != "running" or props.get("Kind") not in model.INSTALL_KINDS:
            return
        self.begin_install()
        self.win.run_job(lambda callback: callback(path, None), lambda r: self.win.toast(
            _("Version {version} is ready. Restart to use it.").format(version=r.get("version", ""))), _("Installing the update…"), watch=self)

    def check(self):
        self.check_button.set_sensitive(False)
        self.status.set_label(_("Looking for updates…"))

        def got(value):
            self.check_button.set_sensitive(True)
            self.available = value
            self.show()
            if not value.get("available"):
                self.status.set_label(_("Your system is up to date."))

        def failed(error):
            self.check_button.set_sensitive(True)
            no_source = error.name == "Unavailable" and "no update source" in error.message
            self.status.set_label(_("No update source is set up yet.") if no_source else model.error_text(error.name, error.message))
        self.ask("Updates", "Check", None, None, got, failed, timeout=120_000)

    def install(self):
        self.begin_install()
        self.win.run_job(self.win.job_call("Updates", "InstallLatest", None, None),
                         lambda r: self.win.toast(_("Version {version} is ready. Restart to use it.").format(version=r.get("version", ""))),
                         _("Installing the update…"), watch=self)

    def choose_file(self):
        def chosen(path):
            kind, problem = model.classify_source(path)
            if kind != "file":
                self.win.toast(problem or _("That file cannot be used."))
                return
            self.win.confirm_choice(
                _("Install this update?"), f"{os.path.basename(path)}\n\nThe signature is checked against the trusted keys.",
                [("ok", _("Install"), "suggested")], lambda response: self.install_file(path) if response == "ok" else None)
        self.win.choose_file(_("Choose an update file"), ("*.tar.zst", "*.tar", "*.zst"), _("Update archives"), chosen)

    def install_file(self, path):
        opened = self.win.open_fd(path)
        if opened is None:
            return
        fds, index = opened
        self.begin_install()
        self.win.run_job(self.win.job_call("Updates", "Install", "(hsb)", (index, "", False), fds=fds),
                         lambda r: self.win.toast(_("Version {version} is ready. Restart to use it.").format(version=r.get("version", ""))),
                         _("Installing the update…"), watch=self)


# -- Bundles and extensions ----------------------------------------------------------------------

class Bundles(Page):
    def __init__(self, win):
        super().__init__(win)
        self.bundles_group = self.group(_("Installed bundles"), _("Extra software added to the system without changing it."),
                                        text_button(_("Update All"), lambda: win.run_job(
                                            win.job_call("Compat", "UpdateBundles", "(s)", ("",)),
                                            lambda _r: win.toast(_("Bundles are up to date.")), _("Updating bundles…"))))
        self.catalog_group = self.group(_("Available"))
        add = text_button(_("Add…"), self.choose_rpm)
        self.extensions_group = self.group(_("Extensions"), _("Single packages added as extensions."), add)

    def load(self):
        self.ask("Compat", "ListBundles", None, None, self.show_bundles)
        self.ask("Compat", "List", None, None, self.show_extensions)
        self.ask("Compat", "ListCatalog", None, None, self.show_catalog)

    def show_bundles(self, bundles):
        clear(self.bundles_group)
        if not bundles:
            self.empty(self.bundles_group, _("None installed"))
        for bundle in bundles:
            row = Adw.ExpanderRow(title=model.bundle_title(bundle), subtitle=model.bundle_subtitle(bundle))
            row.add_suffix(flat_button("user-trash-symbolic", _("Remove"), lambda n=bundle["name"]: self.win.confirm(
                f"Remove {n}?", _("Its software is taken away. Your files are not touched."), _("Remove"),
                lambda: self.win.run_job(self.win.job_call("Compat", "RemovePackages", "(sas)", (n, [])), None, _("Removing…")), True)))
            requested = set(bundle.get("requested", []))
            for name in model.package_names(bundle.get("packages", [])):
                package = Adw.ActionRow(title=name)
                if name in requested or name.rsplit("-", 2)[0] in requested:
                    package.set_subtitle(_("asked for"))
                row.add_row(package)
            add_row(self.bundles_group, row)

    def show_extensions(self, extensions):
        clear(self.extensions_group)
        if not extensions:
            self.empty(self.extensions_group, _("None installed"))
        for extension in extensions:
            row = Adw.ActionRow(title=extension.get("name", ""), subtitle=model.extension_subtitle(extension))
            row.add_suffix(flat_button("user-trash-symbolic", _("Remove"), lambda n=extension["name"]: self.win.confirm(
                f"Remove {n}?", _("The extension is removed."), _("Remove"),
                lambda: self.win.run_job(self.win.job_call("Compat", "Remove", "(s)", (n,)), None, _("Removing…")), True)))
            add_row(self.extensions_group, row)

    def show_catalog(self, entries):
        clear(self.catalog_group)
        shown = [e for e in entries if not e.get("installed")]
        self.catalog_group.set_visible(bool(shown))
        for entry in shown:
            row = Adw.ExpanderRow(title=entry.get("title") or entry.get("name", ""), subtitle=model.shorten(entry.get("description", "")))
            row.add_suffix(text_button(_("Install"), lambda e=entry: self.install_entry(e)))
            if entry.get("description"):
                about = Gtk.Label(label=entry["description"], wrap=True, xalign=0, margin_top=8, margin_bottom=8,
                                  margin_start=12, margin_end=12, css_classes=["dim-label"])
                holder = Adw.ActionRow(activatable=False)
                holder.set_child(about)
                row.add_row(holder)
            for name in model.package_names(entry.get("packages", [])):
                row.add_row(Adw.ActionRow(title=name))
            add_row(self.catalog_group, row)

    def install_entry(self, entry):
        enable = bool(entry.get("needs_enabling"))
        title = entry.get("title") or entry["name"]

        def go():
            self.win.run_job(self.win.job_call("Compat", "InstallCatalog", "(ssb)", (entry["name"], "", enable)),
                             lambda _r: self.win.toast(f"{title} is installed."), _("Installing…"))
        notice = model.catalog_notice(entry)
        if notice:
            self.win.confirm(f"Install {title}?", notice, _("Install"), go)
        else:
            go()

    def choose_rpm(self):
        def chosen(path):
            problem = model.classify_rpm(path)
            if problem:
                self.win.toast(problem)
                return
            opened = self.win.open_fd(path)
            if opened is None:
                return
            fds, index = opened

            def report(values):
                ok, text = model.inspect_summary(values)
                if not ok:
                    self.win.alert(_("This package does not fit"), text)
                    return
                self.win.confirm(f"Add {os.path.basename(path)}?", text, _("Add"), lambda: self.add_rpm(path))
            self.ask("Compat", "Inspect", "(h)", (index,), report, fds=fds)
        self.win.choose_file(_("Choose a package"), ("*.rpm",), _("RPM packages"), chosen)

    def add_rpm(self, path):
        opened = self.win.open_fd(path)
        if opened is None:
            return
        fds, index = opened
        self.win.run_job(self.win.job_call("Compat", "Install", "(hb)", (index, False), fds=fds),
                         lambda _r: self.win.toast(_("The extension is installed.")), _("Installing…"))


# -- Repositories --------------------------------------------------------------------------------

class Repositories(Page):
    def __init__(self, win):
        super().__init__(win)
        buttons = Gtk.Box(spacing=6)
        buttons.append(text_button(_("Refresh"), lambda: win.run_job(win.job_call("Repos", "Refresh", "(asb)", ([], False)),
                                                                  lambda _r: win.toast(_("Repositories are up to date.")), _("Refreshing…"))))
        buttons.append(text_button(_("Add…"), self.add_dialog))
        self.group_ = self.group(_("Package sources"), _("Where bundles get their software. Every source must be signed."), buttons)
        self.find = Gtk.SearchEntry(placeholder_text=_("Find a package in these sources"))
        self.find.connect("activate", lambda e: self.search(e.get_text().strip()))
        self.add(self.find)
        self.results = self.group(_("Results"))
        self.results.set_visible(False)
        self.apps = AppSourcesSection(self)
        image = self.group(_("System image"))
        row = Adw.ActionRow(title=_("Base packages"), subtitle=_("Everything the system image contains."), activatable=True)
        row.add_suffix(icons.image("go-next-symbolic"))
        row.connect("activated", lambda _r: self.show_packages())
        image.add(row)
        self.packages = None

    def show_packages(self):
        if self.packages is None:
            self.packages = PackagesDialog(self)
            self.packages.load()
        self.packages.present(self.win)

    def load(self):
        self.ask("Repos", "List", None, None, self.show)
        self.apps.load()

    def show(self, repos):
        clear(self.group_)
        if not repos:
            self.empty(self.group_, _("No repositories"))
        for repo in repos:
            row = Adw.SwitchRow(title=model.repo_title(repo), subtitle=model.repo_subtitle(repo))
            row._loading = True
            row.set_active(bool(repo.get("enabled")))
            row._loading = False
            row.connect("notify::active", lambda r, _p, a=repo["alias"]: self.toggle(r, a))
            if repo.get("shipped"):
                row.add_suffix(spacer())
            else:
                row.add_suffix(flat_button("user-trash-symbolic", _("Remove"), lambda a=repo["alias"], t=model.repo_title(repo): self.win.confirm(
                    f"Remove {t}?", _("Bundles that use it must be removed first."), _("Remove"),
                    lambda: self.win.run_job(self.win.job_call("Repos", "Remove", "(s)", (a,)), None, _("Removing…")), True)))
            add_row(self.group_, row)

    def search(self, term):
        if len(term) < 2:
            return
        self.results.set_visible(True)
        self.results.set_description(_("Searching\u2026"))
        clear(self.results)

        def got(packages):
            clear(self.results)
            shown = packages[:40]
            self.results.set_description(_.ngettext("{count} found", "{count} found", len(packages)).format(count=len(packages)) + (_(" (showing the first 40)") if len(packages) > 40 else ""))
            for package in shown:
                row = Adw.ActionRow(title=package.get("name", ""), subtitle=" \u00b7 ".join(
                    p for p in (package.get("evr", ""), package.get("repo", ""), package.get("summary", "")) if p))
                row.add_suffix(text_button(_("Add to Bundle\u2026"), lambda n=package.get("name", ""): self.add_to_bundle(n)))
                add_row(self.results, row)
        self.ask("Repos", "Search", "(s)", (term,), got, timeout=120_000)

    def add_to_bundle(self, package):
        entry = Gtk.Entry(text="my-software", placeholder_text=_("Bundle name"))
        dialog = Adw.AlertDialog(heading=_("Add {package} to a bundle").format(package=package),
                                 body=_("A bundle is one group of extra software. A new name makes a new bundle; an existing name adds to it."))
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("ok", _("Add"))
        dialog.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_close_response("cancel")

        def response(_d, r):
            name = model.alias_from(entry.get_text())
            if r == "ok" and name:
                self.win.run_job(self.win.job_call("Compat", "InstallPackages", "(sasas)", (name, [package], [])),
                                 lambda _r: self.win.toast(_("{package} was added to {bundle}.").format(package=package, bundle=name)), _("Adding {package}").format(package=package))
        dialog.connect("response", response)
        dialog.present(self.win)

    def toggle(self, row, alias):
        if getattr(row, "_loading", False):
            return
        self.win.run_job(self.win.job_call("Repos", "SetEnabled", "(sb)", (alias, row.get_active())), None, _("Changing…"))

    def add_dialog(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        name = Gtk.Entry(placeholder_text=_("Name"))
        url = Gtk.Entry(placeholder_text=_("https://example.org/repo"))
        key = Gtk.TextView(wrap_mode=Gtk.WrapMode.CHAR, height_request=110, monospace=True)
        frame = Gtk.Frame(child=Gtk.ScrolledWindow(child=key))
        for widget in (name, url, Gtk.Label(label=_("Public signing key (the text of the .asc file)"), xalign=0, css_classes=["dim-label"]), frame):
            box.append(widget)
        dialog = Adw.AlertDialog(heading=_("Add a repository"), body=_("Only add sources you trust: their software is installed as bundles."))
        dialog.set_extra_child(box)
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("ok", _("Continue"))
        dialog.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_close_response("cancel")

        def response(_d, r):
            if r != "ok":
                return
            buffer = key.get_buffer()
            text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)
            problem = model.repo_form_problem(name.get_text(), url.get_text().strip(), text)
            if problem:
                self.win.toast(problem)
                return
            self.inspect_key(name.get_text().strip(), url.get_text().strip(), text)
        dialog.connect("response", response)
        dialog.present(self.win)

    def inspect_key(self, name, url, key):
        def got(keys):
            if not keys:
                self.win.toast(_("That is not a usable public key."))
                return
            lines = [f"{k.get('owner', '')}\n{k.get('fingerprint', '')}" for k in keys]
            self.win.confirm(f"Trust this key for {name}?", "\n\n".join(lines) + "\n\nSoftware signed with it will be installed.", _("Trust and Add"),
                             lambda: self.win.run_job(self.win.job_call(
                                 "Repos", "Add", "(sssis)", (model.alias_from(name), name, url, 99, key)), None, _("Adding…")))
        self.ask("Repos", "InspectKey", "(s)", (key,), got)


# -- Application sources (Flatpak remotes) -------------------------------------------------------

class AppSourcesSection:
    """The Flatpak sources, as a group on the Repos page. `page` is the host: it supplies the group, the calls and the window."""

    def __init__(self, page):
        self.page, self.win, self.ask, self.empty = page, page.win, page.ask, page.empty
        self.group_ = page.group(_("Application sources"), _("Where Flatpak applications come from. Every source must be signed. They also "
                                 "show up in app stores such as Bazaar."), text_button(_("Add\u2026"), self.add_dialog))

    def load(self):
        self.ask("Apps", "ListRemotes", None, None, self.show)

    def show(self, remotes):
        clear(self.group_)
        if not remotes:
            self.empty(self.group_, _("No sources. Flathub is added when the computer is first online."))
        for remote in remotes:
            row = Adw.SwitchRow(title=remote.get("title") or remote["name"], subtitle=model.remote_subtitle(remote))
            row._loading = True
            row.set_active(bool(remote.get("enabled")))
            row._loading = False
            row.connect("notify::active", lambda r, _p, n=remote["name"]: self.toggle(r, n))
            if remote.get("default"):
                row.add_suffix(spacer())
            else:
                row.add_suffix(flat_button("user-trash-symbolic", _("Remove"), lambda n=remote["name"], t=remote.get("title") or remote["name"]: self.win.confirm(
                    f"Remove {t}?", _("Applications installed from it must be removed first."), _("Remove"),
                    lambda: self.win.run_job(self.win.job_call("Apps", "RemoveRemote", "(s)", (n,)), None, _("Removing\u2026")), True)))
            add_row(self.group_, row)

    def toggle(self, row, name):
        if getattr(row, "_loading", False):
            return
        self.win.run_job(self.win.job_call("Apps", "SetRemoteEnabled", "(sb)", (name, row.get_active())), None, _("Changing\u2026"))

    def add_dialog(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        location = Gtk.Entry(placeholder_text=_("https://example.org/apps.flatpakrepo"))
        name = Gtk.Entry(placeholder_text=_("Short name, for example acme"))
        title = Gtk.Entry(placeholder_text=_("Title (optional)"))
        key = Gtk.TextView(wrap_mode=Gtk.WrapMode.CHAR, height_request=90, monospace=True)
        location.connect("changed", lambda e: not name.get_text() and name.set_text(model.suggest_remote_name(e.get_text())))
        for widget in (location, name, title, Gtk.Label(label=_("Public signing key (only if the address is not a .flatpakrepo file)"), xalign=0,
                                                         css_classes=["dim-label"]), Gtk.Frame(child=Gtk.ScrolledWindow(child=key))):
            box.append(widget)
        dialog = Adw.AlertDialog(heading=_("Add an application source"), body=_("Only add sources you trust: their applications run on this computer."))
        dialog.set_extra_child(box)
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("ok", _("Continue"))
        dialog.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_close_response("cancel")

        def response(_d, r):
            if r != "ok":
                return
            buffer = key.get_buffer()
            text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)
            problem = model.remote_form_problem(name.get_text(), location.get_text().strip(), text)
            if problem:
                self.win.toast(problem)
                return
            self.inspect(name.get_text().strip(), location.get_text().strip(), text, title.get_text().strip())
        dialog.connect("response", response)
        dialog.present(self.win)

    def inspect(self, name, location, key, title):
        def got(info):
            self.win.confirm(f"Trust {title or info.get('title') or name}?", model.remote_trust_text(info), _("Trust and Add"),
                             lambda: self.win.run_job(self.win.job_call("Apps", "AddRemote", "(ssss)", (name, location, key, title)), None, _("Adding\u2026")))
        self.ask("Apps", "InspectRemote", "(ss)", (location, key), got, timeout=60_000)


# -- Base packages -------------------------------------------------------------------------------

class PackagesDialog(Adw.Dialog):
    """The base packages, in a list that pops up over the Repos page."""

    def __init__(self, page):
        super().__init__(title=_("Base Packages"), content_width=560, content_height=640)
        self.page = page
        self.store = Gtk.StringList()
        self.count = Gtk.Label(label="", css_classes=["dim-label"], xalign=0)
        self.search = Gtk.SearchEntry(placeholder_text=_("Search the system's packages"))
        flt = Gtk.StringFilter(expression=Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"),
                               ignore_case=True, match_mode=Gtk.StringFilterMatchMode.SUBSTRING)
        self.search.connect("search-changed", lambda e: (flt.set_search(e.get_text()), self.update_count()))
        self.filtered = Gtk.FilterListModel(model=self.store, filter=flt)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", lambda _f, item: item.set_child(Gtk.Label(xalign=0, margin_top=5, margin_bottom=5, margin_start=12,
                                                                         margin_end=12, ellipsize=3)))
        factory.connect("bind", lambda _f, item: item.get_child().set_label(item.get_item().get_string().replace("\t", "   \u00b7   ")))
        self.view = Gtk.ListView(model=Gtk.NoSelection(model=self.filtered), factory=factory)
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        column.append(Gtk.Label(label=_("What the read-only system is made of. Changes come with system updates, not from here."),
                                xalign=0, wrap=True, css_classes=["dim-label"]))
        column.append(self.search)
        column.append(self.count)
        column.append(Gtk.ScrolledWindow(child=self.view, vexpand=True, css_classes=["card"]))
        toolbar = Adw.ToolbarView(content=column)
        toolbar.add_top_bar(Adw.HeaderBar())
        self.set_child(toolbar)
        self.set_focus(self.search)

    def update_count(self):
        total, shown = self.store.get_n_items(), self.filtered.get_n_items()
        self.count.set_label(_.ngettext("{count} package", "{count} packages", total).format(count=total) if shown == total else _("{shown} of {total} packages").format(shown=shown, total=total))

    def load(self):
        def got(packages):
            self.store.splice(0, self.store.get_n_items(), [f"{n}\t{v}" for n, v in
                                                          sorted((p.get("name", ""), p.get("version", "")) for p in packages)])
            self.update_count()
        self.page.ask("Manager", "ListBasePackages", None, None, got, timeout=120_000)


# -- Boot slots ----------------------------------------------------------------------------------

class Slots(Page):
    def __init__(self, win):
        super().__init__(win)
        self.slots_group = self.group(_("Boot slots"), _("Two copies of the system. An update goes to the one that is not running."))
        restart = self.group()
        row = Adw.ActionRow(title=_("Restart"), subtitle=_("Open applications will be closed."))
        row.add_suffix(text_button(_("Restart…"), win.ask_restart))
        restart.add(row)

    def load(self):
        self.ask("Boot", "GetSlots", None, None, self.show)

    def show(self, slots):
        clear(self.slots_group)
        for slot in sorted(slots, key=lambda s: s["name"]):
            row = Adw.ActionRow(title=model.slot_title(slot), subtitle=model.slot_subtitle(slot))
            for action in model.slot_actions(slot):
                row.add_suffix(text_button(model.slot_action_text(action), lambda s=slot, a=action: self.choose(s, a)))
            if model.slot_can_release(slot):
                row.add_suffix(flat_button("user-trash-symbolic", _("Empty this slot"), lambda s=slot: self.release(s)))
            add_row(self.slots_group, row)

    def choose(self, slot, action):
        heading, body = model.slot_confirm(slot, action)
        method = "SetNextBoot" if action == "once" else "SetDefaultSlot"
        self.win.confirm(heading, body, model.slot_action_text(action),
                         lambda: self.win.run_job(self.win.job_call("Boot", method, "(s)", (slot["name"],), timeout=60_000),
                                                  lambda _r: self.win.toast(_("Done. Restart to use it.")), _("Changing the boot choice…")))

    def release(self, slot):
        self.win.confirm(f"Empty {model.slot_title(slot)}?", _("Its system is removed. The next update has more room to choose from, "
                         "but this slot cannot be started until then."), _("Empty Slot"),
                         lambda: self.win.run_job(self.win.job_call("Boot", "ReleaseSlot", "(s)", (slot["name"],), timeout=120_000),
                                                  None, _("Emptying the slot…")), True)


# -- Encryption ----------------------------------------------------------------------------------

class Encryption(Page):
    def __init__(self, win):
        super().__init__(win)
        self.summary = self.group()
        self.keys = self.group(_("Ways to unlock"))

    def load(self):
        self.ask("Manager", "GetEncryptionStatus", None, None, self.show)

    def show(self, status):
        view = model.encryption_view(status)
        clear(self.summary)
        row = Adw.ActionRow(title=view["headline"], subtitle=view["detail"])
        row.add_prefix(icons.image("emblem-ok-symbolic" if view["good"] and status.get("encrypted") else "dialog-warning-symbolic"))
        add_row(self.summary, row)
        clear(self.keys)
        self.keys.set_visible(bool(view["rows"]))
        for title, subtitle in view["rows"]:
            add_row(self.keys, Adw.ActionRow(title=title, subtitle=subtitle))


# -- Remote access -------------------------------------------------------------------------------

class Remote(Page):
    """SSH on or off. Sign-in is by key only: password sign-in is not offered here (`foundation remote ssh on --allow-password` still exists)."""

    def __init__(self, win):
        super().__init__(win)
        self.status, self.keys = {}, []
        self.ssh_group = self.group(_("SSH"), _("Sign in from another computer over the network, with an authorized key."))
        self.ssh_row = Adw.SwitchRow(title=_("Remote login (SSH)"))
        self.ssh_row._loading = False
        self.ssh_group.add(self.ssh_row)
        self.ssh_row.connect("notify::active", lambda r, _p: None if r._loading else self.request_ssh(r.get_active()))
        self.keys_group = self.group(_("Authorized keys"), _("Computers that may sign in without a password."), text_button(_("Add\u2026"), self.add_dialog))

    def load(self):
        self.ask("Remote", "GetStatus", None, None, self.show_status)
        self.ask("Remote", "ListKeys", "(s)", ("",), self.show_keys)

    def is_on(self):
        return bool(self.status.get("enabled") or self.status.get("active"))

    def password_allowed(self):
        return bool(self.status.get("password_auth", False))       # only set elsewhere (the command line); kept as it is

    def show_status(self, status):
        self.status = status
        title, detail = model.remote_summary(status)
        self.ssh_row.set_subtitle(f"{title}" + (f" \u00b7 {detail}" if detail else ""))
        self.ssh_row.set_sensitive(status.get("installed", False))
        self.set_switches()

    def set_switches(self):
        self.ssh_row._loading = True
        self.ssh_row.set_active(self.is_on())
        self.ssh_row._loading = False

    def request_ssh(self, enable):
        if enable and model.ssh_needs_a_way_in(bool(self.keys), self.password_allowed()):
            self.set_switches()                                  # nothing has changed yet: put the switch back
            self.win.confirm_choice(
                _("Add a key first"),
                _("No user has an SSH key, so nobody could sign in. Add a key, then turn remote login on."),
                [("key", _("Add a Key…"), "suggested")],
                lambda response: self.add_dialog() if response == "key" else None)
            return
        self.apply(enable)

    def apply(self, enable):
        self.win.run_job(self.win.job_call("Remote", "SetSsh", "(bb)", (bool(enable), self.password_allowed())),
                         None, _("Changing remote access\u2026"))

    def show_keys(self, keys):
        self.keys = list(keys or [])
        clear(self.keys_group)
        if not keys:
            self.empty(self.keys_group, _("No keys"))
        for key in keys:
            row = Adw.ActionRow(title=model.key_title(key), subtitle=model.key_subtitle(key))
            row.add_suffix(flat_button("user-trash-symbolic", _("Remove"), lambda k=key: self.win.confirm(
                _("Remove this key?"), f"{model.key_title(k)} can no longer sign in with it.", _("Remove"),
                lambda: self.win.run_job(self.win.job_call("Remote", "RemoveKey", "(ss)", (k["user"], k["fingerprint"])), None, _("Removing…")), True)))
            add_row(self.keys_group, row)

    def add_dialog(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        user = Gtk.Entry(text=GLib.get_user_name(), placeholder_text=_("User"))
        key = Gtk.TextView(wrap_mode=Gtk.WrapMode.CHAR, height_request=90, monospace=True)
        box.append(user)
        box.append(Gtk.Frame(child=Gtk.ScrolledWindow(child=key)))
        dialog = Adw.AlertDialog(heading=_("Add an SSH key"), body=_("Paste the public key (one line, from a .pub file)."))
        dialog.set_extra_child(box)
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("ok", _("Add"))
        dialog.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_close_response("cancel")

        def response(_d, r):
            if r != "ok":
                return
            buffer = key.get_buffer()
            text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False).strip()
            problem = model.key_form_problem(user.get_text(), text)
            if problem:
                self.win.toast(problem)
                return
            self.win.run_job(self.win.job_call("Remote", "AddKey", "(ss)", (user.get_text().strip(), text)), None, _("Adding the key…"))
        dialog.connect("response", response)
        dialog.present(self.win)


# -- Advanced ------------------------------------------------------------------------------------

class SettingsSection:
    """The registered settings of one area, grouped by their prefix, each one row of the type the schema gives it. `page` is the host."""

    def __init__(self, page, area):
        self.page, self.area, self.win, self.ask = page, area, page.win, page.ask
        self.groups, self._rows = {}, {}

    def load(self):
        def listed(values):
            for key in sorted(k for k in values if model.setting_area(k) == self.area):
                self.ask("Config", "Describe", "(s)", (key,), lambda info, k=key, v=values[key]: self.build(k, info, v))
        self.ask("Config", "List", None, None, listed)

    def group_for(self, key):
        title = model.config_group(key)
        if title not in self.groups:
            self.groups[title] = self.page.group(title)
        return self.groups[title]

    def build(self, key, info, value):
        group = self.group_for(key)
        old = self._rows.get(key)
        if old is not None:
            group.remove(old)
        kind = info.get("type", "s")
        writable = info.get("writable", True)
        description = info.get("description", "")
        title = model.config_title(key)
        if kind == "b":
            row = Adw.SwitchRow(title=title, subtitle=description)
            row.set_active(bool(value))
            row.connect("notify::active", lambda r, _p: self.set(key, GLib.Variant.new_boolean(r.get_active())))
        elif info.get("choices"):
            choices = list(info["choices"])
            row = Adw.ComboRow(title=title, subtitle=description, model=Gtk.StringList.new(choices))
            row.set_selected(choices.index(value) if value in choices else 0)
            row.connect("notify::selected", lambda r, _p: self.set(key, GLib.Variant.new_string(choices[r.get_selected()])))
        else:
            row = Adw.EntryRow(title=title, text=str(value))
            row.set_show_apply_button(True)
            row.connect("apply", lambda r: self.set(key, GLib.Variant.new_string(r.get_text()) if kind == "s"
                                                     else GLib.Variant.new_int32(int(r.get_text() or 0))))
        row.set_sensitive(writable)
        self._rows[key] = row
        group.add(row)

    def set(self, key, variant):
        self.ask("Config", "Set", "(sv)", (key, variant), None, lambda e: (self.win.toast(model.error_text(e.name, e.message)), self.load_one(key)))

    def load_one(self, key):
        self.ask("Config", "Get", "(s)", (key,), lambda v: self.ask(
            "Config", "Describe", "(s)", (key,), lambda info: self.build(key, info, v)))


class Advanced(Remote):
    """Remote access, then any other setting meant for experienced users."""

    def __init__(self, win):
        super().__init__(win)
        self.settings = SettingsSection(self, "advanced")

    def load(self):
        super().load()
        self.settings.load()


# -- Developer options ---------------------------------------------------------------------------

class Developer(Page):
    """Everything meant for people who build or repair the system. The sidebar shows this page only while developer mode is on."""

    def __init__(self, win):
        super().__init__(win)
        group = self.group(_("Developer mode"), _("While it is on, this page is in the sidebar."))
        self.mode_row = Adw.SwitchRow(title=_("Developer options"), subtitle=_("Turn off to hide these options again."))
        self.mode_row._loading = False
        self.mode_row.connect("notify::active", lambda r, _p: None if r._loading else self.set_mode(r.get_active()))
        group.add(self.mode_row)
        self.settings = SettingsSection(self, "developer")

    def set_mode(self, on):
        def failed(error):
            self.mode_row._loading = True
            self.mode_row.set_active(not on)
            self.mode_row._loading = False
            self.win.toast(model.error_text(error.name, error.message))

        def done(_value=None):
            self.win.update_developer()
        self.ask("Config", "Set", "(sv)", ("system.developer_mode", GLib.Variant.new_boolean(on)), done, failed)

    def load(self):
        self.mode_row._loading = True
        self.mode_row.set_active(True)
        self.mode_row._loading = False
        self.settings.load()


# -- Activity ------------------------------------------------------------------------------------

class Activity(Page):
    def __init__(self, win):
        super().__init__(win)
        self.jobs_group = self.group(_("Recent changes"), _("What the system did on request, newest first. foundationd keeps the last fifty."))

    def load(self):
        self.ask("Manager", "ListJobs", None, None, self.show)

    def show(self, paths):
        clear(self.jobs_group)
        if not paths:
            self.empty(self.jobs_group, _("Nothing yet since the system started"))
        for path in reversed(paths):
            self.win.backend.properties(path, lambda props, error, p=path: props and self.add_job(p, props))

    def add_job(self, path, props):
        job = {k: props[k] for k in props}
        row = Adw.ExpanderRow(title=model.job_title(job.get("Kind", "")), subtitle=model.job_subtitle(job))
        log = Gtk.Label(label="", xalign=0, wrap=True, selectable=True, css_classes=["monospace", "dim-label"],
                        margin_top=8, margin_bottom=8, margin_start=12, margin_end=12)
        holder = Adw.ActionRow(activatable=False)
        holder.set_child(log)
        row.add_row(holder)

        def expanded(_r, _p):
            if row.get_expanded() and not log.get_label():
                self.ask("org.ersa.Foundation1.Job", "Logs", "(i)", (60,), lambda lines: log.set_label("\n".join(lines) or "No log."),
                             path=path)
        row.connect("notify::expanded", expanded)
        add_row(self.jobs_group, row)


# -- Ersa ID -------------------------------------------------------------------------------------

def view_state_hidden(settings):
    """No device row when there is no account provider to link to (nothing set up, or switched off)."""
    return not (settings.get("configured") and settings.get("enabled"))


class ErsaId(Page):
    """The person's identity at the provider named in the settings: profile (photo, name, email), sign in and sign out. The sign-in is
    the device flow (a code to approve on any device), run in a thread so the window stays alive. Devices are not shown: there is no
    devices service yet."""

    def __init__(self, win):
        super().__init__(win)
        self.settings, self.cancelled, self.signing_in, self.pictures = identity.settings_from({}), False, False, {}
        self.epoch = 0                       # bumped by every sign-in and sign-out, so a slower answer from before it is ignored
        hero = hero_box()
        self.avatar = Adw.Avatar(size=96, show_initials=True, halign=Gtk.Align.START)
        self.name = Gtk.Label(label="", css_classes=["title-1"], halign=Gtk.Align.START, wrap=True)
        self.email = Gtk.Label(label="", css_classes=["dim-label"], halign=Gtk.Align.START, wrap=True, selectable=True)
        for widget in (self.avatar, self.name, self.email):
            hero.append(widget)
        self.add(hero)
        self.code_group = self.group(_("Approve this sign-in"), _("Open the page on any device and enter this code."))
        self.code = Gtk.Label(label="", css_classes=["title-1"], selectable=True, halign=Gtk.Align.START, margin_top=6, margin_bottom=6)
        self.code.add_css_class("monospace")
        code_row = Adw.PreferencesRow(child=self.code, activatable=False)
        self.code_group.add(code_row)
        self.open_button = text_button(_("Open the Sign-in Page"), lambda: self.open_page(), "suggested-action", "pill")
        self.cancel_button = text_button(_("Cancel"), lambda: self.cancel(), "pill")
        self.sign_in_button = text_button(_("Sign In"), lambda: self.sign_in(), "suggested-action", "pill")
        self.sign_out_button = text_button(_("Sign Out"), lambda: self.sign_out(), "pill")
        buttons = Gtk.Box(spacing=12, halign=Gtk.Align.START)
        for button in (self.sign_in_button, self.open_button, self.cancel_button, self.sign_out_button):
            buttons.append(button)
        self.add(buttons)
        self.device_group = self.group(_("This computer"), _("Linked computers show in your Ersa ID account, with their version and whether the last update worked."))
        self.device_row = Adw.ActionRow(title="")
        self.device_button = text_button("", lambda: self.device_action(), "pill")
        self.device_row.add_suffix(self.device_button)
        self.device_group.add(self.device_row)
        self.device_group.set_visible(False)
        self.devices_group = self.group(_("Your devices"), _("Computers linked to your Ersa ID account."))
        self.devices_group.set_visible(False)
        self.device_status, self.device_do, self.linking = {}, None, False
        self.verification = ""
        self.render({"state": "out", "name": "", "email": "", "initials": "", "provider": ""})

    def load(self):
        if self.signing_in:
            return
        self.ask("Config", "List", None, None, self.got_settings)

    def got_settings(self, values):
        if self.signing_in:                  # an answer to a request made before the sign-in began
            return
        self.settings = identity.settings_from(values or {})
        session = identity.load_session(self.settings["issuer"]) if self.settings["configured"] and self.settings["enabled"] else None
        reason = identity.signed_out_reason(self.settings["issuer"]) if self.settings["configured"] and not session else ""
        view = model.identity_view(self.settings, session, reason)
        self.render(view)
        if view["state"] == "in":
            threading.Thread(target=self.fetch_profile, args=(dict(self.settings), self.epoch), daemon=True).start()
        self.load_device(view["state"] == "in")

    # -- this computer -------------------------------------------------------------------------

    def load_device(self, signed_in):
        if view_state_hidden(self.settings):
            self.device_group.set_visible(False)
            return
        self.ask("Devices", "Status", None, None, lambda status: self.show_device(status, signed_in),
                 lambda _e: self.device_group.set_visible(False))          # a foundationd without Devices: nothing to show

    def show_device(self, status, signed_in):
        self.device_status = status
        view = model.device_view(status, signed_in)
        subtitle = view["subtitle"]
        if view["problem"]:
            subtitle = (subtitle + " " if subtitle else "") + view["problem"]
        self.device_row.set_title(view["title"])
        self.device_row.set_subtitle(subtitle)
        self.device_do = view["action"]
        self.device_button.set_visible(view["action"] is not None and not self.linking)
        self.device_button.set_label({"link": _("Link this computer"), "unlink": _("Unlink"), None: ""}[view["action"]])
        self.device_group.set_visible(True)
        if signed_in and status.get("url"):
            self.load_devices(status["url"], status.get("id", ""))
        else:
            self.devices_group.set_visible(False)

    def load_devices(self, url, this_id):
        threading.Thread(target=self.fetch_devices, args=(dict(self.settings), url, this_id, self.epoch), daemon=True).start()

    def fetch_devices(self, settings, url, this_id, epoch):
        """In a thread: the account's computers, from the account service, with the stored sign-in."""
        from foundation import devices
        try:
            found, problem = devices.list_devices(settings, url), ""
        except devices.DevicesError as error:
            found, problem = None, str(error)
        GLib.idle_add(self.show_devices, found, problem, this_id, epoch)

    def show_devices(self, found, problem, this_id, epoch):
        if epoch != self.epoch or self.signing_in:           # the person signed out or in again meanwhile
            return False
        clear(self.devices_group)
        self.devices_group.set_visible(True)
        if found is None:
            self.empty(self.devices_group, problem or _("Your devices could not be listed."))
        elif not found:
            self.empty(self.devices_group, _("No computers are linked yet."))
        for entry in model.device_rows(found or [], this_id, time.time()):
            row = Adw.ActionRow(title=entry["title"], subtitle=entry["subtitle"], activatable=False)
            row.add_prefix(icons.image("computer-symbolic"))
            if entry["this"]:
                row.add_suffix(Gtk.Label(label=_("This computer"), css_classes=["dim-label", "caption"], valign=Gtk.Align.CENTER))
            add_row(self.devices_group, row)
        return False

    def device_action(self):
        if self.device_do == "link":
            self.link_device()
        elif self.device_do == "unlink":
            self.win.confirm(_("Unlink this computer?"), _("It is removed from your Ersa ID account, stops reporting, and its device key is forgotten."),
                             _("Unlink"), self.unlink_device)

    def unlink_device(self, local_only=False):
        self.linking = True
        self.device_button.set_visible(False)
        self.device_row.set_subtitle(_("Unlinking…"))
        threading.Thread(target=self.run_unlink, args=(dict(self.settings), local_only), daemon=True).start()

    def run_unlink(self, settings, local_only):
        """In a thread: remove the computer from the account with the stored sign-in, then forget it here."""
        from foundation import devices
        from foundation.client import Client, ClientError
        try:
            client = Client(self.win.get_application().bus)
            devices.unlink_here(client) if local_only else devices.unlink(client, settings)
            GLib.idle_add(self.unlink_done, "", False)
        except devices.DevicesError as error:
            GLib.idle_add(self.unlink_done, str(error), True)
        except ClientError as error:
            GLib.idle_add(self.unlink_done, error.message, False)

    def unlink_done(self, problem, can_force):
        self.linking = False
        if problem and can_force:             # the account could not be told: offer to forget it here only
            self.win.confirm(_("Could not remove it from your account"), problem + " " + _("Unlink on this computer only? The account keeps listing it until you remove it on the website."),
                             _("Unlink Here"), lambda: self.unlink_device(True))
        elif problem:
            self.error.set_title(problem)
            self.error.set_revealed(True)
        else:
            self.win.toast(_("This computer was unlinked."))
        self.reload()
        return False

    def link_device(self):
        self.linking = True
        self.device_button.set_visible(False)
        self.device_row.set_subtitle(_("Linking…"))
        threading.Thread(target=self.run_link, args=(dict(self.settings), self.device_status.get("url", "")), daemon=True).start()

    def run_link(self, settings, url):
        """In a thread: the same linking as `foundation devices link`, with the sign-in already stored on this computer."""
        from foundation import devices
        from foundation.client import Client, ClientError
        try:
            devices.link_with_session(Client(self.win.get_application().bus), settings, url, socket.gethostname() or "This computer")
            GLib.idle_add(self.link_done, "")
        except (devices.DevicesError, ClientError) as error:
            GLib.idle_add(self.link_done, getattr(error, "message", None) or str(error))

    def link_done(self, problem):
        self.linking = False
        if problem:
            self.error.set_title(problem)
            self.error.set_revealed(True)
        self.reload()
        return False

    def fetch_profile(self, settings, epoch):
        """In a thread: the current profile, then the photo."""
        identity.refresh_profile(settings)
        session = identity.load_session(settings["issuer"])
        view = model.identity_view(settings, session)
        picture = view.get("picture", "")
        if picture and picture not in self.pictures:
            self.pictures[picture] = identity.fetch_picture(picture)
        GLib.idle_add(self.show_profile, view, epoch)

    def show_profile(self, view, epoch):
        if epoch == self.epoch and not self.signing_in:      # not if the person signed out or began signing in meanwhile
            self.render(view)
        return False

    def render(self, view):
        if self.signing_in:                  # while a sign-in waits for approval nobody is signed in, whatever was shown before
            view = {"state": "out", "name": "", "email": "", "initials": "", "provider": view.get("provider", "")}
        state = view["state"]
        self.name.set_label(view["name"] if state == "in" else "")
        self.name.set_visible(state == "in")
        self.email.set_label({"in": view["email"], "out": view.get("reason") or _("Sign in to link this computer to your account."),
                              "unset": _("No account provider is set up on this computer."),
                              "off": _("Account sign-in is turned off on this computer.")}[state])
        self.avatar.set_text(view["initials"] or "")
        self.avatar.set_show_initials(state == "in")
        texture = None
        data = self.pictures.get(view.get("picture", "")) if state == "in" else None
        if data:
            try:
                texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(data))
            except GLib.Error:
                texture = None
        self.avatar.set_custom_image(texture)
        if state != "in" and not self.signing_in:
            self.avatar.set_icon_name("avatar-default-symbolic")
        self.win.set_account(view, texture)
        self.code_group.set_visible(self.signing_in)
        self.sign_in_button.set_visible(state == "out" and not self.signing_in)
        self.open_button.set_visible(self.signing_in)
        self.cancel_button.set_visible(self.signing_in)
        self.sign_out_button.set_visible(state == "in")

    # -- signing in ----------------------------------------------------------------------------

    def sign_in(self):
        self.epoch += 1
        self.cancelled, self.signing_in = False, True
        self.code.set_label(_("\u2026"))
        self.render({"state": "out", "name": "", "email": "", "initials": "", "provider": model.identity_view(self.settings, None)["provider"]})
        threading.Thread(target=self.run_sign_in, args=(dict(self.settings),), daemon=True).start()

    def run_sign_in(self, settings):
        try:
            started = identity.start_login(settings)
            GLib.idle_add(self.show_code, started)

            def sleep(seconds):
                for _step in range(int(seconds * 4)):
                    if self.cancelled:
                        raise identity.IdentityError("cancelled")
                    time.sleep(0.25)
            session = identity.finish_login(settings, started, sleep=sleep)
            identity.save_session(session)
            GLib.idle_add(self.sign_in_done, None)
        except identity.IdentityError as error:
            GLib.idle_add(self.sign_in_done, None if self.cancelled else str(error))

    def show_code(self, started):
        self.code.set_label(started["user_code"])
        self.verification = started.get("verification_uri_complete") or started["verification_uri"]
        self.open_button.set_label(_("Open the Sign-in Page"))
        return False

    def open_page(self):
        if self.verification:
            Gtk.UriLauncher.new(self.verification).launch(self.win, None, lambda *_a: None)

    def cancel(self):
        self.cancelled = True

    def sign_in_done(self, error):
        self.signing_in = False
        if error:
            self.error.set_title(error)
            self.error.set_revealed(True)
        self.reload()
        return False

    def sign_out(self):
        def done(result):
            self.epoch += 1
            self.render({"state": "out", "name": "", "email": "", "initials": "", "provider": model.identity_view(self.settings, None)["provider"]})
            self.win.toast(result.capitalize() + ".")
            self.reload()
        self.win.confirm(_("Sign out of Ersa ID?"), _("This computer forgets your account. Your files and settings stay."), _("Sign Out"),
                         lambda: done(identity.logout(self.settings)))


# -- Pages provided by other packages --------------------------------------------------------------

class ProviderPage(Page):
    """One page a package provides over the session bus (providers.py). Its service draws nothing and Deck decides nothing."""

    def __init__(self, win, manifest):
        super().__init__(win)
        self.manifest, self.bus, self.drawn, self.drawing = manifest, None, [], False
        self.bars = {}                                  # id -> (bar, label), moved in place while something runs
        self.build_header(manifest["title"], manifest.get("description", ""))
        self.message = Adw.Banner(title="", revealed=False)
        self.add(self.message)

    def call(self, method, parameters, reply_type, done=None):
        def finished(bus, result):
            try:
                reply = bus.call_finish(result)
            except GLib.Error as error:
                Gio.DBusError.strip_remote_error(error)
                self.error.set_title(error.message)
                self.error.set_revealed(True)
                if method != "Describe":
                    self.load()                     # back to what is really set
                return
            if done:
                done(reply.unpack())
        if self.bus is None:
            try:
                self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
            except GLib.Error as error:
                self.error.set_title(error.message)
                self.error.set_revealed(True)
                return
            self.bus.signal_subscribe(self.manifest["bus_name"], providers.INTERFACE, "Changed", self.manifest["object_path"],
                                      None, Gio.DBusSignalFlags.NONE, lambda *_: self.load())
            self.bus.signal_subscribe(self.manifest["bus_name"], providers.INTERFACE, "Progress", self.manifest["object_path"],
                                      None, Gio.DBusSignalFlags.NONE, lambda *args: self.moved(*args[5].unpack()))
        self.bus.call(self.manifest["bus_name"], self.manifest["object_path"], providers.INTERFACE, method, parameters,
                      GLib.VariantType(reply_type) if reply_type else None, Gio.DBusCallFlags.NONE, 30_000, None, finished)

    def load(self):
        self.call("Describe", None, "(s)", lambda reply: self.draw(providers.parse(reply[0])))

    def draw(self, page):
        self.drawing = True
        self.message.set_title(page["message"])
        self.message.set_revealed(bool(page["message"]))
        if page["description"]:
            self.blurb.set_label(page["description"])
        for group in self.drawn:
            self.column.remove(group)
        self.drawn, self.bars = [], {}
        for spec in page["groups"]:
            group = self.group(spec["title"] or None)
            self.drawn.append(group)
            for row in spec["rows"]:
                group.add(self.row(row))
        self.drawing = False

    def moved(self, key, value, text):
        if key in self.bars:
            bar, label = self.bars[key]
            self.fill(bar, value)
            label.set_label(text)

    @staticmethod
    def fill(bar, value):
        if value < 0:
            bar.pulse()
        else:
            bar.set_fraction(value)

    def progress_row(self, key, title, text, value):
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=12, margin_bottom=12, margin_start=12,
                       margin_end=12)
        bar, label = Gtk.ProgressBar(), Gtk.Label(label=text, xalign=0, css_classes=["dim-label", "caption"])
        self.fill(bar, value)
        for widget in (Gtk.Label(label=title, xalign=0), bar, label):
            body.append(widget)
        self.bars[key] = (bar, label)
        return Adw.PreferencesRow(child=body, activatable=False)

    def put(self, key, variant):
        if not self.drawing:
            self.error.set_revealed(False)
            self.call("Set", GLib.Variant("(sv)", (key, variant)), None)

    def act(self, key):
        self.error.set_revealed(False)
        self.call("Run", GLib.Variant("(s)", (key,)), None)

    def row(self, spec):
        key, kind, value = spec["id"], spec["kind"], spec.get("value")
        title, subtitle = str(spec.get("title") or ""), str(spec.get("subtitle") or "")
        if kind == "progress":
            return self.progress_row(key, title, subtitle, value if isinstance(value, (int, float)) else -1)
        if kind == "switch":
            row = Adw.SwitchRow(use_markup=False, title=title, subtitle=subtitle)
            row.set_active(bool(value))
            row.connect("notify::active", lambda r, _p: self.put(key, GLib.Variant.new_boolean(r.get_active())))
        elif kind == "choice":
            choices = [(str(i), str(label)) for i, label in spec.get("choices") or []]
            row = Adw.ComboRow(use_markup=False, title=title, subtitle=subtitle,
                               model=Gtk.StringList.new([label for _i, label in choices]))
            row.set_selected(next((n for n, (i, _l) in enumerate(choices) if i == value), 0))
            row.connect("notify::selected", lambda r, _p: self.put(key, GLib.Variant.new_string(choices[r.get_selected()][0])))
        elif kind == "entry":
            row = Adw.EntryRow(use_markup=False, title=title, text=str(value or ""))
            row.set_show_apply_button(True)
            row.connect("apply", lambda r: self.put(key, GLib.Variant.new_string(r.get_text())))
        else:
            row = Adw.ActionRow(use_markup=False, title=title, subtitle=subtitle)
            label = str(spec.get("label") or "")
            css = ["destructive-action"] if spec.get("destructive") else []
            if kind == "file":
                handler = lambda: self.choose(key, spec.get("patterns") or [])
            elif spec.get("confirm"):
                handler = lambda: self.win.confirm(title, str(spec["confirm"]), label, lambda: self.act(key))
            else:
                handler = lambda: self.act(key)
            row.add_suffix(text_button(label, handler, *css))
        row.set_sensitive(spec.get("sensitive", True) is not False)
        return row

    def choose(self, key, patterns):
        chosen = Gtk.FileFilter()
        for pattern in patterns:
            chosen.add_pattern(str(pattern))

        def done(dialog, result):
            try:
                path = dialog.open_finish(result).get_path()
            except GLib.Error:
                return                              # dismissed
            if path:
                self.put(key, GLib.Variant.new_string(path))
        Gtk.FileDialog(default_filter=chosen).open(self.win, None, done)


PAGE_CLASSES = {"ersaid": ErsaId, "overview": Overview, "updates": Updates, "bundles": Bundles, "repositories": Repositories,
                "slots": Slots, "encryption": Encryption, "advanced": Advanced, "activity": Activity, "developer": Developer}


for _name, _class in PAGE_CLASSES.items():
    _class.PAGE = _name
