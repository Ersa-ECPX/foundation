"""Deck's text and decisions (no display needed)."""

import os

# Existing UI assertions use English text, regardless of the developer session locale.
os.environ["LANGUAGE"] = "C"
import time
import unittest

import support  # noqa: F401
from test_foundationd_boot import BootDaemon
from test_foundationd_bus import CONFIG

from foundation_deck import model

# The window test opens a real window, so it runs only on request, on a virtual display:
#   env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GSK_RENDERER=cairo ERSA_GUI_TESTS=1 xvfb-run -a \
#       python3 -m unittest discover -s tests -p test_deck.py
try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, GLib, Gtk
    DISPLAY = bool(os.environ.get("ERSA_GUI_TESTS")) and Gtk.init_check()
except (ImportError, ValueError):
    DISPLAY = False

APP = None


class Text(unittest.TestCase):
    def test_identity_view_states_and_initials(self):
        from foundation import identity
        view = model.identity_view
        base = {"identity.issuer": "https://id.example/", "identity.client_id": "c"}
        self.assertEqual(view(identity.settings_from({**base, "identity.enabled": False}), None)["state"], "off")
        self.assertEqual(view(identity.settings_from({}), None)["state"], "unset")
        self.assertEqual(view(identity.settings_from(base), None)["state"], "out")
        signed = lambda **claims: view(identity.settings_from(base), {"claims": claims})
        self.assertEqual((signed(name="Ada Lovelace", email="a@x.org")["initials"], signed(name="Ada Lovelace")["state"]), ("AL", "in"))
        self.assertEqual((signed(email="grace.hopper@x.org")["name"], signed(email="grace.hopper@x.org")["initials"]), ("grace.hopper", "GH"))
        self.assertEqual((signed()["name"], signed()["initials"]), ("Signed in", ""))
        self.assertEqual(signed(name="Ada", email="a@x.org")["provider"], "id.example")


    def test_the_install_progress_texts(self):
        self.assertEqual((model.percent_text(0.426), model.percent_text(1.0), model.percent_text(-1), model.percent_text(None)), ("42%", "100%", "", ""))
        self.assertEqual(model.percent_text(1.7), "100%")
        self.assertEqual(model.installing_title("1.0.3"), "Installing version 1.0.3")
        self.assertEqual(model.installing_title(), "Installing the update")

    def test_the_device_list_puts_this_computer_first_then_the_most_recent(self):
        now = 1_000_000
        rows = model.device_rows([
            {"id": "old", "name": "Old box", "last_seen_at": now - 5 * 86400, "report": {"version": "1.0.0", "boot_ok": False}},
            {"id": "me", "name": "Laptop", "last_seen_at": now - 120, "report": {"version": "1.0.2"}},
            {"id": "new", "name": "Workshop PC", "last_seen_at": now - 7200, "report": {"update_state": "failed"}},
            {"id": "never", "name": "New VM", "last_seen_at": None, "report": None}], "me", now)
        self.assertEqual([r["id"] for r in rows], ["me", "new", "old", "never"])
        by = {r["id"]: r for r in rows}
        self.assertEqual((by["me"]["this"], by["new"]["this"]), (True, False))
        self.assertEqual(by["me"]["subtitle"], "Version 1.0.2 \u00b7 2 min ago")
        self.assertEqual(by["new"]["subtitle"], "Update failed \u00b7 2 h ago")
        self.assertIn("Needed a fallback", by["old"]["subtitle"])
        self.assertEqual(by["never"]["subtitle"], "never reported")
        self.assertEqual((model.seen_text(now - 30, now), model.seen_text(now - 3 * 3600, now)), ("just now", "3 h ago"))

    def test_the_this_computer_rows(self):
        linked = model.device_view({"linked": True, "enabled": True, "key_protection": "tpm", "last_attempt": 5, "last_error": ""}, True)
        self.assertEqual((linked["state"], linked["action"]), ("linked", "unlink"))
        self.assertIn("security chip", linked["subtitle"])
        off = model.device_view({"linked": True, "enabled": False, "key_protection": "file"}, True)
        self.assertIn("turned off", off["subtitle"])
        self.assertEqual(model.device_view({"linked": False}, True)["action"], "link")
        out = model.device_view({"linked": False}, False)
        self.assertEqual((out["action"], out["state"]), (None, "signedout"))
        self.assertEqual(model.device_view({"linked": True, "last_error": "clock"}, True)["problem"], "clock")

    def test_the_encryption_page_says_what_protects_the_files(self):
        view = model.encryption_view
        off = view({"encrypted": False, "tpm_present": True})
        self.assertEqual((off["good"], off["rows"], off["headline"]), (False, [], "Your files are not encrypted"))
        auto = view({"encrypted": True, "tpm_present": True, "tpm_slots": 1, "password_slots": 1, "cipher": "aes-xts-plain64"})
        rows = dict(auto["rows"])
        self.assertTrue(auto["good"])
        self.assertIn("by itself", auto["detail"])
        self.assertTrue(rows["Unlock with this computer"].startswith("On."))
        self.assertTrue(rows["Recovery key"].startswith("Set."))
        self.assertEqual(rows["Passphrase"], "None.")                          # the one password slot is the recovery key
        self.assertEqual(rows["Encryption"], "LUKS2, aes-xts-plain64")
        phrase = view({"encrypted": True, "tpm_present": False, "tpm_slots": 0, "password_slots": 2})
        self.assertEqual(dict(phrase["rows"])["Passphrase"], "Set.")
        self.assertIn("no usable security chip", dict(phrase["rows"])["Unlock with this computer"])
        self.assertIn("passphrase", phrase["detail"])
        lost = view({"encrypted": True, "tpm_present": True, "tpm_slots": 0, "password_slots": 0})
        self.assertFalse(lost["good"])
        self.assertTrue(dict(lost["rows"])["Recovery key"].startswith("None."))
        self.assertIn("security chip is not used", dict(lost["rows"])["Unlock with this computer"])

    def test_slot_actions(self):
        base = {"name": "b", "bootable": True, "running": False, "default": False}
        self.assertEqual(model.slot_actions(base), ["once", "default"])
        self.assertEqual(model.slot_actions({**base, "default": True}), ["once"])
        self.assertEqual(model.slot_actions({**base, "running": True}), [])
        self.assertEqual(model.slot_actions({**base, "bootable": False}), [])
        self.assertEqual(model.slot_actions({**base, "live": True}), [])

    def test_confirmations_say_what_happens(self):
        heading, body = model.slot_confirm({"name": "b"}, "default")
        self.assertEqual(heading, "Always start Slot B?")
        self.assertIn("not rolled back", body)
        self.assertIn("once", model.slot_confirm({"name": "b"}, "once")[0])

    def test_bundles(self):
        self.assertEqual(model.bundle_subtitle({"name": "dev", "packages": ["a", "b"], "enabled": True, "state": "ready"}), "2 packages")
        self.assertEqual(model.bundle_subtitle({"packages": ["a"], "enabled": False}), "1 package · turned off")
        self.assertIn("needs rebuild", model.bundle_subtitle({"packages": [], "state": "needs_rebuild"}))
        self.assertIn("turned off: broke", model.extension_subtitle({"version": "1", "enabled": False, "problems": ["broke"]}))

    def test_catalog_notice(self):
        self.assertEqual(model.catalog_notice({}), "")
        text = model.catalog_notice({"notice": "Not free software.", "needs_enabling": ["packman"]})
        self.assertIn("Not free software.", text)
        self.assertIn("packman", text)

    def test_update_status(self):
        self.assertEqual(model.update_status({}, {})[0], "")
        self.assertIn("1.2.0", model.update_status({"available": True, "version": "1.2.0", "size": 2 * 1024 ** 3}, {})[1])
        self.assertIn("Restart", model.update_status({}, {"version": "1.2.0"})[1])

    def test_package_lists(self):
        self.assertEqual(model.package_names(["b-1.0", "a-2"]), ["a-2", "b-1.0"])
        self.assertEqual(model.package_names([{"name": "z"}, {"name": "y"}]), ["y", "z"])
        self.assertEqual(model.package_names(None), [])
        self.assertEqual(model.shorten("Full FFmpeg libraries. More text here."), "Full FFmpeg libraries")
        self.assertTrue(model.shorten("x" * 200).endswith("\u2026"))

    def test_about_rows_skip_what_is_unknown(self):
        rows = model.about_rows({"os": {"name": "Ersa", "image_version": "1.0.0", "base": "openSUSE Tumbleweed"},
                                 "architecture": "x86_64"}, {"developer": False})
        self.assertEqual(rows, [("Name", "Ersa"), ("Version", "1.0.0"), ("Architecture", "x86_64")])   # no base, no developer mode
        self.assertEqual(model.about_rows({}, {}), [])

    def test_repositories(self):
        repo = {"alias": "p", "name": "Packman", "url": "https://x", "signed": True, "shipped": False, "refreshed_seconds_ago": 7200}
        self.assertEqual(model.repo_title(repo), "Packman")
        self.assertIn("added by you", model.repo_subtitle(repo))
        self.assertIn("2 hours ago", model.repo_subtitle(repo))
        self.assertIn("never refreshed", model.repo_subtitle({**repo, "refreshed_seconds_ago": -1}))
        self.assertIn("not signed", model.repo_subtitle({**repo, "signed": False}))
        key = "-----BEGIN PGP PUBLIC KEY BLOCK-----"
        self.assertEqual(model.repo_form_problem("a", "https://x", key), "")
        self.assertIn("https", model.repo_form_problem("a", "http://x", key))
        self.assertIn("name", model.repo_form_problem("", "https://x", key))
        self.assertIn("key", model.repo_form_problem("a", "https://x", ""))
        self.assertEqual(model.alias_from("My Repo (x)"), "my-repo-x")

    def test_remote(self):
        self.assertEqual(model.remote_summary({"installed": False})[0], "Not available")
        self.assertEqual(model.remote_summary({"installed": True, "active": True, "firewall": "open"}), ("On", "the firewall allows it"))
        self.assertEqual(model.remote_summary({"installed": True, "enabled": True})[0], "On at the next start")
        self.assertEqual(model.remote_summary({"installed": True})[0], "Off")
        self.assertEqual(model.key_form_problem("me", "ssh-ed25519 AAAA me@host"), "")
        self.assertTrue(model.key_form_problem("me", "garbage"))
        self.assertTrue(model.key_form_problem("", "ssh-ed25519 AAAA"))

    def test_advanced_and_activity(self):
        self.assertEqual((model.config_group("ota.url"), model.config_title("auto_update")), ("Updates", "Auto update"))
        self.assertEqual(model.config_group("system.developer_mode"), "System")
        self.assertEqual(model.job_title("updates.install"), "Installed a system update")
        self.assertEqual(model.job_title("odd.thing_here"), "Odd thing here")
        self.assertEqual(model.job_subtitle({"State": "failed", "ErrorMessage": "no space"}), "Failed: no space")
        self.assertEqual(model.job_subtitle({"State": "done"}), "Done")

    def test_extensions_and_slots(self):
        ok, text = model.inspect_summary({"name": "htop", "version": "3", "compatible": True, "notes": ["note"], "scriptlets": True})
        self.assertTrue(ok)
        self.assertIn("note", text)
        self.assertIn("not run", text)
        ok, text = model.inspect_summary({"name": "x", "compatible": False, "missing_requires": ["libfoo"]})
        self.assertFalse(ok)
        self.assertIn("Missing: libfoo", text)
        self.assertTrue(model.classify_rpm("a.txt"))
        self.assertEqual(model.classify_rpm("a.rpm"), "")
        self.assertTrue(model.slot_can_release({"name": "b", "version": "1"}))
        self.assertFalse(model.slot_can_release({"name": "a", "version": "1", "running": True}))
        self.assertFalse(model.slot_can_release({"name": "b", "version": ""}))

    def test_sections_are_grouped_like_a_settings_app(self):
        self.assertEqual([h for h, _p in model.SECTIONS], [None, "Software", "System", "History", "Developer"])
        self.assertEqual([p[0] for p in model.SECTIONS[0][1]], ["ersaid", "overview"])           # the account card, then the overview
        self.assertEqual([p[0] for p in dict(model.SECTIONS)["Software"]], ["updates", "bundles", "repositories"])
        # Pages that packages installed on this machine provide are not Deck's own.
        self.assertEqual([p[0] for p in dict(model.SECTIONS)["System"] if p[0] not in model.PROVIDERS],
                         ["slots", "encryption", "advanced"])
        self.assertEqual(model.DEVELOPER_PAGES, {"developer"})

    def test_failed_update_and_search(self):
        slots = [{"name": "a", "running": True, "version": "1.0.0", "entry": "e", "tries_left": -1},
                 {"name": "b", "running": False, "version": "1.1.0", "entry": "e", "tries_left": 0}]
        self.assertEqual(model.failed_update(slots), "1.1.0")
        slots[1]["tries_left"] = 2
        self.assertEqual(model.failed_update(slots), "")
        self.assertIn("1.1.0", model.rollback_text("1.1.0"))
        self.assertTrue(model.page_matches("advanced", "Advanced", "ssh"))
        self.assertTrue(model.page_matches("advanced", "Advanced", "ssh keys"))
        self.assertTrue(model.page_matches("repositories", "Repos", "base packages"))
        self.assertTrue(model.page_matches("repositories", "Repos", "flathub"))
        self.assertFalse(model.page_matches("slots", "Boot Slots", "ssh"))
        self.assertTrue(model.page_matches("slots", "Boot Slots", ""))
        self.assertIn("UEFI", model.splash_text({"uefi": False}))
        self.assertEqual(model.splash_text({"uefi": True}), "")
        self.assertIn("not available", model.error_text("Failed", "internal error: FileNotFoundError"))

    def test_a_window_never_shows_a_web_address(self):
        url = "https://updates.ersa.dev/api/ota/stable/latest/x86_64"
        self.assertEqual(model.error_text("Unavailable", f"cannot reach the update source {url}: HTTP 404 Not Found"),
                         "cannot reach the update source: HTTP 404 Not Found")
        self.assertEqual(model.error_text("Unavailable", f"the update source has no release for this ring and architecture yet ({url})"),
                         "the update source has no release for this ring and architecture yet")
        self.assertEqual(model.error_text("Failed", f"first {url} and then http://127.0.0.1:8000/a.tar.zst."), "first and then.")
        self.assertEqual(model.error_text("Failed", ""), "That did not work.")
        self.assertEqual(model.error_text("Failed", url), "That did not work.")
        self.assertEqual(model.error_text("Failed", "no address here"), "no address here")

    def test_the_bar_eases_longer_for_a_bigger_step(self):
        small, large = model.ease_milliseconds(0.01), model.ease_milliseconds(0.5)
        self.assertTrue(180 <= small < large <= 1000)
        self.assertEqual(model.ease_milliseconds(0), 180)
        self.assertEqual(model.ease_milliseconds(5), 1000)
        self.assertEqual(model.ease_milliseconds(-1), 180)

    def test_ssh_needs_a_way_in(self):
        self.assertTrue(model.ssh_needs_a_way_in(False, False))
        self.assertFalse(model.ssh_needs_a_way_in(True, False))
        self.assertFalse(model.ssh_needs_a_way_in(False, True))

    def test_application_sources_text_and_form(self):
        remote = {"name": "acme", "title": "Acme", "url": "https://a/repo", "signed": True, "apps": 2, "default": False}
        self.assertEqual(model.remote_subtitle(remote), "https://a/repo \u00b7 signed \u00b7 2 apps installed")
        self.assertIn("comes with the system", model.remote_subtitle({**remote, "default": True, "apps": 1}))
        self.assertIn("no apps installed", model.remote_subtitle({**remote, "apps": 0}))
        key = "-----BEGIN PGP PUBLIC KEY BLOCK-----"
        self.assertEqual(model.remote_form_problem("acme", "https://a/acme.flatpakrepo", ""), "")
        self.assertEqual(model.remote_form_problem("acme", "https://a/repo", key), "")
        self.assertIn("signing key", model.remote_form_problem("acme", "https://a/repo", ""))
        self.assertIn("https", model.remote_form_problem("acme", "http://a/x.flatpakrepo", ""))
        self.assertIn("short name", model.remote_form_problem("", "https://a/x.flatpakrepo", ""))
        self.assertIn("short name", model.remote_form_problem("a b", "https://a/x.flatpakrepo", ""))
        self.assertEqual(model.suggest_remote_name("https://dl.acme.example/acme.flatpakrepo"), "acme")
        text = model.remote_trust_text({"title": "Acme", "url": "https://a/repo", "fingerprints": ["AB12"], "owners": ["Acme <a@b>"]})
        for word in ("Acme", "https://a/repo", "AB12", "Acme <a@b>", "Check the fingerprint"):
            self.assertIn(word, text)

    def test_pages(self):
        self.assertEqual(len(model.PAGES), len({p[0] for p in model.PAGES}))
        self.assertEqual(model.PAGES[1][0], "overview")
        self.assertNotIn("ECP", model.PRODUCT)


