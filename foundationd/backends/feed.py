"""The update feed: what the update source says is available, and downloading the archive it names.

`<ota.url>/<ota.ring>/latest/<arch>` (the Ersa updater): {"version": "0.1.1", "file": "ecp_0.1.1-x86_64.tar.zst", "size": 1234, "sha256": "...", "arch": "x86_64"}.
`file` is relative to the feed or an absolute address. The archive carries its own signed manifest, which updates.read_archive verifies;
the feed only says what is available and is not signed, so a wrong feed can at worst offer the wrong archive (which the signature
check then rejects) or an older signed one (a downgrade that nothing refuses yet).
"""

import hashlib
import ipaddress
import json
import os
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request

from .. import __version__
from ..errors import Failed, Unavailable

# Named so a source can tell this client from a script (the default Python agent is refused by some CDNs and bot filters).
USER_AGENT = f"foundation-update/{__version__}"
MAX_FEED = 1024 * 1024
MAX_ARCHIVE = 8 * 1024 ** 3


def url_allowed(url):
    """https from anywhere; plain http only from this machine or a private network (a test server)."""
    parts = urllib.parse.urlparse(url)
    if parts.scheme == "https" and parts.hostname:
        return True
    if parts.scheme != "http" or not parts.hostname:
        return False
    try:
        address = ipaddress.ip_address(parts.hostname)
    except ValueError:
        return parts.hostname == "localhost"
    return address.is_private or address.is_loopback


def is_placeholder(base):
    """True for an update source that is not set up (empty, or the reserved .invalid name)."""
    host = urllib.parse.urlparse(base or "").hostname or ""
    return not base or host.endswith(".invalid")


def feed_url(base, arch, ring):
    return base.rstrip("/") + f"/{ring}/latest/{arch}"


def parse_feed(text, base, arch, ring):
    """{"version", "url", "size", "sha256"} for this architecture, or Failed."""
    try:
        data = json.loads(text)
    except ValueError as error:
        raise Failed("the update feed is not valid") from error
    if not isinstance(data, dict) or not isinstance(data.get("version"), str) or not data["version"] \
            or not isinstance(data.get("file"), str) or not data["file"]:
        raise Failed("the update feed does not name a version and a file")
    if data.get("arch") not in (None, arch):
        raise Failed(f"the update feed is for {data.get('arch')}, this computer is {arch}")
    url = urllib.parse.urljoin(feed_url(base, arch, ring), data["file"])
    if not url_allowed(url):
        raise Failed("the update feed points at an address that is not allowed (https only, or a private network)")
    size = data.get("size")
    sha = str(data.get("sha256") or "").lower()
    if sha and not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise Failed("the update feed has a malformed checksum")
    return {"version": data["version"], "url": url, "size": size if isinstance(size, int) and size > 0 else 0, "sha256": sha}


def version_key(version):
    return tuple(int(part) for part in re.findall(r"\d+", version or ""))


def is_newer(candidate, running):
    """Whether `candidate` is a newer version than `running` (number by number: 0.1.10 is newer than 0.1.9)."""
    if not running:
        return True
    return version_key(candidate) > version_key(running)


def _request(url, headers=None):
    return urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})


def fetch_text(url, limit=MAX_FEED, timeout=30):
    return _etag_of(url, limit, timeout)[0]


def _etag_of(url, limit=MAX_FEED, timeout=30, etag=None):
    """Like fetch_text, but returns (text or None, the ETag the source sent or None)."""
    headers = {"If-None-Match": etag} if etag else {}
    try:
        with urllib.request.urlopen(_request(url, headers), timeout=timeout) as response:
            data = response.read(limit + 1)
            sent = response.headers.get("ETag")
    except urllib.error.HTTPError as error:
        if error.code == 304 and etag:
            return None, etag
        if error.code == 404 and b"no_release" in error.read(512):
            # the source answered: it has nothing published for this ring and architecture yet (not an outage, not a wrong address)
            raise Unavailable(f"the update source has no release for this ring and architecture yet ({url})") from error
        raise Unavailable(f"cannot reach the update source {url}: HTTP {error.code} {error.reason}") from error
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise Unavailable(f"cannot reach the update source {url}: {getattr(error, 'reason', error)}") from error
    if len(data) > limit:
        raise Failed("the update feed is larger than expected")
    return data.decode("utf-8", errors="replace"), sent


def cached_fetch(directory, fetch=_etag_of):
    """A `fetch(url)` that remembers the last answer and its ETag in `directory` and asks the source only whether it changed.
    A 304 answers from the saved copy; a source without ETags is simply fetched every time."""
    def fetch_url(url):
        name = os.path.join(directory, hashlib.sha256(url.encode()).hexdigest() + ".json")
        saved = {}
        try:
            with open(name, encoding="utf-8") as handle:
                saved = json.load(handle)
        except (OSError, ValueError):
            pass
        if not (isinstance(saved, dict) and isinstance(saved.get("etag"), str) and isinstance(saved.get("text"), str)):
            saved = {}
        text, etag = fetch(url, etag=saved.get("etag"))
        if text is None:
            return saved["text"]
        if etag:
            try:
                os.makedirs(directory, mode=0o700, exist_ok=True)
                temporary = name + ".tmp"
                with open(temporary, "w", encoding="utf-8") as handle:
                    json.dump({"etag": etag, "text": text}, handle)
                os.chmod(temporary, 0o600)
                os.replace(temporary, name)
            except OSError:
                pass                      # the cache is an optimisation; never fail an update check over it
        return text
    return fetch_url


def read_feed(base, arch, ring, fetch=fetch_text):
    """The feed of the update source `base` for `arch` in `ring`, parsed."""
    if is_placeholder(base):
        raise Unavailable("no update source is set up (the setting ota.url)")
    url = feed_url(base, arch, ring)
    if not url_allowed(url):
        raise Unavailable("the update source must be an https address (plain http only from this computer or a private network)")
    return parse_feed(fetch(url), base, arch, ring)


def download(url, directory, sha256="", limit=MAX_ARCHIVE, progress=lambda fraction: None, timeout=60):
    """Download `url` into a new file in `directory` and return its path; a checksum that does not match is an error."""
    try:
        response = urllib.request.urlopen(_request(url), timeout=timeout)
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise Unavailable(f"cannot download the update: {getattr(error, 'reason', error)}") from error
    total = int(response.headers.get("Content-Length") or 0)
    handle = tempfile.NamedTemporaryFile(dir=directory, prefix="update-", suffix=".tar.zst", delete=False)
    digest, done = hashlib.sha256(), 0
    try:
        with handle, response:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                done += len(chunk)
                if done > limit:
                    raise Failed("the update is larger than the allowed size")
                digest.update(chunk)
                handle.write(chunk)
                if total:
                    progress(min(1.0, done / total))
            handle.flush()
            os.fsync(handle.fileno())
        if sha256 and digest.hexdigest() != sha256:
            raise Failed("the downloaded update does not match the checksum in the update feed")
    except OSError as error:
        os.unlink(handle.name)
        raise Unavailable(f"the download was interrupted: {error}") from error
    except BaseException:
        os.unlink(handle.name)
        raise
    return handle.name
