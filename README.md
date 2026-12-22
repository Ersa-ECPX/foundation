# foundation and foundationd

`foundation` is the command line of the Ersa Compute Platform. `foundationd` is the management
service behind it. Together they are the single supported way to inspect and change the operating
system: boot slots, applications, compatibility packages, system extensions and settings.

This repository holds the sources of `foundation` (the command line), `foundationd` (the service), Deck (`foundation_deck`, the
management window) and the graphical installer (`foundation_installer`). It is one of three repositories of the Ersa Compute
Platform: `ecp-mkosi` (the image build, device descriptions, scripts and the documentation under `docs/`, start at
`docs/guide/overview.md`), `packages` (RPM specs and the CI that builds the RPM repository) and this one. Paths below are relative to
this repository's root.

```
 foundation (CLI)   Deck (window)   installer app   future clients        <- clients, no policy
        \                |              |              /
         +---------------+--------------+-------------+
                     system bus: org.ersa.Foundation1                 <- the contract (one XML file)
                                  |
                         foundationd  (root, polkit-gated)            <- broker: never blocks
                                  | one worker process per job
                         foundationd-worker <kind>                    <- does the real work
                                  |
      libflatpak · systemd-logind (D-Bus) · sfdisk · bootctl · systemd-sysext · rpm
```

The rules this design follows:

- **One API, many clients.** The CLI contains no system logic. Anything it can do, a graphical
  client can do over D-Bus with the same authorization.
- **Prefer an interface to a command line.** D-Bus (logind for rebooting), a library (libflatpak
  for applications), or reading files directly (partition table, EFI variables, mountinfo, sysfs)
  come first. A command is run only where nothing else exists: `bootctl` to write the default boot
  entry, `sfdisk` to change a partition label, `systemd-sysext`/`systemd-confext` to merge,
  `rpm`/`rpm2cpio` to read packages, and `flatpak search`/`remote-info` (libflatpak has no search).
- **The broker never blocks.** It validates, authorizes with polkit, takes a lock and starts a
  worker. Anything slow runs in a separate process, so one stuck operation cannot freeze the service.
