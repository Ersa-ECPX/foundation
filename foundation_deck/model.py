"""Text and small decisions for Deck, kept apart from GTK so they can be tested without a display."""

import os
import re
import time
from foundation.i18n import Domain

from . import providers

_ = Domain("ersa-deck")

PRODUCT = "Ersa Compute Platform"
ARCHIVE_SUFFIXES = (".tar.zst", ".tar", ".zst")


def slot_title(slot):
    return _("Slot {name}").format(name=str(slot["name"]).upper())


def slot_subtitle(slot):
    """One line under a slot's name: what it holds and what it does."""
    if slot.get("live"):
        return _("The installer medium's own system")
    parts = [_("Version {version}").format(version=slot["version"]) if slot.get("version") else _("Empty")]
    if slot.get("running"):
        parts.append(_("running now"))
    if slot.get("default"):
        parts.append(_("starts by default"))
    if slot.get("bootable") and not slot.get("running") and slot.get("tries_left", -1) >= 0:
        parts.append(_.ngettext("{count} start attempt left", "{count} start attempts left", slot["tries_left"]).format(count=slot["tries_left"]))
    return " · ".join(parts)


def running_title(state):
    version = state.get("running_version") or ""
    return _("Version {version}").format(version=version) if version else _("Version unknown")


def running_subtitle(state):
    if state.get("slots") is False and not state.get("efi", True):   # slots cannot exist without UEFI boot
        return _("This device has one system image and no update slots")
    slot = state.get("running_slot") or ""
    return _("Running from slot {slot}").format(slot=slot.upper()) if slot else _("The running slot is unknown")


def assessment(state):
    """(style, text) for the boot assessment: style is good, pending or unknown."""
    kind = state.get("assessment", "unknown")
    if kind == "good":
        return "good", _("This start was confirmed good")
    if kind == "pending":
        return "pending", _("Waiting to be confirmed ({count} attempts left)").format(count=state.get("tries_left", 0))
    return "unknown", _("Not checked")


def pending_text(update):
    """The banner text when an installed update waits for a restart, or ''."""
    if not update:
        return ""
    version = update.get("version") or ""
    return _("Version {version} is installed. Restart to start using it.").format(version=version) if version else _("An update is installed. Restart to start using it.")


def classify_source(path):
    """('file', None) for an update archive that exists, else ('', why not)."""
    path = (path or "").strip()
    if not path:
        return "", _("Choose a file.")
    if not os.path.isfile(path):
        return "", _("That file does not exist.")
    if not path.endswith(ARCHIVE_SUFFIXES):
        return "", _("That does not look like an update archive (.tar.zst).")
    return "file", None


ADDRESS = re.compile(r"\s*\(?https?://[^\s)]*[^\s).,:;]\)?")


def without_addresses(message):
    """The message with web addresses taken out (the command line and the journal keep them; a window does not show them)."""
    return re.sub(r"\s+([:.,])", r"\1", ADDRESS.sub("", message)).strip()


def error_text(name, message):
    """What to tell the person when a call failed."""
    if name == "NotAuthorized":
        return _("The administrator's password was not given, so nothing was changed.")
    if name == "Busy":
        return _("Another change is in progress. Try again when it has finished.")
    if "FileNotFoundError" in (message or ""):
        return _("This is not available on this system.")
    return without_addresses(message or "") or _("That did not work.")


def size_text(size):
    if not size:
        return ""
    return _("{size:.1f} GB").format(size=size / 1024 ** 3) if size >= 1024 ** 3 else _("{size:.0f} MB").format(size=size / 1024 ** 2)


def failed_update(slots):
    """The version of an update that was tried and did not start (its tries are used up and it is not running), or ''.
    The system then started the other slot again: this is what the person is told after a rollback."""
    for slot in slots:
        if (not slot.get("running") and not slot.get("live") and slot.get("version") and slot.get("entry")
                and slot.get("tries_left", -1) == 0):
            return slot["version"]
    return ""


