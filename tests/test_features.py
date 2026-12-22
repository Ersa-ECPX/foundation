"""Features: what this computer has. The providers (against a fake sysfs), and List and Get through a real daemon and the command line."""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

from foundationd.backends import features  # noqa: E402
from foundationd.errors import NotFound  # noqa: E402
from test_cli import Cli  # noqa: E402
from test_foundationd_bus import NAME, BusCase  # noqa: E402

FEATURES = NAME + ".Features"
NAMES = ["bluetooth", "fingerprint", "tpm2", "wifi"]


def make_machine(root, bluetooth=(), wifi=(), tpm=None):
    """A fake /sys: adapters named by `bluetooth` (hci0), wireless devices by `wifi` (phy0), tpm={"tpm0": "2"}."""
    sysfs, tpm_class = os.path.join(root, "sys"), os.path.join(root, "tpm-class")
    for name in bluetooth:
        os.makedirs(os.path.join(sysfs, "class", "bluetooth", name))
    for name in wifi:
        os.makedirs(os.path.join(sysfs, "class", "ieee80211", name))
    os.makedirs(os.path.join(sysfs, "class"), exist_ok=True)
    os.makedirs(tpm_class, exist_ok=True)
    for chip, version in (tpm or {}).items():
        os.makedirs(os.path.join(tpm_class, chip))
        if version is not None:
            with open(os.path.join(tpm_class, chip, "tpm_version_major"), "w") as handle:
                handle.write(version + "\n")
    return {"sysfs": sysfs, "tpm_class": tpm_class, "bus": "session"}


class Providers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(setattr, features, "_fprint_devices", features._fprint_devices)
        features._fprint_devices = lambda bus: None             # no fprintd, whatever the computer running the tests has

    def state(self, name, **machine):
        return features.describe(name, make_machine(tempfile.mkdtemp(dir=self.tmp.name), **machine))      # a fresh machine for each question

    def test_bluetooth_is_present_when_the_kernel_has_registered_an_adapter(self):
        found = self.state("bluetooth", bluetooth=["hci0", "rfkill"])
        self.assertEqual((found["state"], found["detail"]), ("present", "hci0"))     # only hciN counts, nothing else in the class

    def test_bluetooth_is_absent_without_one(self):
        self.assertEqual(self.state("bluetooth")["state"], "absent")

    def test_wifi(self):
        self.assertEqual(self.state("wifi", wifi=["phy0"])["state"], "present")
        self.assertEqual(self.state("wifi")["state"], "absent")

    def test_a_tpm_2_is_present(self):
        self.assertEqual(self.state("tpm2", tpm={"tpm0": "2"})["state"], "present")

    def test_only_a_tpm_1_2_is_absent_for_tpm2(self):
        found = self.state("tpm2", tpm={"tpm0": "1"})
        self.assertEqual((found["state"], found["detail"]), ("absent", "only a TPM 1.2"))

    def test_a_tpm_whose_version_is_not_told_is_unknown_not_guessed(self):
        self.assertEqual(self.state("tpm2", tpm={"tpm0": None})["state"], "unknown")

    def test_no_tpm_is_absent(self):
        self.assertEqual(self.state("tpm2")["state"], "absent")

    def test_the_fingerprint_reader_is_what_fprintd_lists(self):
        features._fprint_devices = lambda bus: ["/net/reactivated/Fprint/Device/0"]
        self.assertEqual(self.state("fingerprint")["state"], "present")
        features._fprint_devices = lambda bus: []
        self.assertEqual(self.state("fingerprint")["state"], "absent")

    def test_without_fprintd_the_fingerprint_reader_is_unknown_not_absent(self):
        self.assertEqual(self.state("fingerprint")["state"], "unknown")

    def test_a_name_nobody_registered_is_an_error_not_a_state(self):
        with self.assertRaises(NotFound):
            self.state("telepathy")

    def test_a_provider_that_breaks_is_unknown_and_does_not_hide_the_others(self):
        def broken(paths):
            raise OSError("boom")
        features.REGISTRY["broken"] = ("Broken", broken)
        self.addCleanup(features.REGISTRY.pop, "broken")
        rows = {r["name"]: r for r in features.describe_all(make_machine(self.tmp.name, bluetooth=["hci0"]))}
        self.assertEqual(rows["broken"]["state"], "unknown")
        self.assertIn("boom", rows["broken"]["detail"])
        self.assertEqual(rows["bluetooth"]["state"], "present")

    def test_every_feature_has_a_title_a_valid_name_and_a_provider(self):
        for name, (title, detect) in features.REGISTRY.items():
            self.assertRegex(name, features.NAME)
            self.assertTrue(title)
            self.assertTrue(callable(detect))
        self.assertEqual(sorted(features.REGISTRY)[:4], NAMES)


class Machine(Cli, BusCase):
    """The interface and the command line, on a computer with a Bluetooth adapter and a TPM 1.2 and nothing else."""

    def setUp(self):
        self.machine = tempfile.TemporaryDirectory()
        self.addCleanup(self.machine.cleanup)
        paths = make_machine(self.machine.name, bluetooth=["hci0"], tpm={"tpm0": "1"})
        self.extra_args = ("--worker-command", f"{sys.executable} -m foundationd.worker",
                           "--sysfs-path", paths["sysfs"], "--tpm-class-path", paths["tpm_class"])
        super().setUp()

    def test_list_has_every_feature_with_name_title_and_state(self):
        (rows,) = self.call(FEATURES, "List")
        self.assertEqual([r["name"] for r in rows], NAMES)
        by = {r["name"]: r for r in rows}
        self.assertEqual(by["bluetooth"]["state"], "present")
        self.assertEqual(by["wifi"]["state"], "absent")
        self.assertEqual(by["tpm2"]["state"], "absent")
        self.assertEqual(by["fingerprint"]["state"], "unknown")       # fprintd is not on the private bus
        self.assertTrue(all(r["title"] for r in rows))

    def test_get_answers_one_feature(self):
        (found,) = self.call(FEATURES, "Get", "(s)", "bluetooth")
        self.assertEqual((found["name"], found["state"], found["detail"]), ("bluetooth", "present", "hci0"))

    def test_a_feature_this_foundation_does_not_know_is_not_found(self):
        self.assertEqual(self.error_of(FEATURES, "Get", "(s)", "telepathy"), "org.ersa.Foundation1.Error.NotFound")

    def test_a_name_that_cannot_be_a_feature_is_not_found_too(self):
        self.assertEqual(self.error_of(FEATURES, "Get", "(s)", "../etc/passwd"), "org.ersa.Foundation1.Error.NotFound")

    def test_the_manager_lists_the_capability(self):
        (status,) = self.call(NAME + ".Manager", "GetStatus")
        self.assertIn("features", status["capabilities"])

    def test_the_command_line_lists_features(self):
        code, out, err = self.cli("features", "list")
        self.assertEqual(code, 0, err)
        for name in NAMES:
            self.assertIn(name, out)

    def test_get_exits_0_for_a_present_feature_and_1_for_an_absent_one(self):
        self.assertEqual(self.cli("features", "get", "bluetooth")[0], 0)
        code, out, _err = self.cli("features", "get", "wifi")
        self.assertEqual(code, 1)
        self.assertIn("absent", out)

    def test_get_for_an_unknown_name_fails_with_a_message(self):
        code, _out, err = self.cli("features", "get", "telepathy")
        self.assertNotEqual(code, 0)
        self.assertIn("telepathy", err)

    def test_json_output(self):
        code, out, _err = self.cli("features", "get", "bluetooth", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["state"], "present")


if __name__ == "__main__":
    unittest.main()
