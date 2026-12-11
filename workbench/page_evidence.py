"""Opt-in snapshots of observed navigation; capture never issues a UI action."""
import hashlib
import re
import xml.etree.ElementTree as ET

from .explore import _screen
from .page_png import valid_png


def eligible(xml, package, page):
    nodes = list(ET.fromstring(xml).iter())
    return (_screen(xml, package).key == page and bool(page)
            and not any(n.get("password") == "true" or "EditText" in n.get("class", "")
                        for n in nodes)
            and all(n.get("package") in (None, "", package, "com.android.systemui")
                    for n in nodes))


class PageEvidence:
    def __init__(self, folder, device, package):
        self.folder, self.device, self.package = folder, device, package
        self.rows = []
        self.frames = {}
        self.session = None

    def __call__(self, phase, seq, source, target, step, xml, path):
        row = dict(phase=phase, navigation_operation=seq, source=source, target=target,
                   step=step, path=path, status="missing")
        if phase in ("different_page_observed", "home_observed_again"):
            row.update(last_observed_page=source, click_receipt="acknowledged",
                       subsequently_observed_page=target, transition_cause="unproven")
        self.rows.append(row)
        stage = "session_identity"
        try:
            device = self.device
            session = device.session_fingerprint()
            if not isinstance(session,str) or not re.fullmatch(r"[0-9a-f]{64}", session):
                return
            if phase == "home":
                self.session = session
            if session != self.session:
                return
            row["session_sha256"] = session
            stage = "observed_window"
            if not eligible(xml, self.package, target):
                return
            destination = self.folder / "evidence"
            destination.mkdir(exist_ok=True)
            # Retain real hierarchy/attributes, not raw text, descriptions or foreign nodes.
            def structure(node):
                if node.get("package") not in (None, "", self.package):
                    return None
                safe = ET.Element(node.tag, {k: node.get(k) for k in
                    ("class", "resource-id", "bounds", "clickable", "scrollable") if k in node.attrib})
                for child in node:
                    part = structure(child)
                    if part is not None:
                        safe.append(part)
                return safe
            stage = "xml_write"
            stem = "page-" + phase
            xml_path = destination / (stem + ".xml")
            raw = ET.tostring(structure(ET.fromstring(xml)), encoding="utf-8")
            xml_path.write_bytes(raw)
            row.update(structure_xml=raw.decode("utf-8"), xml_sha256=hashlib.sha256(raw).hexdigest())
            row["xml"] = xml_path.relative_to(self.folder).as_posix()
            def matches():
                return (device.session_fingerprint() == session and device.foreground() == self.package
                        and eligible(device.source(), self.package, target))
            stage = "window_before_png"
            if not matches():
                return
            # The stock UiAutomator2 element endpoint can crop a composited
            # display (including other owners' pixels). Never even request it.
            # A trusted backend must copy the actual Window surface. This is a
            # code-level adapter interface, not a flag/capability from the CLI.
            stage = "window_pixel_source_unavailable"
            capture = getattr(device, "copy_owned_window_png", None)
            if capture is None:
                return
            stage = "owned_window_capture"
            png = capture(self.package, session)
            stage = "png_decode"
            valid_png(png)
            stage = "window_after_png"
            if not matches() or device.foreground() != self.package:
                return
            stage = "png_write"
            png_path = destination / (stem + ".png")
            part = png_path.with_suffix(".tmp")
            try:
                with part.open("xb") as stream:
                    stream.write(png)
                part.replace(png_path)
            finally:
                part.unlink(missing_ok=True)
            row.update(status="captured", png=png_path.relative_to(self.folder).as_posix(),
                       png_sha256=hashlib.sha256(png).hexdigest())
            self.frames[(session, seq, target, row["png_sha256"])] = png
        except Exception as exc:
            row["error_type"] = type(exc).__name__
        finally:
            if row["status"] != "captured":
                row["reason"] = stage