def rollback_text(version):
    return (_("Version {version} did not start, so the previous system was started instead. ").format(version=version) +
            _("The failed version stays in its slot until the next update replaces it."))


# The sidebar, in the order a person looks for things: (heading, [(page id, title, icon)]). The first group has no heading. Ersa ID is the
# account card at the top (it shows the person's name and picture, not "Ersa ID"); the Developer group appears only while developer mode is on.
SECTIONS = (
    (None, (("ersaid", "Ersa ID", "avatar-default-symbolic"),
            ("overview", _("Overview"), "computer-symbolic"))),
    (_("Software"), (("updates", _("Updates"), "system-software-update-symbolic"),
                  ("bundles", _("Bundles"), "extension-symbolic"),
                  ("repositories", _("Repos"), "folder-remote-symbolic"))),
    (_("System"), (("slots", _("Boot Slots"), "drive-harddisk-symbolic"),
                ("encryption", _("Encryption"), "channel-secure-symbolic"),
                ("advanced", _("Advanced"), "preferences-other-symbolic"))),
    (_("History"), (("activity", _("Activity"), "document-open-recent-symbolic"),)),
    (_("Developer"), (("developer", _("Developer Options"), "applications-engineering-symbolic"),)),
)
DEVELOPER_PAGES = frozenset({"developer"})          # shown only while developer mode is on
SEARCH_TERMS = {
    "overview": "overview about version system status machine developer build license website foundation deck", "updates": "update upgrade install check restart automatic",
    "bundles": "bundles extensions sysext rpm codecs software add install",
    "repositories": "repos repositories sources packman signing key find package search application sources flatpak remotes flathub apps store base packages rpm list installed",
    "slots": "boot slots rollback restart start a b default",
    "encryption": "encryption encrypted disk luks tpm recovery key passphrase unlock secure protect data",
    "advanced": "advanced remote access ssh login keys password network",
    "ersaid": "ersa id account sign in sign out profile name email photo picture login identity oidc",
    "activity": "activity history jobs log tasks",
    "developer": "developer options mode ring channel account address url devices default apps identity",
}


def page_matches(name, title, query):
    query = (query or "").strip().lower()
    return not query or all(word in f"{title} {SEARCH_TERMS.get(name, '')}".lower() for word in query.split())



PAGE_BLURBS = {
    "updates": _("Check to see whether an update is available."),
    "ersaid": _("Your Ersa ID account on this computer."),
    "bundles": _("System-level software such as codecs and tools."),
    "repositories": _("Where software comes from, and what the system image contains."),
    "slots": _("The two system copies, so an update can fall back."),
    "encryption": _("Whether your files are protected if someone takes the disk."),
    "advanced": _("Remote access and other settings for experienced users."),
    "activity": _("What the system did, and how it went."),
    "developer": _("For building and fixing the system. These options are off unless you turn them on."),
}

# Pages that installed packages provide (providers.py) join the section their manifest names, or System.
PROVIDERS = providers.installed(taken={name for _heading, group in SECTIONS for name, _t, _i in group})


def _with_providers(sections):
    sections = [(heading, list(group)) for heading, group in sections]
    by_heading = {heading: group for heading, group in sections}
    for name, manifest in PROVIDERS.items():
        headings = {"Software": _("Software"), "System": _("System")}
        group = by_heading[headings.get(manifest.get("section"), _("System"))]
        group.append((name, manifest["title"], manifest.get("icon") or "application-x-addon-symbolic"))
        SEARCH_TERMS[name] = f"{manifest['title']} {manifest.get('search', '')}".lower()
        PAGE_BLURBS[name] = manifest.get("description", "")
    return tuple((heading, tuple(group)) for heading, group in sections)


SECTIONS = _with_providers(SECTIONS)
PAGES = tuple(page for _heading, pages in SECTIONS for page in pages)


