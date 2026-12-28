"""foundation-default-apps: the applications a computer starts with, offered once (the logic, with a fake foundationd)."""

import importlib.machinery
import importlib.util
import json
import os
import tempfile
import unittest

import support  # noqa: F401

HERE = os.path.dirname(__file__)
SCRIPT = os.path.join(HERE, "..", "data", "libexec", "foundation-default-apps")
BAZAAR = "io.github.kolunmi.Bazaar"
DIALER = "dev.ersa.Dialer"
KEY = "-----BEGIN PGP PUBLIC KEY BLOCK-----\nAAAA\n-----END PGP PUBLIC KEY BLOCK-----\n"


def load():
    loader = importlib.machinery.SourceFileLoader("default_apps", SCRIPT)
    spec = importlib.util.spec_from_loader("default_apps", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class Fake:
    """Stands in for foundationd: the setting, what is installed, and what a job ends with."""

    def __init__(self, setting=BAZAAR, installed=(), remote_ok=True, install_ok=True, remotes=(), add_ok=True, features=None):
        self.setting, self.installed, self.remote_ok, self.install_ok = setting, list(installed), remote_ok, install_ok
        self.add_ok = add_ok
        self.features = features or {}              # feature name -> state; a name that is not here is one foundation does not know
        self.remotes = list(remotes)
        self.calls, self.jobs = [], {}

    def call(self, interface, method, signature=None, args=()):
        self.calls.append((method, args))
        if interface.endswith(".Features"):
            return ({"name": args[0], "state": self.features[args[0]]},)      # KeyError: "no feature named ..."
        if method == "Get":
            return (self.setting,)
        if method == "ListInstalled":
            return ([{"id": i} for i in self.installed],)
        if method == "ListRemotes":
            return ([{"name": r} for r in self.remotes],)
        job = f"/job/{len(self.jobs)}"
        self.jobs[job] = {"SetupRemote": self.remote_ok, "AddRemote": self.add_ok}.get(method, self.install_ok)
        if method == "Install" and self.install_ok:
            self.installed.append(args[0])
        if method == "InstallFrom" and self.install_ok:
            self.installed.append(args[1])
        if method == "AddRemote" and self.add_ok:
            self.remotes.append(args[0])
        return (job,)

    def wait(self, job):
        ok = self.jobs[job]
        return ok, "" if ok else "network is unreachable"

    def methods(self):
        return [m for m, _a in self.calls]


class DefaultApps(unittest.TestCase):
    def setUp(self):
        self.module = load()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = os.path.join(self.tmp.name, "state", "default-apps.json")
        self.remotes_dir = os.path.join(self.tmp.name, "default-remotes.d")

    def run_it(self, fake, remotes_dir=None):
        return self.module.run(fake.call, fake.wait, self.state, lambda *_a: None, remotes_dir or self.remotes_dir)

    def define(self, name="ersa", url="https://example.test/repo/", key=KEY, directory=None):
        directory = directory or self.remotes_dir
        os.makedirs(directory, exist_ok=True)
        with open(os.path.join(directory, name + ".asc"), "w") as handle:
            handle.write(key)
        with open(os.path.join(directory, name + ".toml"), "w") as handle:
            handle.write(f'name = "{name}"\ntitle = "Ersa apps"\nurl = "{url}"\nkey = "{name}.asc"\n')

    def offered(self):
        return json.load(open(self.state))["offered"] if os.path.exists(self.state) else []

    def test_the_app_store_is_the_default_setting(self):
        with open(os.path.join(HERE, "..", "data", "config", "schema.d", "10-foundation.json")) as handle:
            self.assertEqual(json.load(handle)["apps.default_apps"]["default"], BAZAAR)

    def test_a_missing_default_app_gets_the_source_and_is_installed_and_recorded(self):
        fake = Fake()
        self.assertEqual(self.run_it(fake), 0)
        self.assertEqual(fake.methods(), ["ListRemotes", "Get", "ListInstalled", "SetupRemote", "Install"])
        self.assertEqual(fake.calls[-1], ("Install", (BAZAAR,)))
        self.assertEqual(self.offered(), [BAZAAR])

    def test_an_app_that_is_already_there_is_only_recorded(self):
        fake = Fake(installed=[BAZAAR])
        self.assertEqual(self.run_it(fake), 0)
        self.assertNotIn("Install", fake.methods())
        self.assertEqual(self.offered(), [BAZAAR])

    def test_an_app_the_person_removed_is_not_installed_again(self):
        self.run_it(Fake())
        fake = Fake()                                  # removed since: not installed, but already offered
        self.assertEqual(self.run_it(fake), 0)
        self.assertEqual(fake.methods(), ["ListRemotes", "Get"])

    def test_no_network_fails_so_that_the_service_tries_again_and_records_nothing(self):
        fake = Fake(remote_ok=False)
        self.assertEqual(self.run_it(fake), 1)
        self.assertNotIn("Install", fake.methods())
        self.assertEqual(self.offered(), [])

    def test_a_failed_install_is_not_recorded(self):
        fake = Fake(install_ok=False)
        self.assertEqual(self.run_it(fake), 1)
        self.assertEqual(self.offered(), [])

    def test_an_existing_flathub_source_is_repaired_once(self):
        fake = Fake(remotes=["flathub"], installed=[BAZAAR])
        self.assertEqual(self.run_it(fake), 0)
        self.assertEqual(fake.methods().count("SetupRemote"), 1)
        self.assertEqual(json.load(open(self.state))["repaired"], ["flathub"])
        again = Fake(remotes=["flathub"], installed=[BAZAAR])
        self.run_it(again)
        self.assertNotIn("SetupRemote", again.methods())                # recorded: not again

    def test_a_failed_repair_is_tried_again_next_time_and_does_not_stop_the_rest(self):
        fake = Fake(remotes=["flathub"], remote_ok=False, installed=[BAZAAR])
        self.assertEqual(self.run_it(fake), 0)
        self.assertEqual(json.load(open(self.state))["repaired"], [])

    def test_a_system_without_flathub_does_not_get_it_back_just_for_the_repair(self):
        fake = Fake(remotes=["acme"], setting="")
        self.run_it(fake)
        self.assertNotIn("SetupRemote", fake.methods())

    def test_an_empty_setting_does_nothing(self):
        fake = Fake(setting="")
        self.assertEqual(self.run_it(fake), 0)
        self.assertEqual(fake.methods(), ["ListRemotes", "Get"])

    def test_several_ids_and_a_bad_one(self):
        fake = Fake(setting=f"{BAZAAR}, org.gnome.Calculator ; rm -rf /")
        self.assertEqual(self.run_it(fake), 0)
        installs = [a[0] for m, a in fake.calls if m == "Install"]
        self.assertEqual(installs, [BAZAAR, "org.gnome.Calculator"])        # the bad words are not application ids and are ignored

    def test_ids_are_split_on_spaces_and_commas(self):
        self.assertEqual(self.module.ids_of("a.b.c, d.e.f  g.h.i"), ["a.b.c", "d.e.f", "g.h.i"])
        self.assertEqual(self.module.ids_of(""), [])


class DefaultSources(unittest.TestCase):
    """`source:id` entries: an application from the source the image ships, next to the ones from Flathub."""
    setUp, run_it, define, offered = DefaultApps.setUp, DefaultApps.run_it, DefaultApps.define, DefaultApps.offered

    def test_an_app_from_the_ersa_source_adds_the_source_with_its_pinned_key_and_installs_from_it(self):
        self.define()
        fake = Fake(setting=f"ersa:{DIALER}")
        self.assertEqual(self.run_it(fake), 0)
        self.assertEqual(fake.methods(), ["ListRemotes", "AddRemote", "Get", "ListInstalled", "InstallFrom"])
        self.assertEqual(fake.calls[1], ("AddRemote", ("ersa", "https://example.test/repo/", KEY, "Ersa apps")))
        self.assertEqual(fake.calls[4], ("InstallFrom", ("ersa", DIALER)))
        self.assertEqual(self.offered(), [DIALER])

    def test_the_app_store_and_an_ersa_app_are_both_installed_each_from_its_own_source(self):
        self.define()
        fake = Fake(setting=f"{BAZAAR} ersa:{DIALER}")
        self.assertEqual(self.run_it(fake), 0)
        self.assertEqual([c for c in fake.calls if c[0] in ("Install", "InstallFrom")],
                         [("Install", (BAZAAR,)), ("InstallFrom", ("ersa", DIALER))])
        self.assertEqual(sorted(self.offered()), sorted([BAZAAR, DIALER]))

    def test_an_unreachable_flathub_does_not_hold_back_the_ersa_app(self):
        self.define()
        fake = Fake(setting=f"{BAZAAR} ersa:{DIALER}", remote_ok=False)
        self.assertEqual(self.run_it(fake), 1)                       # Flathub is tried again later
        self.assertEqual(self.offered(), [DIALER])

    def test_an_unreachable_ersa_source_does_not_hold_back_the_app_store(self):
        self.define()
        fake = Fake(setting=f"{BAZAAR} ersa:{DIALER}", add_ok=False)
        self.assertEqual(self.run_it(fake), 1)
        self.assertEqual(self.offered(), [BAZAAR])
        self.assertNotIn("InstallFrom", fake.methods())

    def test_a_source_that_is_there_already_is_not_added_again(self):
        self.define()
        fake = Fake(setting=f"ersa:{DIALER}", remotes=["ersa"])
        self.assertEqual(self.run_it(fake), 0)
        self.assertNotIn("AddRemote", fake.methods())
        self.assertIn("InstallFrom", fake.methods())

    def test_a_source_nobody_defined_is_skipped_and_is_not_a_failure_to_repeat(self):
        fake = Fake(setting=f"acme:{DIALER}")
        self.assertEqual(self.run_it(fake), 0)
        self.assertNotIn("AddRemote", fake.methods())
        self.assertEqual(self.offered(), [])

    def test_an_installed_ersa_app_is_only_recorded(self):
        fake = Fake(setting=f"ersa:{DIALER}", installed=[DIALER])
        self.assertEqual(self.run_it(fake), 0)
        self.assertEqual(fake.methods(), ["ListRemotes", "Get", "ListInstalled"])
        self.assertEqual(self.offered(), [DIALER])

    def test_a_malformed_entry_is_ignored(self):
        fake = Fake(setting=f"a:b:{DIALER} :{DIALER} -x:{DIALER}")
        self.assertEqual(self.run_it(fake), 0)
        self.assertEqual(fake.methods(), ["ListRemotes", "Get"])

    def test_entries_name_the_source_and_default_to_flathub(self):
        self.assertEqual(self.module.entries_of(f"{BAZAAR} ersa:{DIALER}?bluetooth"),
                         [("flathub", BAZAAR, BAZAAR, None), ("ersa", DIALER, f"ersa:{DIALER}?bluetooth", "bluetooth")])

    def test_an_entry_with_a_feature_is_installed_where_the_computer_has_it(self):
        self.define()
        fake = Fake(setting=f"ersa:{DIALER}?bluetooth", features={"bluetooth": "present"})
        self.assertEqual(self.run_it(fake), 0)
        self.assertIn(("Get", ("bluetooth",)), fake.calls)
        self.assertEqual(fake.calls[-1], ("InstallFrom", ("ersa", DIALER)))
        self.assertEqual(self.offered(), [DIALER])

    def test_an_entry_is_skipped_without_the_feature_and_not_recorded_so_a_later_start_can_install_it(self):
        self.define()
        fake = Fake(setting=f"ersa:{DIALER}?bluetooth", features={"bluetooth": "absent"})
        self.assertEqual(self.run_it(fake), 0)                      # not a failure: nothing to retry in ten minutes
        self.assertNotIn("InstallFrom", fake.methods())
        self.assertNotIn("InstallFrom", fake.methods())              # the source is there, the app is not installed
        self.assertEqual(self.offered(), [])
        later = Fake(setting=f"ersa:{DIALER}?bluetooth", features={"bluetooth": "present"})   # a dongle was plugged in
        self.assertEqual(self.run_it(later), 0)
        self.assertEqual(self.offered(), [DIALER])

    def test_a_feature_that_cannot_be_told_is_not_present(self):
        self.define()
        fake = Fake(setting=f"ersa:{DIALER}?fingerprint", features={"fingerprint": "unknown"})
        self.assertEqual(self.run_it(fake), 0)
        self.assertNotIn("InstallFrom", fake.methods())

    def test_a_feature_foundation_does_not_know_skips_the_entry_and_never_means_install_anyway(self):
        self.define()
        fake = Fake(setting=f"ersa:{DIALER}?telepathy", features={})
        self.assertEqual(self.run_it(fake), 0)
        self.assertNotIn("InstallFrom", fake.methods())
        self.assertEqual(self.offered(), [])

    def test_a_condition_on_one_entry_does_not_hold_back_another(self):
        self.define()
        fake = Fake(setting=f"{BAZAAR} ersa:{DIALER}?bluetooth", features={"bluetooth": "absent"})
        self.assertEqual(self.run_it(fake), 0)
        self.assertEqual(self.offered(), [BAZAAR])

    def test_a_malformed_condition_is_ignored(self):
        fake = Fake(setting=f"{DIALER}? {DIALER}?Bad-Name ersa:{DIALER}?a?b", features={})
        self.assertEqual(self.run_it(fake), 0)
        self.assertEqual(fake.methods(), ["ListRemotes", "Get"])

    def test_a_defined_source_is_added_even_when_nothing_comes_from_it_and_only_once(self):
        self.define()
        fake = Fake(installed=[BAZAAR])
        self.assertEqual(self.run_it(fake), 0)
        self.assertEqual(fake.methods().count("AddRemote"), 1)
        again = Fake(installed=[BAZAAR])                # the person may have removed it: not added again
        self.run_it(again)
        self.assertNotIn("AddRemote", again.methods())

    def test_definitions_are_read_and_a_broken_one_is_skipped_with_a_message(self):
        self.define()
        self.define(name="nokey", key="not a key")
        self.define(name="http", url="http://example.test/repo/")
        messages = []
        found = self.module.load_remotes(self.remotes_dir, messages.append)
        self.assertEqual(list(found), ["ersa"])
        self.assertEqual(found["ersa"], {"title": "Ersa apps", "url": "https://example.test/repo/", "key": KEY})
        self.assertEqual(len(messages), 2)

    def test_no_definitions_directory_means_no_definitions(self):
        self.assertEqual(self.module.load_remotes(os.path.join(self.tmp.name, "nothing")), {})


if __name__ == "__main__":
    unittest.main()
