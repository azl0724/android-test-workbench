"""Conservative identity candidates, not a grant to send a scroll gesture.

Package-scoped flat observations prove neither ancestry nor gesture semantics.
Keep that limitation explicit until the transport binds a declared container,
its actual command and the destination observation.
"""
from .ui_elements import FIELDS, descriptors, fingerprint
from .driver_errors import Halt


def viewport_identity(nodes, package, page_anchor, container):
    """Split a declared stable page anchor from its current visible inventory.

    Input is the decoded, foreground-checked inventory of one observation.
    Runtime element references are deliberately absent from identity hashes.
    Returned element hashes bind this candidate to the concrete observation.
    """
    if not nodes or any(node.get('package') != package for _, node in nodes):
        raise Halt('viewport_scope_mismatch')
    if len({ref for ref, _ in nodes}) != len(nodes):
        raise Halt('duplicate_element_reference')
    def unique(selector):
        if (not isinstance(selector, (list, tuple)) or len(selector) != 2 or
                selector[0] not in FIELDS[:3] or not isinstance(selector[1], str) or not selector[1]):
            raise Halt('viewport_selector_invalid')
        hits = [(ref, node) for ref, node in nodes if node.get(selector[0]) == selector[1]]
        if len(hits) != 1:
            raise Halt('viewport_selector_ambiguous')
        ref, node = hits[0]
        if node.get('displayed') not in (True, 'true'):
            raise Halt('viewport_anchor_not_visible')
        return ref, node
    anchor_ref, anchor = unique(page_anchor)
    container_ref, region = unique(container)
    if anchor_ref == container_ref:
        raise Halt('viewport_anchor_is_container')
    if region.get('scrollable') not in (True, 'true') or region.get('enabled') not in (True, 'true'):
        raise Halt('viewport_container_not_scrollable')
    controls = descriptors(nodes)
    anchor_selector, container_selector = fingerprint(list(page_anchor)), fingerprint(list(container))
    anchor_item, container_item = fingerprint(anchor), fingerprint(region)
    return dict(identity_version='scoped-viewport-candidate/2',
                logical_page=fingerprint([package, anchor_selector, anchor_item, container_selector, container_item]),
                anchor_selector=anchor_selector,container_selector=container_selector,
                anchor_item=anchor_item,container_item=container_item,
                viewport_signature=fingerprint([node for _, node in nodes]),
                anchor_element_hash=fingerprint(anchor_ref), container_element_hash=fingerprint(container_ref),
                controls=[{k: c[k] for k in ('id', 'item', 'element_hash', 'selector')} for c in controls],
                ancestry_verified=False, same_page_scroll=False)
