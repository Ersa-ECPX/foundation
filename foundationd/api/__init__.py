"""API handlers, one module per interface group. Each has `register(service) -> {key: Method}`."""

from . import apps, boot, compat, config, deploy, devices, extensions, features, manager, remote, repos, updates

# Capability name -> module. Clients see these names in Manager.GetStatus.
MODULES = {
    "manager": manager,
    "config": config,
    "boot": boot,
    "apps": apps,
    "compat": compat,
    "deploy": deploy,
    "devices": devices,
    "extensions": extensions,
    "features": features,
    "repos": repos,
    "updates": updates,
    "remote": remote,
}
