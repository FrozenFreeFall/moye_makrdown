"""Allow only bounded presentation values. The caller escapes HTML attributes."""
from __future__ import annotations

from colorsys import hls_to_rgb
import re

from PySide6.QtGui import QColor


_COLORS = frozenset(QColor.colorNames())
_NUMBER = r"(?:[0-9]{1,4}(?:\.[0-9]{1,4})?|\.[0-9]{1,4})"
_LENGTH = re.compile(fr"({_NUMBER})(px|pt|em|rem|%)?")
_ALIGN = {"left", "right", "center", "justify"}
_VALIGN = {"top", "middle", "bottom", "baseline"}
_BORDER = {"none", "solid", "dashed", "dotted", "double", "groove", "ridge", "inset", "outset"}
_FONT_SCALE = (0.625, 0.8125, 1, 1.125, 1.5, 2, 3)
_FONT_SIZES = {"xx-small": "60%", "x-small": "75%", "small": "80%", "medium": "100%",
               "large": "120%", "x-large": "150%", "xx-large": "200%", "xxx-large": "300%"}
_DIMENSIONS = {"width", "height", "max-width", "max-height", "min-width", "min-height"}
_SIZED_TAGS = {"table", "td", "th", "tr", "hr", "img", "video"}
_SPANS = {"colspan": (1, 128), "rowspan": (1, 256)}
_INTEGERS = {"td": _SPANS, "th": _SPANS, "img": {"border": (0, 32)},
             "table": {"cellspacing": (0, 64), "cellpadding": (0, 64), "border": (0, 32)}}
_KEYWORDS = {
    "text-align": _ALIGN | {"start", "end"},
    "vertical-align": _VALIGN | {"super", "sub", "text-top", "text-bottom"},
    "font-style": {"italic", "normal", "oblique"},
    "font-weight": {"normal", "bold", "bolder", "lighter"} | {str(i * 100) for i in range(1, 10)},
    "white-space": {"normal", "pre", "pre-wrap", "pre-line", "nowrap"},
    "word-break": {"normal", "break-all", "keep-all", "break-word"},
    "overflow-wrap": {"normal", "anywhere", "break-word"},
    "display": {"block", "inline-block", "inline"},
    "object-fit": {"cover", "contain", "fill", "scale-down", "none"},
    "border-collapse": {"collapse", "separate"},
    "list-style-type": {"disc", "circle", "square", "decimal", "lower-alpha", "upper-alpha",
                        "lower-roman", "upper-roman", "none"},
}


def _rgba(red, green, blue, alpha):
    alpha = round(alpha, 4)
    if alpha == 1:
        return f"#{red:02x}{green:02x}{blue:02x}"
    return f"rgba({red},{green},{blue},{alpha:g})"


def _color(value):
    if value in _COLORS or re.fullmatch(r"#(?:[0-9a-f]{3}|[0-9a-f]{6})", value):
        return value
    if value == "rebeccapurple":
        return "#663399"
    if re.fullmatch(r"#(?:[0-9a-f]{4}|[0-9a-f]{8})", value):
        # Qt interprets eight-digit hex colors as ARGB, CSS uses RGBA.
        digits = value[1:]
        if len(digits) == 4:
            digits = "".join(ch * 2 for ch in digits)
        red, green, blue, alpha = bytes.fromhex(digits)
        return _rgba(red, green, blue, alpha / 255)
    match = re.fullmatch(r"(rgb|hsl)a?\(([0-9.,% /]+)\)", value)
    if not match:
        return
    parts = re.split(r"[, /]+", match[2].strip())
    if len(parts) not in (3, 4) or not all(re.fullmatch(_NUMBER + "%?", x) for x in parts):
        return
    fractions = [float(x.rstrip("%")) / (100 if x.endswith("%") else 1) for x in parts]
    alpha = fractions[3] if len(parts) == 4 else 1
    if alpha > 1:
        return
    if match[1] == "rgb":
        channels = [v * 255 if x.endswith("%") else v for v, x in zip(fractions[:3], parts)]
        if max(channels) > 255:
            return
    else:
        hue, saturation, lightness = fractions[:3]
        if max(saturation, lightness) > 1:
            return
        channels = [c * 255 for c in hls_to_rgb((hue % 360) / 360, lightness, saturation)]
    return _rgba(*map(round, channels), alpha)


