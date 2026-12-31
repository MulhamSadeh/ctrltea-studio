"""Small, static SVG subset. Never insert unparsed markup in HTML."""

import math
import re
from lxml import etree

NS = "http://www.w3.org/2000/svg"
TAGS = set(
    "svg g title desc path line rect circle ellipse polygon polyline text tspan".split()
)
ATTRS = set(
    (
        "x y x1 y1 x2 y2 cx cy rx ry r d points transform stroke fill stroke-width "
        "stroke-linecap stroke-linejoin stroke-dasharray font-size font-weight font-family "
        "text-anchor dominant-baseline opacity fill-opacity stroke-opacity fill-rule width height viewBox"
    ).split()
)


def sanitize(value):
    invalid = ValueError(
        "SVG غير آمن أو غير مدعوم. استخدم أشكالاً ونصوصاً ثابتة و viewBox فقط."
    )
    if not value or len(value) > 250000 or "<!" in value or "<?" in value:
        raise invalid
    try:
        root = etree.fromstring(
            value.encode(), etree.XMLParser(resolve_entities=False, no_network=True)
        )
    except etree.XMLSyntaxError:
        raise invalid from None
    if root.tag not in ("svg", "{" + NS + "}svg") or sum(1 for _ in root.iter()) > 3000:
        raise invalid
    for node in root.iter():
        tag = etree.QName(node)
        if (
            tag.namespace not in (NS, None)
            or tag.localname not in TAGS
            or (node is not root and tag.localname == "svg")
        ):
            raise invalid
        for key, val in node.attrib.items():
            if (
                key not in ATTRS
                or re.search(r"url|javascript|data:|[\\;:/@<>]|[\x00-\x1f]", val, re.I)
                or (
                    "(" in val
                    and not re.fullmatch(
                        r"(?:\s*(?:translate|rotate|matrix|scale|rgb)\([0-9eE+,.% \-]+\)\s*)+",
                        val,
                    )
                )
            ):
                raise invalid
    try:
        box = list(map(float, root.get("viewBox", "").replace(",", " ").split()))
    except ValueError:
        raise invalid from None
    if len(box) != 4 or not all(math.isfinite(x) and abs(x) <= 100000 for x in box):
        raise invalid
    w, h = box[2:]
    if min(w, h) < 1 or not 0.2 <= w / h <= 12:
        raise invalid
    root.set("width", "1000")
    root.set("height", str(round(1000 * h / w)))
    if not etree.QName(root).namespace:
        root.set("xmlns", NS)
    etree.cleanup_namespaces(root)
    return etree.tostring(root, encoding="unicode")
