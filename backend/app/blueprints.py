"""Blueprint uploads: size limit, type check by content, and an allow-list for SVG."""
from __future__ import annotations

import re
from xml.etree.ElementTree import ParseError, register_namespace, tostring

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring

from engine.session import CommandError

MAX_BYTES = 20 * 1024 * 1024
SVG = "http://www.w3.org/2000/svg"
TAGS = {"svg", "g", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "text", "tspan", "title", "desc", "defs",
        "linearGradient", "radialGradient", "stop", "clipPath", "pattern", "marker", "symbol", "use"}
# Anything that can run code or fetch a resource is dropped.
BAD_VALUE = re.compile(r"url\s*\(\s*['\"]?(?!#)|javascript:|data:|@import|expression\s*\(", re.I)
TYPES = {"png": "image/png", "jpg": "image/jpeg", "svg": "image/svg+xml"}


def check_blueprint(data: bytes) -> tuple[str, bytes]:
    """Returns (extension, safe bytes) or raises CommandError."""
    if len(data) > MAX_BYTES:
        raise CommandError("FILE_TOO_LARGE", "The blueprint must be 20 MB or smaller.", 413)
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", data
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg", data
    if b"<svg" in data[:4096].lower():
        return "svg", sanitize_svg(data)
    raise CommandError("UNSUPPORTED_FILE", "Use a PNG, JPG or SVG file.", 415)


def sanitize_svg(data: bytes) -> bytes:
    try:
        root = fromstring(data, forbid_dtd=True)
    except (ParseError, DefusedXmlException, ValueError) as e:
        raise CommandError("INVALID_SVG", "This SVG could not be read safely.") from e
    if root.tag not in (f"{{{SVG}}}svg", "svg"):
        raise CommandError("INVALID_SVG", "This file is not an SVG image.")

    def clean(el):
        for child in list(el):
            if not isinstance(child.tag, str) or child.tag.split("}")[-1] not in TAGS or \
                    ("}" in child.tag and not child.tag.startswith(f"{{{SVG}}}")):
                el.remove(child)
            else:
                clean(child)
        for k, v in list(el.attrib.items()):
            name = k.split("}")[-1].lower()
            if name.startswith("on") or (name == "href" and not v.startswith("#")) or BAD_VALUE.search(v):
                del el.attrib[k]
    clean(root)
    register_namespace("", SVG)
    return tostring(root, encoding="utf-8")