def slot_actions(slot):
    """Which buttons a slot row gets: a list of 'once' and 'default'. Only a standby slot that can boot is offered."""
    if slot.get("live") or slot.get("running") or not slot.get("bootable"):
        return []
    return ["once"] if slot.get("default") else ["once", "default"]


def slot_can_release(slot):
    """A standby slot that holds something can be emptied; the running slot and the installer medium's never."""
    return not (slot.get("live") or slot.get("running")) and bool(slot.get("version"))


def slot_action_text(action):
    return {"once": _("Start Once"), "default": _("Always Start")}[action]


def slot_confirm(slot, action):
    """(heading, body) to confirm a change of boot choice."""
    name = slot_title(slot)
    if action == "once":
        return (_("Start {name} once?").format(name=name),
                _("The next restart starts that system. The one after goes back to the usual choice."))
    return (_("Always start {name}?").format(name=name),
            _("Every restart starts that system until you choose another. A failed start is not rolled back automatically."))


def bundle_title(bundle):
    return bundle.get("name", "")


def bundle_subtitle(bundle):
    """One line: how many packages and whether it matches the running system."""
    count = len(bundle.get("packages", []))
    parts = [_.ngettext("{count} package", "{count} packages", count).format(count=count)]
    state = bundle.get("state", "")
    if not bundle.get("enabled", True):
        parts.append(_("turned off"))
    elif state and state not in ("ready", "merged", "ok"):
        parts.append(state.replace("_", " "))
    return " · ".join(parts)


def extension_subtitle(extension):
    parts = [f"{extension.get('version', '')}".strip() or _("version unknown")]
    if not extension.get("enabled", True):
        problems = extension.get("problems", [])
        parts.append(_("turned off") + (f": {problems[0]}" if problems else ""))
    return " · ".join(parts)


def catalog_notice(entry):
    """What to confirm before installing a catalog entry, or ''."""
    lines = []
    if entry.get("notice"):
        lines.append(entry["notice"])
    needs = entry.get("needs_enabling", [])
    if needs:
        lines.append(_("This turns on the package source: {sources}.").format(sources=", ".join(needs)))
    return "\n\n".join(lines)


def update_status(available, pending):
    """(style, text) for the Updates page header."""
    if pending:
        return "available", pending_text(pending)
    if available and available.get("available"):
        size = size_text(available.get("size", 0))
        return "available", _("Version {version} is available").format(version=available["version"]) + (f" ({size})" if size else "")
    return "", _("Check to see whether an update is available.")


def installing_title(version=""):
    """The line under the Updates headline while an update is being installed."""
    return _("Installing version {version}").format(version=version) if version else _("Installing the update")


def percent_text(fraction):
    """\"42%\" for a fraction of 0 to 1; empty while the progress is not known yet (a negative fraction)."""
    return "" if fraction is None or fraction < 0 else f"{int(max(0.0, min(1.0, fraction)) * 100)}%"


def ease_milliseconds(distance):
    """How long the bar takes to cover `distance` (a fraction of the whole): a hair for a small step, at most a second."""
    return int(180 + 820 * max(0.0, min(1.0, distance)) ** 0.5)


INSTALL_KINDS = ("updates.install", "updates.install_latest")


