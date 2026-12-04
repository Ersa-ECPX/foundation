"""The disk layout of an installed system, in one place.

`systemd-repart` definitions are generated from these numbers when a system is deployed to a disk (deploy.py). The numbers are not
written here: the image build writes them from the device's `device.toml` ([storage.gpt]) to /usr/share/foundation/disk.json, the
same numbers it makes the image's own disk from, so the two cannot differ. FOUNDATION_DISK names another file (tests, development).
"""

import json
import os

MIB = 1024 * 1024
GIB = 1024 * MIB
OVERHEAD = 16 * MIB              # partition tables and alignment
DISK_FILE = "/usr/share/foundation/disk.json"


class LayoutUnknown(RuntimeError):
    """The image carries no description of its disk."""


_cache = {}


def _numbers():
    path = os.environ.get("FOUNDATION_DISK", DISK_FILE)
    if path not in _cache:
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
            _cache[path] = {key: int(data[key]) for key in ("esp", "recovery", "root", "verity", "data_min")}
        except (OSError, ValueError, KeyError) as error:
            raise LayoutUnknown(f"the disk layout is not known: cannot read {path} ({error}); it is written into the image from device.toml") from None
    return _cache[path]


def __getattr__(name):
    """ESP, RECOVERY, ROOT_SLOT, VERITY_SLOT, DATA_MIN and MIN_DISK, read from the file when first used."""
    n = _numbers if name in ("ESP", "RECOVERY", "ROOT_SLOT", "VERITY_SLOT", "DATA_MIN", "MIN_DISK") else None
    if n is None:
        raise AttributeError(name)
    d = n()
    values = {"ESP": d["esp"], "RECOVERY": d["recovery"], "ROOT_SLOT": d["root"], "VERITY_SLOT": d["verity"], "DATA_MIN": d["data_min"]}
    values["MIN_DISK"] = d["esp"] + d["recovery"] + 2 * (d["root"] + d["verity"]) + d["data_min"] + OVERHEAD
    return values[name]


# Slot labels never change (docs/features/dm-verity.md): what a slot holds is named by the root hash, which sets the
# partition UUIDs. The installer medium's own root is labelled differently, so it is never taken for a slot.
ROOT_LABELS = ("ecp-root-a", "ecp-root-b")
VERITY_LABELS = ("ecp-verity-a", "ecp-verity-b")


def rows():
    ESP, RECOVERY, ROOT_SLOT, VERITY_SLOT = (__getattr__(n) for n in ("ESP", "RECOVERY", "ROOT_SLOT", "VERITY_SLOT"))
    """The planned partitions, in order: (label, size in bytes or None for 'the rest', note)."""
    return [
        ("ECP-ESP", ESP, "boot loader and the kernel image"),
        ("ECP-RECOVERY", RECOVERY, "reserved for a recovery system"),
        (ROOT_LABELS[0], ROOT_SLOT, "root slot A: the operating system"),
        (VERITY_LABELS[0], VERITY_SLOT, "root slot A: its dm-verity hash tree"),
        (ROOT_LABELS[1], ROOT_SLOT, "root slot B: empty, for the next update"),
        (VERITY_LABELS[1], VERITY_SLOT, "root slot B: its dm-verity hash tree"),
        ("ECP-DATA", None, "/var and /home (btrfs), the rest of the disk"),
    ]


def definitions(esp_source, seed_source, root_uuid, verity_uuid, data="plain"):
    """The repart.d files (name -> text). `esp_source` and `seed_source` are directories holding what the ESP and the
    data volume start with. `root_uuid` and `verity_uuid` are the GPT UUIDs of root slot A's two partitions: the two halves
    of the root hash, which is how the kernel image (whose command line names the hash) finds them (see verity.py).
    `data` is "plain" (the data volume as it always was), "encrypted" (a LUKS2 volume, made with a key file: see encryption.py) or
    "none" (left out: an encrypted volume is added by a second, online run of systemd-repart)."""
    ESP, RECOVERY, ROOT_SLOT, VERITY_SLOT, DATA_MIN = (__getattr__(n) for n in ("ESP", "RECOVERY", "ROOT_SLOT", "VERITY_SLOT", "DATA_MIN"))
    result = {
        "00-esp.conf": f"""[Partition]
Type=esp
Label=ECP-ESP
Format=vfat
CopyFiles={esp_source}:/
SizeMinBytes={ESP}
SizeMaxBytes={ESP}
""",
        "05-recovery.conf": f"""[Partition]
Type=linux-generic
Label=ECP-RECOVERY
SizeMinBytes={RECOVERY}
SizeMaxBytes={RECOVERY}
""",
        "10-root-a.conf": f"""[Partition]
Type=root
Label={ROOT_LABELS[0]}
UUID={root_uuid}
ReadOnly=yes
SizeMinBytes={ROOT_SLOT}
SizeMaxBytes={ROOT_SLOT}
""",
        "11-root-verity-a.conf": f"""[Partition]
Type=root-verity
Label={VERITY_LABELS[0]}
UUID={verity_uuid}
ReadOnly=yes
SizeMinBytes={VERITY_SLOT}
SizeMaxBytes={VERITY_SLOT}
""",
        "15-root-b.conf": f"""[Partition]
Type=root
Label={ROOT_LABELS[1]}
ReadOnly=yes
SizeMinBytes={ROOT_SLOT}
SizeMaxBytes={ROOT_SLOT}
""",
        "16-root-verity-b.conf": f"""[Partition]
Type=root-verity
Label={VERITY_LABELS[1]}
ReadOnly=yes
SizeMinBytes={VERITY_SLOT}
SizeMaxBytes={VERITY_SLOT}
""",
    }
    if data != "none":
        encrypt = "Encrypt=key-file\n" if data == "encrypted" else ""
        result["30-data.conf"] = f"""[Partition]
Type=linux-generic
Label=ECP-DATA
{encrypt}Format=btrfs
Subvolumes=/var /home
CopyFiles={seed_source}/var:/var
CopyFiles={seed_source}/home:/home
SizeMinBytes={DATA_MIN}
"""
    return result