def _length(value, limit, *, percent=0, minimum=0):
    m = _LENGTH.fullmatch(value)
    if not m:
        return
    number, unit = float(m[1]), m[2] or "px"
    if unit == "%":
        if percent and minimum <= number <= percent:
            return f"{number:g}%"
    elif minimum <= number * {"px": 1, "pt": 4/3, "em": 16, "rem": 16}[unit] <= limit:
        return f"{number:g}{unit}" if number else "0"


def _family(value):
    fonts = []
    for part in value.split(","):
        name = part.strip()
        if len(name) > 1 and name[0] in "\"'" and name[-1] == name[0]:
            name = name[1:-1]
        if not re.fullmatch(r"[\w -]{1,64}", name) or not name.strip():
            return
        fonts.append(f"'{name}'" if " " in name else name)
    if len(fonts) <= 8:
        return ",".join(fonts)


def _border(prop, value):
    # A color function is a single term even when it contains spaces.
    value = re.sub(r"(?:rgb|hsl)a?\([0-9.,% /]+\)", lambda m: _color(m[0]) or "!", value)
    terms = value.split()
    if not 1 <= len(terms) <= 4:
        return
    result = []
    for word in terms:
        if prop == "color":
            item = _color(word)
        elif prop == "style":
            item = word if word in _BORDER else None
        elif prop == "width":
            item = _length(word, 32)
        else:
            item = word if word in _BORDER else _length(word, 32) or _color(word)
        if not item:
            return
        result.append(item)
    return " ".join(result)


def _property(name, raw):
    if name == "font-family":
        return _family(raw)
    value = raw.lower()
    if name in _KEYWORDS:
        return value if value in _KEYWORDS[name] else None
    if name in ("color", "background-color", "text-decoration-color"):
        return _color(value)
    if name in _DIMENSIONS:
        return value if value == "auto" else _length(value, 4096, percent=100)
    if name == "font-size":
        return _FONT_SIZES.get(value) or _length(value, 128, minimum=4, percent=500)
    if name == "line-height":
        if value == "normal":
            return value
        if re.fullmatch(_NUMBER, value):
            return value if 0.5 <= float(value) <= 5 else None
        return _length(value, 256, minimum=6, percent=500)
    if name in ("letter-spacing", "word-spacing", "text-indent"):
        return _length(value, 128)
    if name == "text-decoration":
        words = value.split()
        if value == "none" or set(words) <= {"underline", "line-through", "overline"}:
            return " ".join(words)
    if re.fullmatch(r"(margin|padding)(?:-(?:left|right|top|bottom))?|border-(radius|spacing)", name):
        terms = value.split()
        if not 1 <= len(terms) <= 4:
            return
        values = [v if v == "auto" and name.startswith("margin") else _length(v, 256, percent=100)
                  for v in terms]
        if all(values):
            return " ".join(values)
    border = re.fullmatch(r"border(?:-(?:top|bottom|left|right))?(?:-(color|width|style))?", name)
    if border:
        return _border(border[1], value)


def parse_style(raw: str) -> dict[str, str]:
    """Return safe declarations in cascade order for rendering and editing."""
    result = {}
    if not raw or len(raw) > 4096:
        return result
    for declaration in raw.split(";"):
        name, _, value = declaration.partition(":")
        name, value = name.strip().lower(), value.strip()
        if name == "background":
            name = "background-color"
        elif name == "text-decoration-line":
            name = "text-decoration"
        if value and len(value) <= 512 and (safe := _property(name, value)):
            result.pop(name, None)
            result[name] = safe
    return result


def _serialize(styles):
    return ";".join(f"{key}:{value}" for key, value in styles.items())


def safe_style(raw: str) -> str:
    """Rebuild declarations from recognized value grammars, never pass through CSS."""
    return _serialize(parse_style(raw))