def seen_text(epoch, now):
    """\"just now\", \"5 min ago\", \"3 h ago\" or a date, for when a computer last reported."""
    if not epoch:
        return _("never reported")
    seconds = max(0, int(now - epoch))
    if seconds < 90:
        return _("just now")
    if seconds < 3600:
        return _("{n} min ago").format(n=seconds // 60)
    if seconds < 86400:
        return _("{n} h ago").format(n=seconds // 3600)
    return time.strftime("%Y-%m-%d", time.localtime(epoch))


def device_rows(devices, this_id, now):
    """The \"Your devices\" list: this computer first, then the others by when they last reported. Each is a dict with title, subtitle
    and `this` (whether it is this computer)."""
    rows = []
    for device in devices:
        report = device.get("report") or {}
        parts = []
        if report.get("version"):
            parts.append(_("Version {version}").format(version=report["version"]))
        if report.get("boot_ok") is False:
            parts.append(_("Needed a fallback"))
        elif report.get("update_state") == "failed":
            parts.append(_("Update failed"))
        parts.append(seen_text(device.get("last_seen_at"), now))
        rows.append({"id": device["id"], "title": device["name"], "subtitle": " \u00b7 ".join(parts), "this": device["id"] == this_id,
                     "seen": device.get("last_seen_at") or 0})
    rows.sort(key=lambda r: (not r["this"], -r["seen"]))
    return rows


def device_view(status, signed_in):
    """The \"This computer\" rows on the Ersa ID page, from Devices.Status. `action` is what the button does (link, unlink or none)."""
    kept = {"tpm": _("The device key is sealed to this computer's security chip."),
            "file": _("The device key is kept in a file only the system can read."), "": ""}.get(status.get("key_protection", ""), "")
    if status.get("linked"):
        off = "" if status.get("enabled", True) else _("Reporting is turned off.")
        problem = status.get("last_error", "")
        return {"state": "linked", "title": _("Linked to your account"), "action": "unlink", "problem": problem,
                "subtitle": " ".join(part for part in (off, kept) if part), "last_attempt": status.get("last_attempt", 0)}
    if signed_in:
        return {"state": "unlinked", "title": _("Not linked"), "action": "link", "problem": "", "last_attempt": 0,
                "subtitle": _("Link this computer so it shows in your Ersa ID account.")}
    return {"state": "signedout", "title": _("Not linked"), "action": None, "problem": "", "last_attempt": 0,
            "subtitle": _("Sign in to link this computer to your account.")}


def job_error(job_name, message):
    return error_text(job_name, message)


def shorten(text, limit=60):
    """The first sentence of a description, cut to `limit` characters."""
    text = (text or "").strip()
    first = text.split(". ")[0].rstrip(".")
    return first if len(first) <= limit else first[:limit - 1].rstrip() + "\u2026"


def package_names(packages):
    """Package names for a list: entries are 'name' or 'name-version' strings, or dicts with a name."""
    names = [p.get("name", "") if isinstance(p, dict) else str(p) for p in packages or []]
    return sorted(n for n in names if n)


# -- overview ------------------------------------------------------------------------------------

def splash_text(info):
    """A line under the boot splash choice, or ''."""
    if info and info.get("uefi") is False:
        return _("This computer did not start through UEFI, so the boot splash cannot follow this choice.")
    return ""


def about_rows(info, status):
    """[(label, value)] for the About group; every fact is optional."""
    os_info = info.get("os", {}) if info else {}
    rows = []
    for label, value in ((_("Name"), os_info.get("name")), (_("Version"), os_info.get("image_version")),
                         (_("Architecture"), (info or {}).get("architecture"))):
        if value:
            rows.append((label, str(value)))
    return rows


# -- repositories --------------------------------------------------------------------------------

def repo_title(repo):
    return repo.get("name") or repo.get("alias", "")


def repo_subtitle(repo):
    parts = [repo.get("url", "")]
    parts.append(_("signed") if repo.get("signed") else _("not signed"))
    parts.append(_("comes with the system") if repo.get("shipped") else _("added by you"))
    age = repo.get("refreshed_seconds_ago", -1)
    parts.append(_("never refreshed") if age is None or age < 0 else _("refreshed {age}").format(age=age_text(age)))
    return " · ".join(p for p in parts if p)


def age_text(seconds):
    if seconds < 90:
        return _("just now")
    if seconds < 3600 * 2:
        return _.ngettext("{count} minute ago", "{count} minutes ago", seconds // 60).format(count=seconds // 60)
    if seconds < 86400 * 2:
        return _.ngettext("{count} hour ago", "{count} hours ago", seconds // 3600).format(count=seconds // 3600)
    return _.ngettext("{count} day ago", "{count} days ago", seconds // 86400).format(count=seconds // 86400)


def repo_form_problem(alias, url, key):
    """Why the add-repository form cannot be used yet, or ''."""
    if not alias.strip():
        return _("Give the repository a name.")
    if not (url.startswith("https://") or url.startswith("/")):
        return _("The address must start with https://.")
    if "BEGIN PGP PUBLIC KEY BLOCK" not in key:
        return _("Paste the repository's public signing key.")
    return ""


def alias_from(name):
    """A short identifier made from a display name."""
    out = "".join(c.lower() if c.isalnum() else "-" for c in name.strip())
    return "-".join(part for part in out.split("-") if part)


# -- remote access -------------------------------------------------------------------------------

def remote_summary(status):
    """(title, subtitle) for the SSH row."""
    if not status.get("installed", False):
        return _("Not available"), _("The SSH server is not part of this system.")
    if status.get("active"):
        text = _("On")
    elif status.get("enabled"):
        text = _("On at the next start")
    else:
        text = _("Off")
    firewall = status.get("firewall", "")
    extra = {"open": _("the firewall allows it"), "closed": _("the firewall blocks it"), "unknown": ""}.get(firewall, "")
    return text, extra


def ssh_needs_a_way_in(has_keys, allow_password):
    """True when turning SSH on would be refused: nobody could sign in (no key anywhere and password sign-in off)."""
    return not has_keys and not allow_password


def key_title(key):
    return key.get("comment") or key.get("user", "")


def key_subtitle(key):
    return " · ".join(p for p in (key.get("user", ""), key.get("type", ""), key.get("fingerprint", "")) if p)


def key_form_problem(user, key):
    if not user.strip():
        return _("Give the user name.")
    words = key.strip().split()
    if len(words) < 2 or not (words[0].startswith("ssh-") or words[0].startswith("ecdsa-") or words[0].startswith("sk-")):
        return _("Paste a public key (a line starting with ssh-ed25519, ssh-rsa and so on).")
    return ""


# -- advanced ------------------------------------------------------------------------------------

# Where each setting is edited. The update source's address is changed on the command line only, the automatic-update switches live on the
# Updates page and the developer-mode switch on the Developer Options page, so none of those is listed as a generic row.
NOT_LISTED = frozenset({"ota.url", "ota.auto_check", "ota.auto_update", "system.developer_mode"})
DEVELOPER_SETTINGS = ("identity.", "devices.", "apps.", "ota.ring")


def setting_area(key):
    """'' (not listed), 'developer' (Developer Options) or 'advanced'."""
    if key in NOT_LISTED:
        return ""
    return "developer" if key.startswith(DEVELOPER_SETTINGS) else "advanced"


def setting_hidden(key):
    """True when the Advanced page does not list the setting."""
    return setting_area(key) != "advanced"


GROUP_TITLES = {"ota": _("Updates"), "system": _("System"), "apps": _("Default applications"), "identity": _("Ersa ID"), "devices": _("Devices")}


def config_group(key):
    prefix = key.split(".", 1)[0]
    return GROUP_TITLES.get(prefix, prefix.capitalize())


def config_title(key):
    return key.split(".", 1)[-1].replace("_", " ").capitalize()


# -- activity ------------------------------------------------------------------------------------

JOB_TITLES = {
    "updates.install": _("Installed a system update"), "updates.install_latest": _("Installed the newest system update"),
    "boot.set_default": _("Changed which system starts"), "boot.set_next": _("Chose the next start"),
    "boot.release": _("Emptied a slot"), "boot.splash": _("Changed the boot splash"),
    "apps.install": _("Installed an application"), "apps.remove": _("Removed an application"), "apps.update": _("Updated applications"),
    "apps.setup": _("Set up the application source"),
    "compat.install": _("Installed an extension"), "compat.remove": _("Removed an extension"), "compat.revalidate": _("Checked extensions"),
    "bundles.install": _("Added packages to a bundle"), "bundles.install_catalog": _("Installed a bundle"),
    "bundles.remove": _("Removed a bundle"), "bundles.update": _("Updated bundles"), "bundles.refresh": _("Rebuilt bundles"),
    "repos.enable": _("Changed a repository"), "repos.add": _("Added a repository"), "repos.remove": _("Removed a repository"),
    "repos.refresh": _("Refreshed repositories"), "remote.set_ssh": _("Changed remote access"),
    "remote.add_key": _("Added an SSH key"), "remote.remove_key": _("Removed an SSH key"),
    "deploy.run": _("Installed the system on a disk"), "ext.merge": _("Merged extensions"), "ext.unmerge": _("Unmerged extensions"),
    "ext.refresh": _("Refreshed extensions"),
}

JOB_STATES = {"done": _("Done"), "failed": _("Failed"), "cancelled": _("Cancelled"), "running": _("Running"), "queued": _("Waiting")}


def job_title(kind):
    return JOB_TITLES.get(kind) or (kind or _("Job")).replace(".", " ").replace("_", " ").capitalize()


def job_subtitle(job):
    state = JOB_STATES.get(job.get("State", ""), job.get("State", ""))
    if job.get("State") == "failed" and job.get("ErrorMessage"):
        return _("{state}: {message}").format(state=state, message=job["ErrorMessage"])
    if job.get("State") == "running" and job.get("StepTitle"):
        return _("{state}: {step}").format(state=state, step=job["StepTitle"])
    return state


# -- extensions and files ------------------------------------------------------------------------

def inspect_summary(report):
    """(ok, text) for a compatibility report from Compat.Inspect."""
    name = report.get("name", _("this file"))
    lines = []
    if report.get("compatible"):
        lines.append(_("{name} {version} fits this system.").format(name=name, version=report.get("version", "")).replace("  ", " "))
    else:
        lines.append(_("{name} does not fit this system.").format(name=name))
    for key, label in (("problems", ""), ("missing_requires", _("Missing: ")), ("missing_libraries", _("Missing library: ")),
                       ("conflicts", _("Would replace: ")), ("notes", "")):
        for item in report.get(key, []):
            lines.append(label + item)
    if report.get("scriptlets"):
        lines.append(_("Its install scripts are not run."))
    return bool(report.get("compatible")), "\n".join(lines)


def classify_rpm(path):
    path = (path or "").strip()
    if not path:
        return _("Choose a file.")
    if not path.endswith(".rpm"):
        return _("That does not look like an RPM package.")
    return ""


def package_line(package):
    return f"{package.get('name', '')}", package.get("version", "")


def encryption_view(status):
    """What the Encryption page shows, from Manager.GetEncryptionStatus: {"good": bool, "headline", "detail", "rows": [(title, subtitle)]}.
    The recovery key the installer makes is a password slot with no token, so with one password slot and no recovery token that slot is
    taken to be the recovery key, and a passphrase exists only when there is another."""
    if not status.get("encrypted"):
        return {"good": False, "headline": _("Your files are not encrypted"),
                "detail": _("Anyone who has this computer's disk can read what is on it. Encryption is chosen when Ersa Compute Platform is "
                            "installed."), "rows": []}
    tpm = status.get("tpm_slots", 0) > 0
    recovery = status.get("recovery_slots", 0) > 0
    passwords = status.get("password_slots", 0)
    key = recovery or passwords > 0
    passphrase = passwords - (0 if recovery else 1) > 0
    if tpm:
        detail = _("This computer unlocks them by itself when it starts. Another computer, or a system nobody signed, cannot.")
    elif passphrase:
        detail = _("You enter your passphrase, or the recovery key, when the computer starts.")
    else:
        detail = _("You enter the recovery key when the computer starts.")
    rows = [
        (_("Unlock with this computer"),
         _("On. The computer's security chip (TPM) releases the key, but only to a system signed by Ersa.") if tpm else
         _("Off. This computer's security chip is not used.") if status.get("tpm_present") else
         _("Off. This computer has no usable security chip (TPM).")),
        (_("Recovery key"),
         _("Set. Keep your written copy somewhere safe, away from this computer.") if key else
         _("None. If this computer cannot unlock the files by itself, they cannot be opened.")),
        (_("Passphrase"), _("Set.") if passphrase else _("None.")),
    ]
    if status.get("fido2_slots"):
        rows.append((_("Security key"), _.ngettext("{count} security key can unlock the files.", "{count} security keys can unlock the files.",
                                                   status["fido2_slots"]).format(count=status["fido2_slots"])))
    if status.get("cipher"):
        rows.append((_("Encryption"), _("LUKS2, {cipher}").format(cipher=status["cipher"])))
    return {"good": key, "headline": _("Your files are encrypted"), "detail": detail, "rows": rows}


# The line under each page's headline (Updates sets its own: it shows the update state).


# -- application sources (Flatpak remotes) -------------------------------------------------------

def remote_subtitle(remote):
    parts = [remote.get("url", "")]
    parts.append(_("signed") if remote.get("signed", True) else _("not signed"))
    apps = remote.get("apps", 0)
    parts.append(_.ngettext("{count} app installed", "{count} apps installed", apps).format(count=apps) if apps else _("no apps installed"))
    if remote.get("default"):
        parts.append(_("comes with the system"))
    return " · ".join(p for p in parts if p)


def remote_form_problem(name, location, key):
    """Why the add-source form cannot be used yet, or ''."""
    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$", name.strip()):
        return _("Give the source a short name: letters, digits, dots, dashes.")
    if not (location.startswith("https://") or location.startswith("file:///")) or " " in location:
        return _("The address must start with https://.")
    if not location.endswith(".flatpakrepo") and "BEGIN PGP PUBLIC KEY BLOCK" not in key:
        return _("Paste the source's public signing key (an address that is not a .flatpakrepo file needs one).")
    return ""


def suggest_remote_name(location):
    stem = re.sub(r"^[a-z]+://", "", location.strip()).rstrip("/").rsplit("/", 1)[-1].split(".")[0]
    return re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip("-.")[:63]


def remote_trust_text(info):
    """The body of the confirmation shown before a source is trusted."""
    lines = []
    if info.get("title"):
        lines.append(info["title"])
    lines.append(info.get("url", ""))
    for fingerprint, owner in zip(info.get("fingerprints", []), info.get("owners", []) + [""] * 9):
        lines.append(f"{owner}\n{fingerprint}".strip())
    lines.append(_("Applications from it are installed for everyone and run with the permissions they ask for. Check the fingerprint with the publisher."))
    return "\n\n".join(l for l in lines if l)


def identity_view(settings, session, reason=""):
    """What the Ersa ID page shows. `settings` is identity.settings_from(...); `session` the stored session or None.
    state: off (switched off), unset (no provider named), out (not signed in), in (signed in)."""
    if not settings.get("enabled", True):
        return {"state": "off", "name": "", "email": "", "initials": "", "provider": ""}
    issuer = settings.get("issuer", "")
    provider = issuer.split("://", 1)[-1].rstrip("/")
    if not settings.get("configured"):
        return {"state": "unset", "name": "", "email": "", "initials": "", "provider": provider}
    if not session:
        return {"state": "out", "name": "", "email": "", "initials": "", "provider": provider, "reason": reason}
    claims = session.get("claims", {})
    email = claims.get("email", "")
    known = claims.get("name") or claims.get("preferred_username") or email.split("@")[0]
    name = known or _("Signed in")
    words = [w for w in known.replace(".", " ").replace("_", " ").split() if w]
    initials = "".join(w[0] for w in (words[:2] if len(words) > 1 else words[:1])).upper()
    return {"state": "in", "name": name, "email": email, "initials": initials, "provider": provider,
            "picture": claims.get("picture", "")}
