"""Take switched-off parts out of the OpenAPI schema."""

import json
import re

_REFERENCE = re.compile(r'"#/components/schemas/([^"]+)"')


def without_paths(schema, hidden: list[str]):
    """Without these paths, the types only they use and unused authentication."""
    prefixes = tuple(f"{schema.path_prefix}{prefix}" for prefix in hidden)
    paths = schema["paths"]
    for path in [p for p in paths if p.startswith(prefixes)]:
        del paths[path]
    components = schema["components"]
    operations = [op for path in paths.values() for op in path.values()]
    if not any(op.get("security") for op in operations):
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
