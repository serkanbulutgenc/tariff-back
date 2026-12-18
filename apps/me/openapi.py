"""Take membership out of the OpenAPI schema, for while it is switched off."""

import json
import re

_REFERENCE = re.compile(r'"#/components/schemas/([^"]+)"')


def without_membership(schema):
    """Without the /me/ paths, their authentication and the types only they use."""
    prefix = f"{schema.path_prefix}me/"
    paths = schema["paths"]
    for path in [p for p in paths if p.startswith(prefix)]:
        del paths[path]
    components = schema["components"]
    components.pop("securitySchemes", None)
    used: set[str] = set()
    found = set(_REFERENCE.findall(json.dumps(paths, default=str)))
    while found:
        used |= found
        text = json.dumps([components["schemas"][n] for n in found], default=str)
        found = set(_REFERENCE.findall(text)) - used
    components["schemas"] = {
        name: value for name, value in components["schemas"].items() if name in used
    }
    return schema