- **Honest state.** A feature that is not implemented is not in the contract. A result that was
  not verified says so (see [Verification status](#verification-status)).
- **Reversible, previewable, confirmed.** Destructive operations show a plan first. Overwriting a
  boot slot makes you type its name. The order of steps inside each operation is chosen so a failure
  at any point leaves the system bootable.

In text a person reads (command output, help, prompts, package descriptions) the product is called
**Ersa Compute Platform**. `ECP` is only for code: variables, labels, `IMAGE_ID=ecp`.

## Contents

1. [A tour of the command line](#a-tour-of-the-command-line)
2. [How a request travels](#how-a-request-travels)
3. [Boot slots](#boot-slots)
4. [Compatibility RPMs](#compatibility-rpms)
5. [Applications](#applications)
6. [Repository map](#repository-map)
7. [Running it on your machine](#running-it-on-your-machine)
8. [Testing](#testing)
9. [Adding a feature](#adding-a-feature)
10. [Where the numbers come from: the disk description](#where-the-numbers-come-from-the-disk-description)
11. [Packaging and the image](#packaging-and-the-image)
12. [API reference](#api-reference)
13. [Verification status](#verification-status)
14. [Troubleshooting](#troubleshooting)

## A tour of the command line

Run `foundation COMMAND --help` for any command. Everything that prints data has `--json`; anything
that changes the system asks first (`--yes` skips the question) and can be started without waiting
(`--no-wait`).

```
foundation status                         the system, boot slot, storage and services
foundation slot status                    which slot you are on, the boot assessment, every slot
foundation slot boot SLOT [--once]        choose the slot to boot (once, or from now on)
foundation deploy list                      disks and whether each can be installed to
foundation deploy install DISK [--dry-run]  erase a disk and install this system on it (typed confirmation)
foundation slot release SLOT              mark a standby slot empty so updates can use it
foundation reboot [--firmware] [--force]  restart (into the firmware setup with --firmware)
foundation apps list|search|info|install|remove|update|setup
foundation compat inspect|install|remove|list|revalidate
foundation ext list|merge|unmerge|refresh [--kind sysext|confext]
foundation config list|get|describe|set|reset
foundation devices status|show|link|unlink [--local]|checkin   link this computer to your Ersa ID account (docs/devices-and-telemetry.md)
foundation job list|show|cancel|logs
foundation base [FILTER]                  packages in the read-only base image
```

Releasing a slot, as it looks on a terminal (illustrative; the device names depend on the machine):

```
$ foundation slot release b

Release slot b
--------------
  Slot    b  (/dev/nvme0n1p3, 8 GiB, standby, version 0.1.0)
  Result  its kernel image is removed and its partitions get new names; updates can use it again

Release slot b? Type the slot name to confirm: b
› Releasing slot b
```

Ctrl-C while following a job asks the service to cancel it. Before a job's point of no return that
stops it cleanly; after it, the command says so and the job finishes in the background
(`foundation job show N`). Errors that need an administrator say how to get one; on a text-only
login with no polkit agent, run the command with `sudo`.

## How a request travels

Take `foundation slot release b --yes`:

1. **CLI** reads `Boot.GetSlots`, checks the arguments, shows the plan, asks, then calls
   `Boot.ReleaseSlot("b")`. Before the call it subscribes to *all* job signals, so a
   fast job's first steps are not lost.
2. **Broker** (`foundationd/service.py`) receives the call. The method table is built from
   `foundationd/api/*.py`; the contract check at start-up refuses to run if any method in
   `data/dbus/org.ersa.Foundation1.xml` has no handler or vice versa.
3. **Precheck**: cheap validation and lock availability (`Busy` if another job holds `slots`). A bad
   request fails here, so nobody is asked for a password for a call that cannot succeed.
4. **Polkit** is asked asynchronously (a prompt can wait for a person; the broker keeps serving).
   The caller is identified by its unique bus name, not a pid. If polkit cannot be reached the
   answer is *no*.
5. **Job**: the broker creates `/org/ersa/Foundation1/Job/N`, takes the locks, starts
   `foundationd-worker boot.release`, writes the request as one JSON line to its stdin, and replies
   with the job's path.
6. **Worker** (`workerlib.py`, `workers/boot.py`, `backends/slots.py`) does the work and writes JSON
   events to stdout: `step`, `progress`, `log`, `uncancellable`, and finally `result` or `error`.
7. **Broker** turns events into D-Bus: properties (`Step`, `Progress`, ...) and signals
   (`StepChanged`, `ProgressChanged`, `Message`, `Finished`). When the worker exits it releases the
   locks and writes a record to `/var/lib/foundation/jobs/` (the last 50 are kept and survive a
   restart; a job that was running when the daemon died is reported as interrupted).
8. **CLI** receives the signals, draws the progress bar, then prints the outcome.

Things worth knowing:

- **Queries** (`List*`, `Get*`, `Inspect`, `Search`) use the same workers but have no job object, no
  locks and a 60-second timeout; the result goes straight back to the caller.
- **Locks** are named: `slots`, `extensions` (shared by Compat and Extensions), `flatpak`. A
  conflicting request fails at once with `Busy`; nothing queues silently.
- **Cancellation** is SIGTERM to the worker. After `ctx.commit()` the worker ignores it and the job
  reports `Cancellable = false`. Libflatpak calls cannot be interrupted by a Python signal handler,
  so that worker cancels through a `Gio.Cancellable` instead.
- **Files are passed as file descriptors** (`Compat.Inspect(h)`), never as paths: the root service
  never opens a path chosen by an unprivileged caller. The broker copies the descriptor into a
  private staging directory (without blocking), hands the copy to the worker, and deletes it when
  the work ends.
- **Variants**: results are plain JSON converted by `variants.py` (dict -> `a{sv}`, list of strings
  -> `as`, list of dicts -> `aa{sv}`). D-Bus has no null, so absent facts are omitted: clients must
  treat every key as optional.
- **Idle exit**: the service exits after 60 seconds with no jobs, queries or pending
  authorizations, and D-Bus activation starts it again.

## Boot slots

A **slot** is a pair of GPT partitions on the disk that holds the running root: the root filesystem (label `ecp-root-a` or
`ecp-root-b`) and its dm-verity hash partition (`ecp-verity-a`/`-b`). The labels never change. What a slot holds is
named by its **root hash**: the root partition's UUID is the first half of the hash, the hash partition's the second half,
and the unified kernel image (UKI) `/EFI/Linux/ecp_<version>[+tries].efi` on the ESP whose command line says
`roothash=<that hash>` boots it. A slot whose UUID no kernel image names is empty. Everything is read directly from the
partition table, the ESP's files and the loader's EFI variables (`backends/slots.py`, `gpt.py`, `efi.py`, `verity.py`). The
running root is `/dev/mapper/root` (a device-mapper device), so the slot code follows it to its partitions through sysfs.

**Nothing edits a kernel image.** It is signed for Secure Boot, and its command line is the same on every machine. An update
writes both partitions of the standby slot, names them by the new root hash (`sfdisk --part-uuid`) and copies the signed
image as it came; until the last step no kernel image names the partitions, so a half-written slot cannot boot. There is no
`slot copy`: a copy would have the same root hash and so the same UUIDs.

**Release** removes a standby slot's kernel image and gives its partitions new random UUIDs, so updates can use it again; it
will not release the running slot, the installer medium's own root, or the only slot that can boot.

**Choosing what boots.** `slot boot SLOT` calls `bootctl set-default` (or `set-oneshot` with
`--once`) with the entry id *without* its boot counter (`ecp_0.2.0.efi`), so the choice survives
`systemd-bless-boot` renaming `ecp_0.2.0+3.efi` to `ecp_0.2.0.efi`. The job's result includes the
value the loader variable ended up with. A slot just updated is tried a few times (the `+3`
counter) and boot falls back to the previous entry if it does not start.

## Repositories and bundles

`foundation repo` and `foundation compat install PACKAGE...` give the immutable image what a package manager
would, without making the base writable: every package becomes part of a **bundle**, and a bundle is **one system
extension** overlaid on `/usr` and `/opt`.

```
foundation repo list                          # the repositories, whether each is on, how fresh its lists are
foundation repo refresh                       # download the signed package lists
foundation remote ssh on                       # SSH server, keys only (refuses if nobody could log in)
foundation remote key add ~/.ssh/id_ed25519.pub
foundation repo add NAME URL --key FILE.asc   # your own repository (shows the key fingerprint first)
foundation repo remove NAME                   # remove one you added
foundation repo search vlc                    # find packages in the enabled repositories
foundation repo info ffmpeg                   # the newest version in each repository

foundation compat install vlc gimp --into media   # packages (and what they need) into one bundle
foundation compat install @codecs                 # a ready-made bundle from the catalog
foundation compat remove media gimp               # take a package (and what only it needed) out
foundation compat remove media                    # or remove the whole bundle
foundation compat update                          # newest packages, for every bundle
foundation compat bundles | catalog | list
```

**How it works.** The repositories are described in zypp's `.repo` format (`/usr/lib/foundation/repos.d`, local
overrides in `/etc/foundation/repos.d`). foundationd reads their metadata with **libsolv** (the solver and metadata
reader libzypp and dnf use) through its Python bindings; there is no `zypper` and no libzypp on the system. To add
packages to a bundle it re-solves the whole bundle against the installed base plus the other bundles, downloads
what is missing, builds the new extension beside the old one, swaps it in and merges it. If the merge fails the
previous bundle comes back. Downloaded RPMs stay in `/var/lib/foundation/bundles/<name>.rpms`, so a rebuild fetches
only what is new. Solving the bundle as a whole means conflicts show up together and shared dependencies are
stored once; the other bundles count as installed, so nothing is duplicated, and a bundle that others use
libraries from cannot be removed.

**What is trusted.** Each repository names its signing key by file (`gpgkey=file:///usr/share/foundation/keys/...`);
keys are never fetched from the network. `repomd.xml` must carry a valid detached signature from that key, the
package list must match the checksum the signed `repomd.xml` lists, and every RPM must match its checksum and carry
a valid signature from the repository's key (checked with `rpmkeys` against a private keyring). Only https and file
URLs are accepted, sizes are capped, and a remote repository cannot switch the checks off. Packages are unpacked by
a strict reader (no scriptlets, nothing outside `/usr` and `/opt`, no path escapes) and **every file is labelled for
SELinux for the path it will have once merged**, from the policy's own `file_contexts`: an overlay shows the
extension's directories on top of the real ones, so unlabelled ones made `/usr` unreadable to confined services
(that is what stopped an early installer image from reaching the desktop).

**Shipped repositories.** `opensuse-oss` (on) and `packman-essentials` (off). Packman is a third-party community
repository with the full FFmpeg, x264, x265 and GStreamer codec plugins that openSUSE's own build leaves out. It
stays off until something asks for it; installing `@codecs` shows what it is, says that some codecs are
patent-encumbered in some countries, and asks before turning it on. The fingerprints of the pinned keys are:
openSUSE Project Signing Key `AD48 5664 E901 B867 051A B15F 35A2 F86E 29B7 00A4`, PackMan Project
`F887 5B88 0D51 8B6B 8C53 0D13 45A1 D067 1ABD 1AFB`. They were downloaded from the projects' servers, over
https, and match across two mirrors; compare them with the projects' own pages before relying on them.

**The catalog** (`/usr/lib/foundation/catalog.d/*.json`) lists ready-made bundles: a name, a description, a notice,
the repositories it needs and its packages. A package can say `"repo": "..."` (only from that repository) and
`"when_installed": true` (only if the base has it, which replaces a library the base ships only where there is
one). `codecs` replaces the base's limited FFmpeg libraries with Packman's full builds and adds the encumbered
codec plugins. Flatpak applications bring their own codecs and do not need it.

**Tested.** The repository layer (signed metadata, tampering, wrong key, checksum mismatch, unsafe locations, size
limits, signature checks) and the bundle builder (build, add, remove, rollback, update, dependents, catalog,
labelling) have unit tests with real signatures and real small RPMs. The solver, the downloads and the signature
verification were run against the live openSUSE and Packman repositories in a Tumbleweed container, including a
base with openSUSE's limited FFmpeg installed, where the solver correctly chose Packman's replacements
(`scripts/test-bundles-container`). The real `codecs` entry built there in 87 s from 29 packages (265 files) on a base with GStreamer and openSUSE's limited FFmpeg: Packman's `libavcodec62` with the H.264 decoder, the x264/x265/de265/faac GStreamer plugins, the FFmpeg 9 family skipped (`when_installed`, the base has none). **Not tested:** a bundle merged on a booted image under enforcing SELinux
(the labelling code is tested, the result on a running system is not), and the updates of a bundle after the base
image itself has been updated (`compat revalidate` rechecks bundles like other extensions).

## Compatibility RPMs

`foundation compat install foo.rpm` runs a legacy or third-party RPM without touching the immutable
base. The payload is unpacked into `/var/lib/extensions/<name>`, an `extension-release` file is
written (`ID=` from the base's `os-release`, plus `VERSION_ID`/`SYSEXT_LEVEL` if the base has them and
`ARCHITECTURE=` for architecture-specific packages), and `systemd-sysext refresh` overlays it on
`/usr` and `/opt`.

What is checked before installing (`Compat.Inspect`, shown by `compat inspect`):

- every requirement is looked up in the base's RPM database **by name**; version constraints are
  not compared. **Rich dependencies** such as `(libcurl.so.4()(64bit) or libgtk-3.so.0()(64bit))` are
  evaluated (`and`, `or`, `if`, `unless`, `with`, `without`, nesting), and one that cannot be parsed is
  reported rather than assumed satisfied (checked against Google Chrome's real requirement lines);
- every ELF file's `DT_NEEDED` libraries must be in the linker cache or inside the package
  (`backends/elf.py` reads them without tools). Libraries are classified by what loads them: those
  a **program** in the package links against, directly or through other libraries of the package, are
  *required*; libraries nothing links against (plugins loaded on demand, such as Chrome's optional Qt
  theme shims) are *optional*: a missing one is a note, not a problem. A package with no program in it
  treats all its libraries as required;
- files that would replace files of the base are reported as conflicts.

**Problems stop an install** (unless forced): missing requirements or required libraries, conflicts, a
wrong architecture. **Notes do not**: optional libraries that are missing, files outside `/usr` and
`/opt` (these are never installed: `/bin`, `/sbin`, `/lib`, `/lib64` are mapped into `/usr`, anything
else such as `/etc/cron.daily/...` is dropped and listed), and scriptlets (which are not run).

Scriptlets are never run. The payload is read by a strict parser of our own (`backends/cpio.py`),
not by `cpio`: it rejects `..`, absolute escapes, and writes through symlinks, so a crafted RPM
cannot write outside its directory. A failed merge removes the extension again and restores the
previous overlay. After a system update, `compat revalidate` rechecks every extension and *disables*
(moves aside, never deletes) those that no longer fit; they come back when they fit again.

Limits to know about: the extension's files carry whatever SELinux labels the filesystem gives them
(not tested with the enforcing policy); kernel modules built for another kernel do not work; an
extension cannot change files that already exist in `/etc`: its own `/etc` files are only copied in where nothing exists yet.

## Provisioning

`system.provisioned` is Android's `DEVICE_PROVISIONED`: false until first-boot setup finishes, then
true, one way. It is machine **state** (`/var/lib/foundation/state.json`), not a setting, and latching
also creates the marker `/var/lib/foundation/provisioned` for `ConditionPathExists=` in units.
Two ways to latch it:

- **Evidence** (`Manager.CheckProvisioning`, no authorization): the service looks for
  `~/.config/gnome-initial-setup-done` of an administrator (a `wheel` member, UID 1000 or above, a
  regular file owned by that user). The user path unit `foundation-provisioning.path` watches for that file in the
  new account's session and starts `foundation-provisioning.service` when it appears (Initial Setup
  writes it during the account's first session, so a one-time check at login would be too early); it
  is skipped once the marker exists. Nothing polls.
- **Explicit** (`Manager.CompleteProvisioning`, polkit `provision`): for a front end that is not
  GNOME Initial Setup (a custom setup app, an MDM enrolment agent). A second call fails with
  `AlreadyProvisioned`.

`foundation status` shows it. Design and the MDM/first-boot front-end discussion are in
[docs/provisioning.md](https://github.com/Ersa-ECPX/ecp-mkosi/blob/main/docs/provisioning.md).

## Applications

System-wide Flatpaks, stored in `/var/lib/flatpak`. Listing, installing, removing, updating and adding
the Flathub remote use **libflatpak** through GObject introspection (`backends/flatpak.py`), which
gives structured errors and real progress; `Search` and `GetInfo` run the `flatpak` command, because
the library has no search. Applications install from the `stable` branch of Flathub for the system's
architecture. Application data under `~/.var/app` is kept when an application is removed.

## Repository map

```
foundation/
  foundation/              the command line (a client; no system logic)
    cli.py                 commands, previews, job following, error hints
    client.py              the D-Bus client: calls, jobs, signal replay, file descriptors
    ui.py i18n.py          terminal output (colour, tables, progress, confirmations); gettext
    identity.py            Ersa ID: OpenID Connect client (discovery, device flow, refresh, sign-out); stdlib only
    devices.py             the person's side of linking a computer (challenge, registration, unlink)
    fetch.py gbackend.py recovery.py   downloads (https rule), the GObject helpers, the recovery client
  foundationd/             the service
    service.py             D-Bus objects, dispatch, authorization, jobs, staging, idle exit
    jobs.py workerlib.py   jobs, locks, worker processes, persistence; the worker protocol and runtime
    auth.py                polkit (async, fail closed) and test authorizers
    config.py schema.py state.py     layered settings with a schema; machine state
    paths.py variants.py errors.py   where things are (injectable for tests); errors that reach D-Bus by name
    api/                   one module per interface: validate, authorize, start a worker
    workers/               one module per job kind: thin wrappers around backends
    backends/              the real work, with injected paths and runners so tests can fake them
      slots.py gpt.py verity.py efi.py splash.py         boot slots, partition table, dm-verity naming, EFI variables
      updates.py feed.py ota.py                           system updates: archive checks, slot writes, the feed
      deploy.py layout.py preseed.py encryption.py        install on a disk; the disk description; unattended installs; LUKS
      flatpak.py                                          applications (libflatpak)
      compat.py bundles.py repos.py extensions.py         RPM bundles as system extensions, repositories
      cpio.py elf.py richdeps.py scriptlets.py sellabel.py postmerge.py   what compat reads and generates
      devices.py                                          the device key, the link, the signed check-in, the host name
      provisioning.py remote.py osinfo.py runner.py       first-boot state, SSH, os-release, the command runner
  foundation_deck/         Deck: app.py, pages.py (one class per page), model.py (data and decisions, no GTK), tasks.py, icons.py
  foundation_installer/    the installer: app.py (GTK), model.py (decisions)
  data/
    dbus/                  org.ersa.Foundation1.xml (THE CONTRACT), bus policy, activation file
    polkit/                the polkit actions
    systemd/ systemd-user/ foundationd.service, the update and bundle units; user units (sign-in offer, provisioning, update notice)
    libexec/               launchers and helpers: foundationd, foundationd-worker, foundation-autoupdate, foundation-devices-online, ...
    networkmanager/        90-foundation-devices: starts a check-in when the network comes up
    config/schema.d/       settings schema
    keys/                  the trusted image-update and repository keys
    repos.d/ catalog.d/ post-merge.d/ live/ applications/ icons/ po/
  tests/                   see Testing
  bin/foundation           the launcher installed as /usr/bin/foundation
```

## Running it on your machine

You need Python 3.9+, PyGObject (`python3-gobject`), `dbus-daemon`, and for the boot tests `sfdisk`
(util-linux). Nothing below touches your real system bus, disks or boot configuration.

```sh
cd foundation
# 1. a private bus and a daemon with a stub authorizer, scratch directories, a scripted worker
eval "$(dbus-launch --sh-syntax)"
mkdir -p /tmp/fd/{conf,state}
PYTHONPATH=. python3 -m foundationd --bus session --authorizer allow --idle-timeout 0 \
    --worker-command "python3 tests/scripted_worker.py" \
    --xml-path data/dbus/org.ersa.Foundation1.xml --schema-path data/config/schema.d \
    --conf-path /tmp/fd/conf --state-path /tmp/fd/state -v &
# 2. the real CLI against it (--bus session is a hidden development option)
PYTHONPATH=. python3 -m foundation --bus session ext merge --yes
PYTHONPATH=. python3 -m foundation --bus session job list
busctl --user introspect org.ersa.Foundation1 /org/ersa/Foundation1
```

`--authorizer allow|deny` and every `--*-path` option exist only with `--bus session`; the daemon
refuses them on the system bus. Replace `--worker-command` with the default to run the real
workers, and point `--efivars-path`, `--mountinfo-path`, `--sysfs-path`, `--dev-path`, `--esp-path`
and `--root-path` at a fake system (see `tests/support.py`) to try the slot code without a disk.

## Testing

```sh
cd foundation && python3 -m unittest discover -s tests          # about 2.5 minutes, 860+ tests, 80 skipped without a display or tools
python3 -m unittest discover -s tests -p 'test_deploy.py'       # one file (tests import each other: always use discover)
```

Run it from `foundation/` with `tests/` as the start directory (the files import `support`). The suite needs no root, no real disk and
no real system bus.

| Area | Files | What they prove |
| --- | --- | --- |
| The service | `test_foundationd_config`, `_bus`, `_jobs`, `_boot`, `test_auth` | schema and layered settings; the contract on a real private bus; polkit allow, deny, fail and missing against a fake polkitd; steps, progress, failure, crash, cancellation, the point of no return, locks, persistence |
| Boot and slots | `test_backends`, `test_verity`, `test_trial_boot`, `test_splash` | GPT parsing against `sfdisk` images, the PE edit, dm-verity naming, the boot-assessment files, the splash |
| Updates | `test_updates`, `test_update_signing`, `test_update_download`, `test_feed`, `test_autoupdate` | the archive checks, slot writes and next boot; only a good signature by a currently valid key counts; which addresses are accepted; the feed |
| Install | `test_deploy`, `test_deploy_firmware`, `test_preseed`, `test_installer`, `test_data_link` | the plan, the writes, the firmware entry, unattended installs, the installer window, finding the data volume |
| Software | `test_apps`, `test_apps_remotes`, `test_compat`, `test_bundles`, `test_repos`, `test_richdeps`, `test_scriptlets`, `test_sellabel`, `test_postmerge`, `test_default_apps` | Flatpak against a fake library; real RPMs through inspect, install, rollback and remove; repositories and signatures |
| Identity | `test_identity`, `test_devices`, `test_devices_client`, `test_devices_online`, `test_provisioning`, `test_remote` | the OpenID Connect client against a fake provider; the device key, link, signed check-in and host name; the network hook; first-boot state; SSH |
| Clients | `test_cli`, `test_cli_signatures`, `test_foundation`, `test_deck`, `test_i18n` | the real CLI as a process; every D-Bus call matches the contract's signature; Deck's decisions without a display; translations |
| Repository | `test_security_dir`, `test_wiki` | the key-directory script; the documentation generator |

How the fakes work: `tests/support.py` builds a **real** GPT disk image with `sfdisk`, a fake `/sys`, `mountinfo`, EFI variable
directory and ESP, and a `SliceFile` that stands in for a partition device. It also points `FOUNDATION_DISK` at `tests/disk.json`, the
generic PC's disk description. `tests/scripted_worker.py` replaces chosen worker kinds with scripted behaviour (sleep, crash, commit,
fail) so the job machinery is tested through the real API. `fake_polkit.py`, `fake_logind.py` and `fake_bootctl.py` stand in for those
services. Tests needing a tool that is absent (`sfdisk`, `rpm`, `systemd-creds`, a display) skip rather than fail. A test that touches a real
TPM runs only with `ECP_TEST_REAL_TPM=1`.

**Never point a test at a real disk.** Nothing in the suite does.

## Adding a feature

Worked example: a hypothetical `Boot.Ping` job. Follow the same order for anything.

1. **Contract first.** Add the method to `data/dbus/org.ersa.Foundation1.xml` with a comment saying
   what it does, what it returns and which authorization it needs. Changes inside `Foundation1` are
   additive only.
2. **Polkit.** If it changes anything, add or reuse an action in `data/polkit/` and decide its
   defaults (`auth_admin_keep` normally; `auth_admin` for something destructive).
3. **API handler** in `foundationd/api/<interface>.py`: validate arguments with
   `api/validate.py`, then return `service.start_job(kind, args, locks)` for a change or
   `service.query(call, kind, args, reply_dict | reply_list)` for a read. Register it in the
   module's `register()` as `Method(handler, action, precheck)`. Start the service: if the XML and
   the handlers disagree, it refuses to start and says which methods.
4. **Worker** in `foundationd/workers/<name>.py`:

   ```python
   @worker("boot.ping")
   def ping(ctx):
       ctx.step("ping", "Pinging")          # shown to the user
       ctx.progress(0.5)                    # 0.0 to 1.0
       ctx.commit()                         # only before an irreversible step
       return {"pong": True}                # JSON; becomes the job's Result
   ```

   Raise a `FoundationError` subclass (`NotFound`, `InvalidArgument`, `Unavailable`, `Failed`, ...)
   for an expected failure; its name reaches the caller as `org.ersa.Foundation1.Error.<Name>`.
5. **Backend** in `foundationd/backends/`: the real logic, taking paths from `ctx.paths` and any
   command runner as a parameter, so a test can fake both. Order the steps so that a failure at any
   point is safe, and put the point of no return as late as possible.
6. **CLI** in `foundation/cli.py`: a handler that previews, confirms with `sure()`, and calls
   `run_job(...)`; add it to `build_parser()`. User-facing words say "Ersa Compute Platform".
7. **Tests**: the backend against a fake system, the whole path through `scripted_worker.py` or the
   real worker on a fake system, and the CLI.
8. **Packaging**: new files under existing directories are picked up by the spec's globs; a new
   directory needs a line in `foundation.spec` (in the `packages` repository, `foundation/foundation.spec`).

## Where the numbers come from: the disk description

`foundationd/backends/layout.py` does not hold partition sizes. The image build writes
`/usr/share/foundation/disk.json` (`esp`, `recovery`, `root`, `verity`, `data_min` in bytes, and `slots`) from the device's
`device.toml` (`[storage.gpt]` in `ecp-mkosi`), the same numbers it makes the image's own disk from, so an installer and an image cannot
disagree. `layout.ESP`, `ROOT_SLOT` and the others are read from that file the first time they are used; `FOUNDATION_DISK` names another
file (the tests use `tests/disk.json`). A missing or unreadable file raises `layout.LayoutUnknown`, naming the path. Labels
(`ECP-ESP`, `ecp-root-a`, ...) stay in `layout.py`: slots are found by them. A change to a size is a change to `device.toml`, never here.

## Packaging and the image

This repository is the source of the RPMs `foundation` (the CLI), `foundationd` (the service) and
`foundation-installer`. The spec lives in the `packages` repository (`foundation/foundation.spec`);
its `Source0` is the GitHub archive of a version tag (`v<Version>`) of this repository, so a release
needs the tag `v<Version>` here before the RPMs can be built. The spec's `%check` runs this test suite.
The image repository (`ecp-mkosi`) installs the RPMs from `mkosi.packages/`.

Some tests read files from other repositories: the boot-assessment units under `software/boot/uefi/mkosi.extra`, the kernel command
lines in `devices/*/device.toml`, `tools/keys/security-dir`, `tools/release/make-update-archive` and `docs/` (all in `ecp-mkosi`, which is the parent
directory when this repository is checked out as `ecp-mkosi/foundation/`), and the boot splash sources (in `packages`). They are skipped
when those files are not there. `ecp-mkosi` also tests that `tests/disk.json` equals what the generic PC's `device.toml` renders, so a
change to the disk sizes is caught there.

`foundationd.service` is a `Type=dbus` unit with `StateDirectory=foundation` and
`ConfigurationDirectory=foundation`. It deliberately uses **no mount-namespace sandboxing**
(`ProtectSystem=`, `PrivateTmp=`, `ReadWritePaths=`, ...): workers merge system extensions (an overlay
mounted on `/usr`), write the boot slots and ESP, and install Flatpaks, and an overlay mounted
inside a private namespace would be invisible to the rest of the system. For the same reason it
does not set `NoNewPrivileges=` (Flatpak runs bubblewrap) and allows the network. Stronger
isolation is planned as one transient systemd unit per worker kind.

Runtime dependencies are in the spec: `python3-gobject`, `polkit`, `dbus-1`, `rpm`, `util-linux`
(`sfdisk`), and recommended `systemd-boot` (`bootctl`), `flatpak`, `typelib-1_0-Flatpak-1_0`.

## API reference

Full detail, with field lists, is in `data/dbus/org.ersa.Foundation1.xml` (the contract; `Foundation1` changes only additively).
`GetXxx`, `List`, `Search`, `Status` style reads need no authorization; the rest ask polkit. Methods that change the system start a job.

| Interface | Reads | Changes | Polkit action | Lock |
| --- | --- | --- | --- | --- |
| `Manager` | `GetStatus`, `GetSystemInfo`, `GetEncryptionStatus`, `ListBasePackages`, `ListJobs`, `CheckProvisioning` | `CompleteProvisioning` (one-way latch) | `provision` | |
| `Job` | properties, `Logs` | `Cancel` | `jobs` | |
| `Config` | `Get`, `List`, `Describe` | `Set`, `Reset` | `config` | |
| `Boot` | `GetBootState`, `GetSlots`, `GetSplash` | `SetDefaultSlot`, `SetNextBoot`, `Reboot`, `RebootToFirmware` | `boot` | `slots` for the slot changes |
| | | `ReleaseSlot` (always asks) | `slots` | `slots` |
| | | `SetSplash` | `splash` (no prompt in an active session) | |
| `Updates` | `Check`, `Available`, `Pending` | `Install`, `InstallLatest`, `Restart` | `updates` | `slots`, `extensions`, `repos` |
| `Deploy` | `ListDisks`, `PlanDeploy`, `CheckPreseed` | `Deploy`, `DeployPreseeded`, `DeployEncrypted` | `deploy` (always asks) | `disk` |
| `Apps` | `ListInstalled`, `Search`, `GetInfo`, `ListRemotes`, `InspectRemote` | `SetupRemote`, `Install`, `InstallFrom`, `Remove`, `Update` | `apps` | `flatpak` |
| | | `AddRemote`, `SetRemoteEnabled`, `RemoveRemote` | `apps-sources` | `flatpak` |
| `Compat` | `Inspect`, `List`, `ListBundles`, `ListCatalog` | `Install`, `Remove`, `Revalidate`, `InstallPackages`, `InstallCatalog`, `RemovePackages`, `UpdateBundles`, `RefreshBundles` | `compat` | `extensions` |
| `Extensions` | `List` | `Merge`, `Unmerge`, `Refresh` | `extensions` | `extensions` |
| `Repos` | `InspectKey`, `List`, `Search`, `Info` | `Add`, `Remove`, `SetEnabled`, `Refresh` | `repos` | `repos` |
| `Remote` | `GetStatus`, `ListKeys` | `SetSsh`, `AddKey`, `RemoveKey` | `remote` | `remote` |
| `Features` | `List`, `Get` | | `features` | |
| `Devices` | `Status`, `Report`, `CheckinIfDue`, `CheckinOnline` | `PrepareLink`, `SignLink`, `CompleteLink`, `Unlink`, `CheckinNow` | `devices` | |

Errors are `org.ersa.Foundation1.Error.*`: `NotAuthorized`, `InvalidArgument`, `UnknownKey`, `ReadOnly`, `Busy`, `NotFound`,
`NotCancellable`, `Unavailable`, `AlreadyProvisioned`, `Failed`. A worker raises a subclass of `FoundationError` and its name reaches the
caller.

Settings (`Config`) are described by `data/config/schema.d/` and layered: image defaults, then `/etc/foundation/foundation.conf.d/*.conf`;
the API writes only `90-api.conf`. Keys today: `ota.url`, `ota.ring` (selects the feed: `<ota.url>/<ota.ring>/latest/<arch>`), `ota.auto_check`,
`ota.auto_update`, `system.developer_mode`, `apps.default_apps`, `identity.*` and `devices.*` (see `docs/features/identity.md` and
`docs/features/devices.md` in `ecp-mkosi`). `foundation config describe KEY` prints meaning, type and default.

## Verification status

Updated 2026-12-04. Read this before trusting any of it on hardware.

**Run and passing.** The full suite, 863 tests (80 skipped where a display or a tool is missing), on the development host (Python 3.14).
The RPM build also runs it in `%check`. Earlier runs (2026-11-05, openSUSE Tumbleweed in a container) exercised the installed RPMs on a
real system bus with a real `polkitd`, driven by the real CLI: a setting changed by root and refused for `nobody`, `apps list` through real
libflatpak, `compat inspect` of real packages, and clear errors for `reboot` without logind and slot commands on a non-partition root. Parts
are checked against independent tools: the GPT reader against `sfdisk` images, the edited kernel command line read back by `objcopy`, the
ELF reader against `readelf`, the safe unpacker against `rpm -qlp`.

**Run in QEMU/OVMF on booted images** (see `ecp-mkosi` `docs/architecture.md`): install from the installer medium, the update into the
spare slot with blessing, manual rollback and fallback after a broken update, dm-verity refusal of a changed block, Secure Boot enrolment
and refusal. None of it is on real PC hardware.

**Not tested:** D-Bus activation by `dbus-broker` on a booted image for every interface; SELinux with the enforcing policy for the service,
its workers and compat extensions (the bundle merge in particular); `systemd-sysext` merging in a real image; Flatpak installs against the
real Flathub; the polkit prompt in a GNOME session; the TPM paths on real hardware beyond the opt-in round-trip test; Ersa ID and Devices
against the real account service; 4096-byte-sector disks; aarch64 (the Redmi 5 runs the image but `foundation` slots, updates and deploy
do not apply to it: it has one slot and is flashed).

**Not implemented:** delta updates, a recovery system (so no `RebootToRecovery`), per-worker sandboxes, per-device rollout,
diagnostics, a keyring for the Ersa ID session.

## Troubleshooting

| Symptom | Likely cause and what to do |
| --- | --- |
| `the Ersa Compute Platform management service (foundationd) is not available` | not installed or crashed: `systemctl status foundationd`, `journalctl -u foundationd` |
| `NotAuthorized` | an administrator is required: approve the prompt in a graphical session, or use `sudo foundation ...` on a text login (there is no polkit text agent) |
| `Busy` | another job holds the lock: `foundation job list`, wait for it or `foundation job cancel N` |
| `Unavailable` on slot commands | not booted through UEFI, or the root is not on a GPT partition (a live ISO, a container) |
| a job failed | `foundation job show N` prints the error and the job's log |
| need the raw API | `busctl introspect org.ersa.Foundation1 /org/ersa/Foundation1`, `busctl call ...` |