def _qt_length(value, size):
    m = _LENGTH.fullmatch(value)
    if m and m[2] in ("em", "rem", "pt"):
        return f"{round(float(m[1]) * (4/3 if m[2] == 'pt' else size))}px"
    return value


def _qt_style(tag, styles, out, size):
    for key, value in styles.items():
        if key == "font-size" and value.endswith("%"):
            styles[key] = f"{max(4, round(size * float(value[:-1]) / 100))}px"
        elif key != "font-family":
            styles[key] = " ".join(_qt_length(word, size) for word in value.split())
    if styles.get("text-align") in _ALIGN:
        out["align"] = styles.pop("text-align")
    if tag in _SIZED_TAGS:
        for prop in ("width", "height"):
            if prop in styles and styles[prop] != "auto":
                out[prop] = styles.pop(prop).removesuffix("px")
    if tag in {"td", "th"}:
        # In QTextDocument an inline style on a cell clears its inherited border.
        if styles.get("vertical-align") in _VALIGN:
            out["valign"] = styles.pop("vertical-align")
        if "background-color" in styles and not styles["background-color"].startswith("rgba"):
            out["bgcolor"] = styles.pop("background-color")
        if styles and "border" not in styles:
            return {"border": "1px solid #9ba8a7", **styles}
    return styles


def styled_attrs(tag: str, attrs: dict[str, str], *, qt: bool, size: int) -> dict[str, str]:
    """Return safe layout attributes only. Links and media sources are handled separately."""
    tag = tag.lower()
    attrs = {k.lower(): v.strip() for k, v in attrs.items() if v and len(v) <= 4096}
    out = {}
    styles = parse_style(attrs.get("style", ""))
    if title := attrs.get("title"):
        title = " ".join(title.split())[:1024]
        # QToolTip can interpret a decoded title as a second rich-text document.
        out["title"] = title.replace("<", "＜").replace(">", "＞") if qt else title
    if re.fullmatch(r"[\w.:-]{1,128}", attrs.get("id", "")):
        out["id"] = attrs["id"]
    if tag in {"pre", "code"}:
        for token in attrs.get("class", "").split():
            if re.fullmatch(r"(?:language|lang)-[\w.+#-]{1,48}", token):
                out["class"] = token
                break
    if (align := attrs.get("align", "").lower()) in _ALIGN:
        out["align"] = align
    if tag in {"td", "th", "tr", "thead", "tbody", "tfoot"}:
        if (valign := attrs.get("valign", "").lower()) in _VALIGN:
            out["valign"] = valign
    if tag in _SIZED_TAGS:
        for key in ("width", "height"):
            if value := _length(attrs.get(key, "").lower(), 4096, minimum=1, percent=100):
                if value.endswith(("px", "%")):
                    out[key] = value.removesuffix("px")
                else:
                    styles.setdefault(key, value)
    if tag == "font":
        if family := _family(attrs.get("face", "")):
            styles.setdefault("font-family", family)
        face_size = attrs.get("size", "")
        if re.fullmatch(r"[1-7]|[+-][0-6]", face_size):
            n = int(face_size) + (3 if face_size[0] in "+-" else 0)
            pixels = round(size * _FONT_SCALE[max(1, min(n, 7)) - 1])
            styles.setdefault("font-size", f"{pixels}px")
    for attr, key in (("color", "color"), ("bgcolor", "background-color")):
        if color := _color(attrs.get(attr, "").lower()):
            styles.setdefault(key, color)
    for key, (minimum, maximum) in _INTEGERS.get(tag, {}).items():
        value = attrs.get(key, "")
        if re.fullmatch("[0-9]{1,3}", value) and minimum <= int(value) <= maximum:
            out[key] = str(int(value))
    if tag in {"ol", "ul", "li"}:
        if attrs.get("type") in {"1", "a", "A", "i", "I", "circle", "square", "disc"}:
            out["type"] = attrs["type"]
        key = "value" if tag == "li" else "start"
        if tag != "ul" and re.fullmatch(r"-?[0-9]{1,6}", attrs.get(key, "")):
            out[key] = attrs[key]
    if qt:
        styles = _qt_style(tag, styles, out, size)
    if styles:
        out["style"] = _serialize(styles)
    return out
