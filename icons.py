"""Resolution-independent artwork for the window and controls."""
from functools import lru_cache

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer


PATHS = {
    "pages": "M8 3H16L21 8V18H8ZM16 3V8H21M3 7V22H16M11 11H17M11 14H15",
    "git": "M6 8V16M6 19A3 3 0 1 0 6 13A3 3 0 1 0 6 19M6 3A2.5 2.5 0 1 0 6 8A2.5 2.5 0 1 0 6 3M18 3A2.5 2.5 0 1 0 18 8A2.5 2.5 0 1 0 18 3M18 8Q18 16 9 16",
    "star": "M12 2L15.1 8.5L22 9.5L17 14.4L18.2 21.4L12 18L5.8 21.4L7 14.4L2 9.5L8.9 8.5Z",
    "trash": "M3 6H21M9 6V3H15V6M5 6L6 21H18L19 6M10 10V17M14 10V17",
    "more": "M4 12H4.3M12 12H12.3M20 12H20.3",
    "down": "M5 9L12 16L19 9",
    "refresh": "M20 4V10H14M4 20V14H10M4 10A8 8 0 0 1 19 8L20 10M20 14A8 8 0 0 1 5 16L4 14",
    "external": "M9 5H5Q3 5 3 7V19Q3 21 5 21H17Q19 21 19 19V15M13 3H21V11M21 3L10 14",
    "collapse": "M11 5L4 12L11 19M20 5L13 12L20 19",
    "expand": "M4 5L11 12L4 19M13 5L20 12L13 19",
    "new": "M12 5V19M5 12H19",
    "open": "M3 17V6Q3 4 5 4H10L13 7H19Q21 7 21 9M3 19L6 11H22L19 19Q18.5 20 17 20H5Q3 20 3 19Z",
    "save": "M4 5Q4 3 6 3H16L21 8V19Q21 21 19 21H5Q3 21 3 19V5ZM8 21V14H16V21M8 3V9H15V3",
    "file": "M6 3H14L19 8V20Q19 21 18 21H6Q5 21 5 20V4Q5 3 6 3ZM13 3V9H19M8 13H15M8 17H13",
    "outline": "M8 5H20M8 12H17M8 19H20M3 5H4M3 12H4M3 19H4",
    "find": "M17 10.5A6.8 6.8 0 1 1 3.4 10.5A6.8 6.8 0 1 1 17 10.5ZM15.5 15.5L21 21",
    "edit": "M4 16L16 4Q17.5 2.5 19 4L20 5Q21.5 6.5 20 8L8 20L3 21ZM14 6L18 10M13 20H21",
    "source": "M7 6L1.5 12L7 18M17 6L22.5 12L17 18M14 4L10 20",
    "read": "M12 6Q7 3 2 5V19Q7 17 12 20Q17 17 22 19V5Q17 3 12 6V20",
    "focus": "M4 9V4H9M15 4H20V9M20 15V20H15M9 20H4V15M8 12H16",
    "moon": "M20.8 14.3A9 9 0 0 1 9.7 3.2A8.5 8.5 0 0 0 20.8 14.3Z",
    "sun": "M17 12A5 5 0 1 1 7 12A5 5 0 1 1 17 12M12 1V3M12 21V23M1 12H3M21 12H23M4 4L5.5 5.5M18.5 18.5L20 20M20 4L18.5 5.5M5.5 18.5L4 20",
    "check": "M4 12L9.5 17.5L20 6.5",
    "history": "M3 4V10H9M3 10A9 9 0 1 1 4.5 17M12 7V12L16 14",
    "help": "M21 12A9 9 0 1 1 3 12A9 9 0 1 1 21 12M9 9A3 3 0 1 1 14 11.3Q12 12.5 12 14M12 17H12.1",
}


@lru_cache(maxsize=128)
def icon(name: str, color: str = "#16786c", size: int = 18) -> QIcon:
    if name == "logo":
        body = """<rect width="24" height="24" rx="6" fill="#14796c"/>
        <path fill="#fff" d="M4 20C7 16 5 9 11 7L21 3L18 11L13 13L17 13Q15 17 8 17L19 5Z"/>"""
    else:
        body = (f'<path stroke="{color}" fill="none" stroke-width="1.8" '
                f'stroke-linecap="round" stroke-linejoin="round" d="{PATHS[name]}"/>')
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{body}</svg>'
    renderer = QSvgRenderer(svg.encode())
    result = QIcon()
    for factor in (1, 2, 3):
        pm = QPixmap(size * factor, size * factor)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        renderer.render(painter)
        painter.end()
        pm.setDevicePixelRatio(factor)
        result.addPixmap(pm)
    return result
