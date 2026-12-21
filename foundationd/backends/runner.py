"""Run an external tool, for the few jobs that have no D-Bus or library interface.

Prefer a D-Bus service or a library binding; a command line is the last resort and is used only
inside workers (never in the broker), with an argument list (never a shell).
"""

import contextlib
import os
import subprocess
import tempfile

from ..errors import Failed, Unavailable


def run(cmd, timeout=60, input_bytes=None, env=None):
    """Run `cmd` (a list). Returns (returncode, stdout, stderr) as text. A missing tool is 127. `env` (a dict) is added to the
    environment of this one command: the way to hand a secret to a tool without putting it on its command line."""
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=timeout, input=input_bytes,
                              env={**os.environ, **env} if env else None)
    except FileNotFoundError:
        return 127, "", f"{cmd[0]}: not found"
    except subprocess.TimeoutExpired:
        return 124, "", f"{cmd[0]}: timed out after {timeout}s"
    return done.returncode, done.stdout.decode(errors="replace"), done.stderr.decode(errors="replace")


def check(cmd, timeout=60, runner=run, env=None):
    """Run `cmd` and return stdout; raise Unavailable if the tool is missing, Failed if it fails."""
    code, out, err = runner(cmd, timeout, env=env) if env else runner(cmd, timeout)
    if code == 127:
        raise Unavailable(f"{cmd[0]} is not installed")
    if code != 0:
        detail = (err or out).strip().splitlines()
        raise Failed(f"{cmd[0]} failed (exit {code}): {detail[-1] if detail else 'no output'}")
    return out


@contextlib.contextmanager
def gpg_home():
    """A private, empty GnuPG home that is deleted afterwards, as `["gpg", "--homedir", home, ...]`'s first two arguments.

    gpg wants to create ~/.gnupg and its keyring even to read one key; the image's root file system is read-only, so
    that failed with "/root/.gnupg/pubring.kbx: read-only file system". Nothing a daemon does with gpg may rely on a home."""
    with tempfile.TemporaryDirectory(prefix="gnupg.") as home:
        os.chmod(home, 0o700)
        yield ["gpg", "--homedir", home]
