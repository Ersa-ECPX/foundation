"""Fixtures shared by the backend tests: fake system trees, a real GPT image, a UKI-like PE file."""

import os
import shutil
import struct
import subprocess
import tempfile

# The disk layout comes from the image build (device.toml); tests use the generic PC's numbers.
os.environ.setdefault("FOUNDATION_DISK", os.path.join(os.path.dirname(os.path.abspath(__file__)), "disk.json"))

ROOT_TYPE = "4f68bce3-e8cd-4db1-96e7-fbcaf984b709"
VERITY_TYPE = "2c7357ed-ebd2-46d9-aec1-23d437ec2bf5"
ESP_TYPE = "C12A7328-F81F-11D2-BA4B-00A0C93EC93B"
LOADER_GUID = "4a67b082-0a4c-41cf-b6c7-440b29bb8c4f"
MIB = 1024 * 1024


def build_pe(cmdline, raw_size=512, signed=False, with_cmdline=True, pcrpkey=None):
    """A minimal PE32+ file with a .linux and (optionally) a .cmdline section, and a .pcrpkey section when `pcrpkey` bytes are given."""
    sections = [(b".linux", 0x400, 0x200, 0x200)]
    if with_cmdline:
        sections.append((b".cmdline", 0x600, raw_size, len(cmdline) + 1))
    if pcrpkey is not None:
        sections.append((b".pcrpkey", 0x600 + raw_size, 0x200, len(pcrpkey) + 1))
    out = bytearray(0x600 + raw_size + 0x200)
    out[0:2] = b"MZ"
    struct.pack_into("<I", out, 0x3C, 0x40)
    out[0x40:0x44] = b"PE\0\0"
    optional_size = 112 + 16 * 8
    struct.pack_into("<HHIIIHH", out, 0x44, 0x8664, len(sections), 0, 0, 0, optional_size, 0x22)
    optional = 0x44 + 20
    struct.pack_into("<H", out, optional, 0x20B)
    if signed:
        struct.pack_into("<II", out, optional + 112 + 4 * 8, 0x900, 0x100)
    table = optional + optional_size
    for index, (name, pointer, size, virtual) in enumerate(sections):
        struct.pack_into("<8sIIII", out, table + index * 40, name, virtual, 0x1000 * (index + 1), size, pointer)
        struct.pack_into("<I", out, table + index * 40 + 36, 0x40000040)   # initialized data, readable
    if with_cmdline:
        out[0x600:0x600 + len(cmdline)] = cmdline
    if pcrpkey is not None:
        out[0x600 + raw_size:0x600 + raw_size + len(pcrpkey)] = pcrpkey
    return bytes(out)


def hash_for(name):
    """A root hash (64 hex digits) for a slot that holds version `name`: the same name always gives the same hash."""
    import hashlib
    return hashlib.sha256(name.encode()).hexdigest()


def sfdisk(image, script):
    subprocess.run(["sfdisk", "-q", image], input=script.encode(), check=True, capture_output=True)


class SliceFile:
    """A file object over a byte range of a disk image: stands in for a partition device."""

    def __init__(self, path, offset, length, mode):
        self._f = open(path, "r+b" if "+" in mode or "w" in mode else "rb")
        self._offset, self._length, self._pos = offset, length, 0

    def seek(self, pos, whence=0):
        self._pos = pos if whence == 0 else self._length + pos
        return self._pos

    def read(self, count=-1):
        count = self._length - self._pos if count < 0 else min(count, self._length - self._pos)
        self._f.seek(self._offset + self._pos)
        data = self._f.read(max(0, count))
        self._pos += len(data)
        return data

    def write(self, data):
        if self._pos + len(data) > self._length:
            raise OSError("write past the end of the partition")
        self._f.seek(self._offset + self._pos)
        self._f.write(data)
        self._pos += len(data)
        return len(data)

    def flush(self):
        self._f.flush()

    def fileno(self):
        return self._f.fileno()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._f.close()


