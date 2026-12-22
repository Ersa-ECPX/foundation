"""org.ersa.Foundation1.Features: what this computer has (read only; List and Get).

Each feature is answered by a provider in foundationd.backends.features. Nothing here changes anything and no method needs authorization.
"""

from ..backends import features as features_backend
from ..errors import NotFound
from ..service import Method
from ..variants import reply_dict, reply_list

FEATURES = "org.ersa.Foundation1.Features"


def register(service):
    def list_features(call):
        return service.query(call, "system.features", {}, reply_list)

    def get(call):
        (name,) = call.args
        if not features_backend.NAME.match(name):
            raise NotFound(f"this foundation has no feature named {name!r}")
        return service.query(call, "system.feature", {"name": name}, reply_dict)

    return {
        (FEATURES, "List"): Method(list_features),
        (FEATURES, "Get"): Method(get),
    }