@unittest.skipUnless(DISPLAY, "set ERSA_GUI_TESTS=1 and run on a virtual display (see the top of this file)")
class Window(BootDaemon):
    def setUp(self):
        super().setUp()
        from foundation.gbackend import Backend
        from foundation_deck.app import DeckWindow
        with open(self.system.paths["os_release"], "w") as handle:
            handle.write("ID=opensuse-tumbleweed\nIMAGE_ID=ecp\nIMAGE_VERSION=0.2.0\n")
        global APP
        if APP is None:
            APP = Adw.Application(application_id="org.ersa.DeckTest")
            APP.register(None)
        self.window = DeckWindow(APP, Backend(connection=self.conn))
        self.addCleanup(self.window.destroy)

    def pump(self, condition, timeout=30):
        context = GLib.MainContext.default()
        end = time.monotonic() + timeout
        while not condition():
            if time.monotonic() > end:
                self.fail("timed out waiting for the window")
            if not context.iteration(False):
                time.sleep(0.01)

    @staticmethod
    def rows(group):
        return getattr(group, "_rows", [])

    def show(self, name):
        self.window.select(name)
        return self.window.pages[name]

    def test_the_ersa_id_page_shows_the_signed_in_person_and_no_devices(self):
        import tempfile
        from foundation import identity
        home = tempfile.mkdtemp()
        os.environ["XDG_STATE_HOME"] = home
        self.addCleanup(os.environ.pop, "XDG_STATE_HOME", None)
        page = self.show("ersaid")
        values = {"identity.enabled": True, "identity.issuer": "https://id.example", "identity.client_id": "c"}
        page.got_settings(values)
        self.assertEqual((page.name.get_label(), page.sign_in_button.get_visible(), page.sign_out_button.get_visible()),
                         ("", True, False))      # no name while signed out
        identity.save_session({"issuer": "https://id.example", "client_id": "c", "token_endpoint": "https://id.example/t",
                               "access_token": "a", "refresh_token": None, "expires_at": 9e9,
                               "claims": {"sub": "u", "name": "Ada Lovelace", "email": "ada@example.org"}})
        page.got_settings(values)
        self.assertEqual((page.name.get_label(), page.email.get_label(), page.avatar.get_text()), ("Ada Lovelace", "ada@example.org", "AL"))
        self.assertEqual((page.sign_in_button.get_visible(), page.sign_out_button.get_visible()), (False, True))
        page.got_settings({**values, "identity.enabled": False})
        self.assertFalse(page.sign_out_button.get_visible())
        self.assertIn("turned off", page.email.get_label())

    def test_the_one_time_offer_window_has_sign_in_and_not_now(self):
        from foundation_deck.app import OfferWindow
        calls = []

        class FakeApp:
            def accept_offer(self):
                calls.append("accept")

            def decline_offer(self):
                calls.append("decline")
        app = self.window.get_application()
        app.accept_offer, app.decline_offer = lambda: calls.append("accept"), lambda: calls.append("decline")
        offer = OfferWindow(app)
        labels = []

        def walk(widget):
            if isinstance(widget, Gtk.Button):
                labels.append(widget)
            child = widget.get_first_child()
            while child:
                walk(child)
                child = child.get_next_sibling()
        walk(offer)
        by_label = {b.get_label(): b for b in labels if b.get_label()}
        self.assertEqual(sorted(by_label), ["Not Now", "Sign In"])
        by_label["Not Now"].emit("clicked")
        by_label["Sign In"].emit("clicked")
        self.assertEqual(calls, ["decline", "accept"])

    def test_each_setting_has_one_place(self):
        for key in ("identity.issuer", "identity.client_id", "devices.url", "devices.enabled", "apps.default_apps", "ota.ring"):
            self.assertEqual(model.setting_area(key), "developer", key)
        for key in ("ota.url", "ota.auto_check", "ota.auto_update", "system.developer_mode"):
            self.assertEqual(model.setting_area(key), "", key)          # the address is set on the command line only; the rest have their own switch
        self.assertEqual(model.setting_area("something.new"), "advanced")
        self.assertTrue(model.setting_hidden("identity.issuer") and not model.setting_hidden("something.new"))

    def test_every_page_but_the_overview_opens_with_the_same_header(self):
        for name, title, _icon in model.PAGES:
            page = self.window.pages[name]
            if name == "overview":
                self.assertIsNone(page.heading)               # the overview has its own hero (logo, version)
                continue
            self.assertEqual(page.heading.get_label(), title)
            self.assertTrue(page.blurb.get_label(), name)
        self.assertFalse(self.window.pages["advanced"].actions.get_visible())      # no main action: no empty row
        self.assertTrue(self.window.pages["updates"].actions.get_visible())

    def test_the_overview_shows_neither_software_nor_project_nor_built_from(self):
        page = self.show("overview")
        self.pump(lambda: len(getattr(page.system, "_rows", [])) >= 2)
        text = " ".join(row.get_title() for row in page.system._rows)
        self.assertNotIn("Built from", text)
        self.assertNotIn("Developer mode", text)
        self.assertFalse(hasattr(page, "software"))

    def test_every_page_in_the_sidebar_exists_and_the_sidebar_is_grouped(self):
        for name, _title, _icon in model.PAGES:
            self.assertIn(name, self.window.pages)
            self.assertIn(name, self.window.rows)
        self.assertEqual([h for h, _p in model.SECTIONS], [None, "Software", "System", "History", "Developer"])

    def test_the_developer_page_is_in_the_sidebar_only_while_developer_mode_is_on(self):
        row = self.window.rows["developer"]
        self.window.set_developer(False)
        self.assertFalse(self.window._filter(row))
        self.assertFalse(self.window._filter(self.window.rows["slots"]) is False)           # the other pages are not affected
        self.window.set_developer(True)
        self.assertTrue(self.window._filter(row))
        self.window.select("developer")
        self.window.set_developer(False)                                                    # turned off while it is open: back to the overview
        self.assertEqual(self.window.current, "overview")

    def test_the_window_learns_about_developer_mode_from_the_daemon(self):
        self.call(CONFIG, "Set", "(sv)", "system.developer_mode", GLib.Variant("b", True))
        self.window.update_developer()
        self.pump(lambda: self.window.developer)
        self.call(CONFIG, "Set", "(sv)", "system.developer_mode", GLib.Variant("b", False))
        self.window.update_developer()
        self.pump(lambda: not self.window.developer)

    def test_seven_taps_on_the_version_turn_developer_options_on(self):
        page = self.window.pages["overview"]
        for _ in range(7):
            page.version_tapped()
        self.pump(lambda: self.window.developer)
        self.assertEqual(self.call(CONFIG, "Get", "(s)", "system.developer_mode")[0], True)

    def test_the_developer_page_holds_the_account_address_devices_default_apps_and_ring(self):
        self.call(CONFIG, "Set", "(sv)", "system.developer_mode", GLib.Variant("b", True))
        page = self.show("developer")
        self.pump(lambda: len(page.settings._rows) >= 9)
        self.assertEqual(sorted(page.settings.groups), ["Default applications", "Devices", "Ersa ID", "Updates"])
        self.assertEqual(sorted(page.settings._rows), ["apps.default_apps", "devices.enabled", "devices.sync_hostname", "devices.url",
                                                       "identity.client_id", "identity.enabled", "identity.issuer", "identity.scopes", "ota.ring"])

    def test_the_account_card_shows_the_name_and_the_signed_out_prompt(self):
        window = self.window
        window.set_account({"state": "out", "name": "", "email": "", "initials": ""}, None)
        self.assertEqual((window.account_name.get_label(), window.account_detail.get_label()), ("Sign in", "Ersa ID"))
        window.set_account({"state": "in", "name": "Gagan M.", "email": "g@example.org", "initials": "GM"}, None)
        self.assertEqual((window.account_name.get_label(), window.account_detail.get_label(), window.account_avatar.get_text()),
                         ("Gagan M.", "g@example.org", "GM"))

    def test_the_updates_page_keeps_file_installs_behind_advanced(self):
        page = self.show("updates")
        self.assertEqual(page.advanced_button.get_label(), "Advanced")
        self.assertFalse(hasattr(page, "local_group") or hasattr(page, "unsigned_row") or hasattr(page, "developer_group"))

    def test_overview_shows_the_running_version(self):
        page = self.window.pages["overview"]
        self.pump(lambda: page.version_label.get_label() == "0.2.0")
        self.assertIn("slot A", page.slot_label.get_label())

    def test_slots_page_lists_both_slots(self):
        page = self.show("slots")
        self.pump(lambda: self.rows(page.slots_group))
        self.assertEqual([r.get_title() for r in self.rows(page.slots_group)], ["Slot A", "Slot B"])

    def test_the_encryption_page_shows_the_state_of_the_volume(self):
        page = self.show("encryption")
        page.show({"encrypted": True, "tpm_present": True, "tpm_slots": 1, "password_slots": 1, "cipher": "aes-xts-plain64"})
        self.assertEqual(self.rows(page.summary)[0].get_title(), "Your files are encrypted")
        self.assertIn("Recovery key", [r.get_title() for r in self.rows(page.keys)])
        page.show({"encrypted": False})
        self.assertEqual(self.rows(page.summary)[0].get_title(), "Your files are not encrypted")
        self.assertFalse(page.keys.get_visible())

    def test_updates_page_says_to_check(self):
        page = self.show("updates")
        self.pump(lambda: page.status.get_label())
        self.assertEqual(page.status.get_label(), "Check to see whether an update is available.")

    def test_while_an_update_installs_the_page_shows_only_the_progress(self):
        page = self.show("updates")
        self.pump(lambda: page.status.get_label())
        page.available = {"available": True, "version": "1.0.3", "size": 1}
        page.begin_install()
        self.assertEqual(page.status.get_label(), "Installing version 1.0.3")
        self.assertTrue(page.progress.get_visible())
        self.assertFalse(page.actions.get_visible())
        self.assertFalse(any(g.get_visible() for g in (page.auto_group, page.advanced_button)))
        page.job_event("step", "write", "Writing the system image")
        page.job_event("progress", 0.42)
        self.assertEqual((page.progress_step.get_visible_child().get_label(), page.progress_percent.get_label()), ("Writing the system image", "42%"))
        self.assertAlmostEqual(page.progress_bar.get_fraction(), 0.42)
        page.show()                                                       # a reload in the middle must not bring the buttons back
        self.assertFalse(page.install_button.get_visible() or page.check_button.get_visible() and page.actions.get_visible())
        page.job_finished("")
        self.assertFalse(page.progress.get_visible())
        self.assertTrue(page.actions.get_visible() and page.auto_group.get_visible() and page.advanced_button.get_visible())
        self.assertFalse(page.error.get_revealed())

    def test_a_failed_install_says_why_and_brings_the_page_back(self):
        page = self.show("updates")
        page.begin_install()
        page.job_finished("The update could not be verified.")
        self.assertTrue(page.error.get_revealed())
        self.assertEqual(page.error.get_title(), "The update could not be verified.")
        self.assertTrue(page.actions.get_visible())

    def test_a_sign_in_never_shows_the_account_that_was_signed_out(self):
        page = self.show("ersaid")
        stale = {"state": "in", "name": "Gagan M.", "email": "g@example.org", "initials": "GM", "provider": "id.example"}
        page.sign_in = lambda: None                                       # no network: only what the page shows
        page.epoch += 1
        page.signing_in = True
        page.render(stale)
        self.assertFalse(page.name.get_visible())                         # the old name is not drawn over the new sign-in
        self.assertFalse(page.sign_out_button.get_visible())
        self.assertTrue(page.code_group.get_visible())
        page.show_profile(stale, page.epoch - 1)                          # an answer from before the sign-in began
        self.assertFalse(page.name.get_visible())
        page.signing_in = False
        old = page.epoch
        page.show_profile(stale, old - 1)                                 # and one from before a sign-out
        self.assertFalse(page.name.get_visible())
        page.show_profile(stale, old)
        self.assertTrue(page.name.get_visible())

    def test_the_ersa_id_page_shows_this_computer(self):
        page = self.show("ersaid")
        page.settings = {"configured": True, "enabled": True, "issuer": "https://id.example", "client_id": "c", "scopes": ""}
        page.show_device({"linked": False, "enabled": True, "key_protection": "tpm", "url": "https://id.example"}, True)
        self.assertTrue(page.device_group.get_visible())
        self.assertEqual((page.device_row.get_title(), page.device_button.get_label()), ("Not linked", "Link this computer"))
        page.show_device({"linked": True, "enabled": True, "key_protection": "tpm", "url": "u", "id": "d"}, True)
        self.assertEqual((page.device_row.get_title(), page.device_button.get_label()), ("Linked to your account", "Unlink"))
        page.show_device({"linked": False, "enabled": True, "key_protection": "", "url": "u"}, False)
        self.assertFalse(page.device_button.get_visible())               # signed out: nothing to press, and it says to sign in
        self.assertIn("Sign in", page.device_row.get_subtitle())

    def test_the_ersa_id_page_lists_the_accounts_devices(self):
        page = self.show("ersaid")
        page.show_devices([{"id": "me", "name": "Laptop", "last_seen_at": time.time() - 60, "report": {"version": "1.0.2"}},
                           {"id": "o", "name": "Workshop PC", "last_seen_at": None, "report": None}], "", "me", page.epoch)
        rows = self.rows(page.devices_group)
        self.assertEqual([r.get_title() for r in rows], ["Laptop", "Workshop PC"])
        self.assertTrue(page.devices_group.get_visible())
        page.show_devices(None, "Sign in again to see your computers.", "me", page.epoch)
        self.assertEqual(self.rows(page.devices_group)[0].get_title(), "Sign in again to see your computers.")
        page.show_devices([], "", "me", page.epoch)
        self.assertEqual(self.rows(page.devices_group)[0].get_title(), "No computers are linked yet.")
        page.signing_in = True
        page.show_devices([{"id": "x", "name": "Stale", "last_seen_at": 1, "report": None}], "", "me", page.epoch)     # not while signing in
        page.signing_in = False
        self.assertEqual(self.rows(page.devices_group)[0].get_title(), "No computers are linked yet.")

    def test_overview_shows_the_system(self):
        page = self.window.pages["overview"]
        self.pump(lambda: "Architecture" in [r.get_title() for r in self.rows(page.system)])
        self.assertIn("Architecture", [r.get_title() for r in self.rows(page.system)])
        self.assertNotIn("about", self.window.pages)

    def test_repos_page_holds_the_application_sources_and_the_base_packages(self):
        page = self.show("repositories")
        self.pump(lambda: page.error.get_revealed() or self.rows(page.apps.group_), 15)
        self.assertFalse("appsources" in self.window.pages or "packages" in self.window.pages)
        page.show_packages()
        self.assertIsNotNone(page.packages)

    def test_turning_ssh_on_without_a_key_asks_for_one_instead_of_failing(self):
        page = self.show("advanced")
        self.assertFalse(hasattr(page, "password_row"))              # sign-in is by key only in Deck
        page.status, page.keys = {"installed": True}, []
        asked, jobs = [], []
        page.win.confirm_choice = lambda heading, body, responses, action: asked.append([r[0] for r in responses])
        page.win.run_job = lambda call, on_ok=None, label="": jobs.append(label)
        page.request_ssh(True)
        self.assertEqual((jobs, asked), ([], [["key"]]))             # nothing was sent: it would have been refused
        self.assertFalse(page.ssh_row.get_active())                  # the switch went back
        page.keys = ["ssh-ed25519 AAAA key"]
        page.request_ssh(True)
        self.assertEqual(len(jobs), 1)

    def test_the_task_panel_follows_a_job_to_its_end(self):
        panel = self.window.tasks
        self.assertFalse(panel.get_visible())          # nothing is shown while there are no tasks
        self.assertEqual(panel.sub.get_label(), "Nothing running")
        task = panel.add("Installing the update")
        self.assertTrue(panel.get_visible())
        self.assertEqual(panel.title.get_label(), "Installing the update")
        self.assertFalse(panel.revealer.get_reveal_child())       # the list stays closed until it is opened (Ctrl+T)
        panel.toggle.set_active(True)
        self.assertTrue(panel.revealer.get_reveal_child())
        task.set_fraction(0.5)
        task.set_step("Writing the root image")
        self.assertEqual(panel.sub.get_label(), "Writing the root image")
        task.finish(True, "Done")
        self.assertEqual(panel.sub.get_label(), "Done: Installing the update")
        self.assertTrue(panel.clear.get_visible())
        panel.clear_finished()
        self.assertEqual(panel.sub.get_label(), "Nothing running")
        self.assertFalse(panel.get_visible())

    def test_a_very_long_error_does_not_stretch_the_sidebar(self):
        """A failed job's message went into a label that wrapped without limit: a long one (or one long word, a path or a URL)
        made the task panel, and with it the whole sidebar, as wide or as tall as the message. GTK is asked how wide and how
        tall the panel wants to be, so the test needs no mapped window."""
        panel = self.window.tasks
        horizontal, vertical = Gtk.Orientation.HORIZONTAL, Gtk.Orientation.VERTICAL
        panel.toggle.set_active(True)
        messages = ("cannot download https://download.opensuse.org/" + "x" * 3000,
                    " ".join(["the repository could not be refreshed"] * 200))
        for message in messages:
            panel.add("Refreshing repositories").finish(False, message)
        sidebar = self.window.split.get_sidebar()
        self.assertLessEqual(panel.measure(horizontal, -1)[0], 260)          # the least width the panel asks for
        self.assertLessEqual(panel.measure(horizontal, -1)[1], 400)          # the width it would like
        self.assertLessEqual(sidebar.measure(horizontal, -1)[0], 260)
        self.assertLessEqual(panel.measure(vertical, 260)[1], 400)           # and its height at the sidebar's width
        for task in panel.tasks:
            self.assertLessEqual(len(task.step.get_label()), 400)
        self.assertEqual({task.step.get_tooltip_text() for task in panel.tasks}, set(messages))        # the whole text is one hover away

    def test_a_real_job_shows_up_as_a_task(self):
        self.pump(lambda: self.window.pages["overview"].version_label.get_label() == "0.2.0")
        self.window.run_job(self.window.job_call("Boot", "SetSplash", "(s)", ("dark",), timeout=30_000), None, "Changing the boot splash")
        self.pump(lambda: not self.window.tasks.running() and self.window.tasks.tasks)
        self.assertIn("Changing the boot splash", self.window.tasks.tasks[0].title)

    def test_the_sidebar_search_hides_pages_and_headings(self):
        self.window.search.set_text("ssh")
        self.pump(lambda: not self.window.rows["slots"].get_child_visible() or True, 1)
        self.assertTrue(self.window._filter(self.window.rows["advanced"]))
        self.assertFalse(self.window._filter(self.window.rows["slots"]))
        self.window.search.set_text("")

    def test_bundles_page_builds(self):
        page = self.show("bundles")
        self.pump(lambda: self.rows(page.bundles_group) and self.rows(page.extensions_group))

    def test_advanced_has_remote_access_and_no_developer_settings(self):
        page = self.show("advanced")
        self.pump(lambda: page.ssh_row.get_subtitle() is not None, 10)
        self.assertEqual(page.settings.groups, {})              # nothing is left over: each setting has a better place

    def test_the_other_pages_build(self):
        for name in ("repositories", "activity", "advanced", "developer", "encryption"):
            self.show(name)
        self.pump(lambda: self.window.pages["advanced"].ssh_row.get_subtitle() is not None, 10)


if __name__ == "__main__":
    unittest.main()