class FakeSystem:
    """A temporary directory laid out like the parts of a running system the slot code reads.

    Every slot is a dm-verity pair of partitions: slot k has its root partition k*2+1 (label ecp-root-a, -b, ...) and its hash
    partition k*2+2 (ecp-verity-a, ...); the ESP is last. A slot named "X" holds version X: its partitions' UUIDs are the two
    halves of hash_for("X"), which is what the kernel image of version X (`uki("X")`) names on its command line. "empty" slots
    have random UUIDs, and "live:X" is the installer medium's root (labels ecp-live, ecp-live-verity)."""

    def __init__(self, slot_names=("0.2.0", "empty"), running=1, root_mib=4):
        import uuid as uuidlib
        self.tmp = tempfile.mkdtemp()
        t = self.tmp
        self.slot_names = tuple(slot_names)
        self.image = os.path.join(t, "dev", "vda")
        os.makedirs(os.path.dirname(self.image))
        with open(self.image, "wb") as handle:
            handle.truncate(96 * MIB)
        script = "label: gpt\nfirst-lba: 2048\n\n"
        for index, name in enumerate(self.slot_names):
            if name.startswith("live:"):
                root_label, verity_label = "ecp-live", "ecp-live-verity"
            else:
                suffix = chr(ord("a") + index)
                root_label, verity_label = f"ecp-root-{suffix}", f"ecp-verity-{suffix}"
            if name == "empty":
                data_uuid, hash_uuid = uuidlib.uuid4(), uuidlib.uuid4()
            else:
                value = hash_for(name[5:] if name.startswith("live:") else name)
                data_uuid, hash_uuid = uuidlib.UUID(value[:32]), uuidlib.UUID(value[32:])
            script += f'size={root_mib}M, type={ROOT_TYPE}, name="{root_label}", uuid={data_uuid}\n'
            script += f'size=1M, type={VERITY_TYPE}, name="{verity_label}", uuid={hash_uuid}\n'
        script += f'size=8M, type={ESP_TYPE}, name="ECP-ESP"\n'
        sfdisk(self.image, script)
        self.running = running
        # sysfs: class/block/vda -> devices/vda, class/block/vdaN -> devices/vda/vdaN
        sysfs = os.path.join(t, "sys")
        os.makedirs(os.path.join(sysfs, "class/block"))
        os.makedirs(os.path.join(sysfs, "devices/vda/queue"))
        with open(os.path.join(sysfs, "devices/vda/queue/logical_block_size"), "w") as handle:
            handle.write("512\n")
        os.symlink("../../devices/vda", os.path.join(sysfs, "class/block/vda"))
        for number in range(1, 2 * len(self.slot_names) + 2):
            node = os.path.join(sysfs, f"devices/vda/vda{number}")
            os.makedirs(node)
            with open(os.path.join(node, "partition"), "w") as handle:
                handle.write(f"{number}\n")
            os.symlink(f"../../devices/vda/vda{number}", os.path.join(sysfs, f"class/block/vda{number}"))
        self.esp = os.path.join(t, "esp")
        os.makedirs(os.path.join(self.esp, "EFI/Linux"))
        self.efivars = os.path.join(t, "efivars")
        os.makedirs(self.efivars)
        self.mountinfo = os.path.join(t, "mountinfo")
        self.write_mountinfo([])
        self.paths = {
            "state": os.path.join(t, "state"), "efivars": self.efivars, "os_release": os.path.join(t, "os-release"),
            "mountinfo": self.mountinfo, "sysfs": sysfs, "dev": os.path.join(t, "dev"), "esp": self.esp,
            "root": os.path.join(t, "root"), "bus": "session",
            # a test machine has no TPM, whatever the computer running the tests has
            "tpm_class": os.path.join(t, "tpm-class"), "tpmrm": os.path.join(t, "tpmrm0")}
        with open(self.paths["os_release"], "w") as handle:
            handle.write('ID="opensuse-tumbleweed"\nIMAGE_ID=ecp\n')

    def hold(self, slot_index, version):
        """Make slot `slot_index` (0 is the first) hold `version`: its two partitions get the UUIDs of that version's root hash."""
        import uuid as uuidlib
        value = hash_for(version)
        for offset, half in ((1, value[:32]), (2, value[32:])):
            number = slot_index * 2 + offset
            subprocess.run(["sfdisk", "--part-uuid", self.image, str(number), str(uuidlib.UUID(half))], check=True, capture_output=True)

    def write_mountinfo(self, extra):
        number = self.running * 2 - 1       # `running` counts slots from 1; the root partition of slot k is 2k-1
        lines = [f"36 35 0:1 / / ro - erofs /dev/vda{number} ro"] + extra
        with open(self.mountinfo, "w") as handle:
            handle.write("\n".join(lines) + "\n")

    def uki(self, name, tries=None, root=None, **kw):
        """Create a UKI file for slot `name`; returns its file name."""
        suffix = "" if tries is None else f"+{tries}"
        filename = f"ecp_{name}{suffix}.efi"
        cmdline = f"quiet roothash={hash_for(root or name)} rw".encode()
        with open(os.path.join(self.esp, "EFI/Linux", filename), "wb") as handle:
            handle.write(build_pe(cmdline, **kw))
        return filename

    def efivar(self, name, value):
        with open(os.path.join(self.efivars, f"{name}-{LOADER_GUID}"), "wb") as handle:
            handle.write(b"\x07\x00\x00\x00" + value.encode("utf-16-le") + b"\x00\x00")

    def fill_slot(self, number, data, erofs_bytes=None):
        """Write `data` into partition `number`, with an EROFS superblock saying `erofs_bytes`."""
        from foundationd.backends import gpt
        part = [p for p in gpt.read_table(self.image) if p.number == number][0]
        payload = bytearray(data)
        if erofs_bytes:
            payload[1024:1028] = struct.pack("<I", 0xE0F5E1E2)
            payload[1024 + 12] = 12
            struct.pack_into("<I", payload, 1024 + 36, erofs_bytes >> 12)
        with open(self.image, "r+b") as handle:
            handle.seek(part.offset)
            handle.write(bytes(payload))
        return part

    def make_device_files(self):
        """Create dev/vdaN as plain files holding each partition's bytes, for tests that run the real
        workers (which open partition device paths)."""
        from foundationd.backends import gpt
        with open(self.image, "rb") as disk:
            for part in gpt.read_table(self.image):
                disk.seek(part.offset)
                with open(os.path.join(self.tmp, "dev", f"vda{part.number}"), "wb") as out:
                    out.write(disk.read(part.size))

    def opener(self):
        from foundationd.backends import gpt
        parts = {p.number: p for p in gpt.read_table(self.image)}

        def open_partition(path, mode="rb"):
            number = int(os.path.basename(path).removeprefix("vda").removeprefix("p"))
            return SliceFile(self.image, parts[number].offset, parts[number].size, mode)
        return open_partition

    def cleanup(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class Recorder:
    """A worker context that records what a backend reports."""

    def __init__(self):
        self.steps, self.logs, self.progress_values, self.committed = [], [], [], False

    def step(self, step_id, title):
        self.steps.append(step_id)

    def progress(self, fraction):
        self.progress_values.append(fraction)

    def log(self, text):
        self.logs.append(text)

    def commit(self):
        self.committed = True


def tool_available(name):
    return shutil.which(name) is not None


def open_feed(www, ring="stable", arch=None):
    """The file a web server in `www` answers the update feed from: <www>/<ring>/latest/<arch>."""
    directory = os.path.join(www, ring, "latest")
    os.makedirs(directory, exist_ok=True)
    return open(os.path.join(directory, arch or os.uname().machine), "w")


def write_payload(root, version="0.2.0", roothash="12" * 32):
    """Put an update archive where an installer medium carries the operating system to install (usr/share/ersa/payload)."""
    import hashlib
    import io
    import json
    import tarfile
    root_image, tree = os.urandom(1024 * 1024), os.urandom(64 * 1024)
    uki = build_pe(f"ro roothash={roothash}".encode(), raw_size=1024)

    def sha(data):
        return hashlib.sha256(data).hexdigest()
    manifest = json.dumps({"format": 1, "name": "ecp", "version": version, "arch": os.uname().machine, "roothash": roothash,
                           "root": {"file": "root.erofs", "sha256": sha(root_image), "size": len(root_image)},
                           "verity": {"file": "verity.img", "sha256": sha(tree), "size": len(tree)},
                           "uki": {"file": "uki.efi", "sha256": sha(uki), "size": len(uki)}}).encode()
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for name, data in (("manifest.json", manifest), ("uki.efi", uki), ("root.erofs", root_image), ("verity.img", tree)):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    directory = os.path.join(root, "usr/share/ersa/payload")
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, f"ecp_{version}-{os.uname().machine}.tar")
    with open(path, "wb") as handle:
        handle.write(buffer.getvalue())
    return path
