"""Pure target-element normalization shared by transport evidence and observer."""
from collections import Counter
import hashlib
import json
from .driver_errors import Halt

ELEMENT = "element-6066-11e4-a52e-4f735466cecf"
FIELDS = ("resource-id", "content-desc", "text", "class", "package", "clickable", "enabled", "displayed",
          "scrollable", "selected", "checked", "checkable")


def confirmed_non_toggle(node):
    value = node.get("checkable")
    return value is False or value == "false"


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=True, sort_keys=True).encode()).hexdigest()


def decode_elements(found, package, maximum=500):
    if not isinstance(found, list) or len(found) > maximum:
        raise Halt("element_inventory_limit")
    nodes = []
    seen = set()
    for reference in found:
        if not isinstance(reference, dict) or not isinstance(reference.get(ELEMENT), str) or not reference[ELEMENT]:
            raise Halt("invalid_element_reference")
        element = reference[ELEMENT]
        if element in seen:
            raise Halt("duplicate_element_reference")
        seen.add(element)
        node = {}
        for field in ("package", *[f for f in FIELDS if f != "package"]):
            if field != "checkable" and "attribute/" + field not in reference:
                raise Halt("incomplete_element_response")
            value = reference.get("attribute/" + field)
            if not isinstance(value, (str, bool)) and value is not None:
                raise Halt("invalid_attribute")
            if field == "package" and value != package:
                raise Halt("element_out_of_scope")
            if isinstance(value, str) and len(value) > 4096:
                raise Halt("attribute_limit")
            node[field] = value
        if node["displayed"] in (True, "true"):
            nodes.append((element, node))
    if not nodes:
        raise Halt("empty_target_inventory")
    return nodes


def descriptors(nodes):
    counts = {field: Counter(n[field] for _, n in nodes if n[field]) for field in FIELDS[:3]}
    result = []
    for index, (element, node) in enumerate(nodes):
        selector = next(((f, node[f]) for f in FIELDS[:3] if node[f] and counts[f][node[f]] == 1), None)
        result.append(dict(id=fingerprint(selector if selector else [index, node]), item=fingerprint(node),
                           element_hash=fingerprint(element), selector=selector,
                           selectors=[dict(sha256=fingerprint((field, node[field])),
                                           unique=counts[field][node[field]] == 1)
                                      for field in FIELDS[:3] if node[field]],
                           clickable=node["clickable"] in (True, "true") and node["enabled"] in (True, "true")))
    return result
