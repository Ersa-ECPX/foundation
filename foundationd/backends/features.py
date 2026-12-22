"""What this computer has: a fixed list of features, each answered by one provider (read only).

A provider is a function `detect(paths) -> (state, detail)` registered with @feature(name, title). The state is
  present  the hardware is there,
  absent   it is not,
  unknown  this provider cannot tell (the service that would say is not installed or does not answer).
A name nobody registered is not a state: asking for it is an error (NotFound), so a client can tell "this foundation does not know the
feature" from "this computer does not have it". The names are a stable, documented list (docs/features/hardware-features.md); a provider
reads sysfs through `paths` (so tests can point it at a directory) or asks the service that owns the answer, and never changes anything.
"""

import os
import re

from ..errors import NotFound

PRESENT, ABSENT, UNKNOWN = "present", "absent", "unknown"
NAME = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
FPRINT_TIMEOUT_MS = 5000

REGISTRY = {}


def feature(name, title):
    """Register a provider for the feature `name`."""
    def register(function):
        if name in REGISTRY:
            raise RuntimeError(f"duplicate feature {name}")
        REGISTRY[name] = (title, function)
        return function
    return register


def _entries(directory, pattern):
    try:
        return sorted(n for n in os.listdir(directory) if re.fullmatch(pattern, n))
    except OSError:
        return []


def _read(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return None


@feature("bluetooth", "Bluetooth adapter")
def bluetooth(paths):
    adapters = _entries(os.path.join(paths.get("sysfs", "/sys"), "class", "bluetooth"), r"hci\d+")
    return (PRESENT, ", ".join(adapters)) if adapters else (ABSENT, "the kernel has registered no adapter")


@feature("wifi", "Wi-Fi adapter")
def wifi(paths):
    phys = _entries(os.path.join(paths.get("sysfs", "/sys"), "class", "ieee80211"), r"phy\d+")
    return (PRESENT, ", ".join(phys)) if phys else (ABSENT, "the kernel has registered no wireless device")


@feature("tpm2", "TPM 2.0")
def tpm2(paths):
    base = paths.get("tpm_class", "/sys/class/tpm")
    chips = _entries(base, r"tpm\d+")
    if not chips:
        return ABSENT, "no TPM"
    versions = {chip: _read(os.path.join(base, chip, "tpm_version_major")) for chip in chips}
    if any(v == "2" for v in versions.values()):
        return PRESENT, ", ".join(c for c, v in versions.items() if v == "2")
    if all(v == "1" for v in versions.values()):
        return ABSENT, "only a TPM 1.2"
    return UNKNOWN, "the kernel does not say which TPM version this is"


def _fprint_devices(bus):
    """The fingerprint readers fprintd lists, or None when fprintd cannot be asked. Starting fprintd (it is started by D-Bus on demand
    and leaves again when idle) is how the question is answered."""
    from gi.repository import Gio, GLib
    try:
        connection = Gio.bus_get_sync(Gio.BusType.SESSION if bus == "session" else Gio.BusType.SYSTEM, None)
        reply = connection.call_sync("net.reactivated.Fprint", "/net/reactivated/Fprint/Manager", "net.reactivated.Fprint.Manager",
                                     "GetDevices", None, GLib.VariantType("(ao)"), Gio.DBusCallFlags.NONE, FPRINT_TIMEOUT_MS, None)
    except GLib.Error:
        return None
    return list(reply.unpack()[0])


@feature("fingerprint", "Fingerprint reader")
def fingerprint(paths):
    devices = _fprint_devices(paths.get("bus", "system"))
    if devices is None:
        return UNKNOWN, "fprintd is not installed or does not answer"
    return (PRESENT, f"{len(devices)} reader(s)") if devices else (ABSENT, "fprintd sees no reader")


def describe(name, paths):
    """One feature as {name, title, state, detail}. Raises NotFound for a name no provider is registered for."""
    if not isinstance(name, str) or name not in REGISTRY:
        raise NotFound(f"this foundation has no feature named {name!r}" if isinstance(name, str) else "no such feature")
    title, detect = REGISTRY[name]
    try:
        state, detail = detect(paths)
    except Exception as error:  # noqa: BLE001 - one broken provider must not hide the others
        state, detail = UNKNOWN, f"the check failed: {error}"
    return {"name": name, "title": title, "state": state, "detail": detail}


def describe_all(paths):
    return [describe(name, paths) for name in sorted(REGISTRY)]
