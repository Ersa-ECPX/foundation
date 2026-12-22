"""system.info, system.base_packages, system.encryption, system.features and system.feature (queries)."""

import platform

from ..backends import encryption, features, osinfo
from ..backends.runner import check
from ..workerlib import worker


@worker("system.info")
def info(ctx):
    release = osinfo.os_release(ctx.paths["os_release"])
    return {
        "os": {
            "name": release.get("NAME"),
            "base": release.get("ECP_BASE") or release.get("PRETTY_NAME"),
            "image_id": release.get("IMAGE_ID"),
            "image_version": release.get("IMAGE_VERSION"),
            "ecp": release.get("IMAGE_ID") == "ecp",
        },
        "architecture": platform.machine(),
        "mounts": [m for target in ("/", "/etc", "/var", "/home")
                   if (m := osinfo.mounts(ctx.paths["mountinfo"]).get(target))],
        "services": osinfo.unit_states(osinfo.SERVICES, ctx.paths["bus"]),
    }


@worker("system.base_packages")
def base_packages(ctx):
    out = check(["rpm", "-qa", "--qf", "%{NAME}\t%{VERSION}-%{RELEASE}\t%{VENDOR}\n"], timeout=60)
    rows = sorted(tuple(line.split("\t")) for line in out.splitlines() if line.count("\t") == 2)
    return [{"name": n, "version": v, "vendor": vendor} for n, v, vendor in rows]


@worker("system.encryption")
def encryption_status(ctx):
    return encryption.status(ctx.paths)


@worker("system.features")
def feature_list(ctx):
    return features.describe_all(ctx.paths)


@worker("system.feature")
def feature_get(ctx):
    return features.describe(ctx.args["name"], ctx.paths)
