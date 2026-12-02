"""Responsive HTML and dependency-free grayscale PNG rendering."""

from datetime import datetime
import ctypes
import html
import struct
import sys
import unicodedata
import zlib
from zoneinfo import ZoneInfo
from typing import Dict, List, Optional, Sequence, Tuple

from .model import Snapshot


STATUS_LABELS = {
    "offline": "OFFLINE",
    "idle": "IDLE",
    "working": "WORKING",
    "waiting_approval": "ACTION NEEDED",
    "done": "DONE",
    "failed": "FAILED",
    "stale": "STALE",
}

# Fixed PW4 body regions. Coordinates are relative to the 1072 x 1376 Mac
# frame below the Kindle-local 72-pixel control bar.
PW4_REGION_RECTS = {
    "hero": (0, 0, 1072, 260),
    "tasks": (0, 260, 620, 1040),
    "usage": (620, 260, 452, 530),
    "pet-label": (620, 790, 452, 38),
    "footer": (620, 1300, 452, 76),
}


def _display_time(value: datetime) -> str:
    return value.astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M %Z")


def _shanghai_time(value: Optional[datetime] = None) -> datetime:
    if value is None:
        return datetime.now(ZoneInfo("Asia/Shanghai"))
    if value.tzinfo is None:
        raise ValueError("display clock must be timezone-aware")
    return value.astimezone(ZoneInfo("Asia/Shanghai"))


def clock_revision(value: Optional[datetime] = None) -> str:
    """Return the minute bucket used by the native clock strip."""
    return _shanghai_time(value).strftime("%Y%m%d%H%M")


def render_html(snapshot: Snapshot) -> bytes:
    state_class = html.escape(snapshot.status, quote=True)
    label = STATUS_LABELS[snapshot.status]
    project = html.escape(snapshot.project)
    title = html.escape(snapshot.title)
    tests = html.escape(snapshot.tests)
    updated = html.escape(_display_time(snapshot.updated_at))
    freshness = html.escape(snapshot.freshness.upper())
    source = html.escape(snapshot.source)
    session_items = "".join(
        '<li class="session %s"><span class="session-state">%s</span>'
        '<strong>%s</strong> <span class="task">%s · #%s</span><br>'
        '<span class="session-name">%s</span><br>%s<br>'
        '<span class="session-metadata">MODEL %s · MODE %s · TOOL %s · SUBAGENTS %d · START %d · STOP %d%s</span></li>'
        % (
            html.escape(session.status, quote=True),
            html.escape(STATUS_LABELS[session.status]),
            html.escape(session.project),
            html.escape(_source_short(session.source)),
            html.escape(session.task),
            html.escape(session.name),
            html.escape(session.title),
            html.escape(session.model or "--"),
            html.escape(session.permission_mode or "--"),
            html.escape(session.tool_name or "--"),
            session.subagent_count,
            session.subagent_started,
            session.subagent_stopped,
            (
                " · TYPES " + html.escape(" / ".join(session.subagent_types))
                if session.subagent_types
                else ""
            ),
        )
        for session in snapshot.sessions
    )
    if not session_items:
        session_items = '<li class="session idle"><span class="session-state">IDLE</span><strong>No active tasks</strong></li>'
    if snapshot.overflow:
        session_items += '<li class="session overflow">+%d MORE TASKS</li>' % snapshot.overflow
    if len(snapshot.sources) >= 2:
        account_lines = []
        for item in snapshot.sources:
            account = item.account
            if account:
                quota = []
                if account.primary:
                    quota.append("5H %d%%" % account.primary.remaining_percent)
                if account.secondary:
                    quota.append("WEEK %d%%" % account.secondary.remaining_percent)
                detail = "%s · %s · %s" % (
                    account.email or "ACCOUNT",
                    account.plan_type.upper(),
                    " · ".join(quota) or account.freshness.upper(),
                )
            else:
                detail = "USAGE UNAVAILABLE"
            account_lines.append(
                "%s · %s · %s"
                % (_source_short(item.source), item.freshness.upper(), detail)
            )
        account_line = "<br>".join(html.escape(value) for value in account_lines)
    elif snapshot.account:
        account = snapshot.account
        quota = []
        if account.primary:
            quota.append("PRIMARY %d%%" % account.primary.remaining_percent)
        if account.secondary:
            quota.append("SECONDARY %d%%" % account.secondary.remaining_percent)
        account_line = "%s · %s · %s" % (
            html.escape(account.email or "ACCOUNT"),
            html.escape(account.plan_type.upper()),
            html.escape(" · ".join(quota) or account.freshness.upper()),
        )
    else:
        account_line = "ACCOUNT USAGE UNAVAILABLE"
    step_items = "".join(
        '<li class="step %s"><span class="mark">%s</span>%s</li>'
        % (
            html.escape(step.state, quote=True),
            {"done": "X", "active": ">", "failed": "!", "pending": " "}[
                step.state
            ],
            html.escape(step.label),
        )
        for step in snapshot.steps
    )
    if not step_items:
        step_items = '<li class="step pending"><span class="mark"> </span>No plan details</li>'

    document = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1">
<meta http-equiv="Cache-Control" content="no-store">
<title>Codex Panel</title>
<style>
html,body{height:100%%;margin:0;padding:0;background:#fff;color:#000;font-family:Arial,Helvetica,sans-serif}
.panel{box-sizing:border-box;min-height:100%%;min-height:100vh;padding:24px;padding:4vw;border:12px solid #000;border-width:2vw}
.top{font-size:20px;font-size:clamp(15px,3.2vw,30px);font-weight:bold;letter-spacing:.04em;border-bottom:3px solid #000;padding-bottom:1.5vh}
.fresh{float:right}.state{margin:3vh 0 2vh;padding:2vh 2vw;border:4px solid #000;text-align:center;font-size:64px;font-size:clamp(38px,12vw,100px);font-weight:900;line-height:1}
.waiting_approval .state,.failed .state,.offline .state{color:#fff;background:#000}
h1{margin:2vh 0 1vh;font-size:36px;font-size:clamp(25px,6vw,52px);line-height:1.08;overflow-wrap:anywhere}
.project{font-size:24px;font-size:clamp(16px,3.8vw,32px);font-weight:bold;text-transform:uppercase}
ul{list-style:none;padding:0;margin:2vh 0}.sessions{border-top:3px solid #000}.session{font-size:20px;font-size:clamp(15px,3.2vw,28px);line-height:1.2;padding:1.1vh 0;border-bottom:2px solid #000}.session-state{display:inline-block;min-width:9em;font-weight:900}.task{float:right}.session-metadata{color:#202020}.account{font-size:17px;font-size:clamp(13px,2.7vw,23px);font-weight:bold;padding:1vh 0}.step{font-size:22px;font-size:clamp(17px,3.8vw,32px);line-height:1.3;margin:1vh 0}.mark{display:inline-block;width:1.25em;height:1.25em;line-height:1.15em;margin-right:.5em;border:3px solid #000;text-align:center;font-weight:bold}.active .mark{color:#fff;background:#000}
.meta{margin-top:3vh;padding-top:1.5vh;border-top:3px solid #000;font-size:18px;font-size:clamp(13px,2.8vw,24px);line-height:1.45}.revision{float:right}.diag{display:none;margin-top:1vh;font-weight:bold}
@media(max-width:480px){.panel{padding:4vw;border-width:3vw}.fresh,.revision{float:none;display:block}.state{font-size:13vw}}
</style>
</head>
<body class="%s">
<div class="panel">
  <div class="top">CODEX PANEL · %s <span id="fresh" class="fresh">%s</span></div>
  <div id="state" class="state">%s</div>
  <div class="account">%s</div>
  <ul class="sessions">%s</ul>
  <div class="project">PRIMARY: %s</div>
  <h1>%s</h1>
  <ul class="steps">%s</ul>
  <div class="meta">TESTS: %s <span class="revision">REV %d</span><br>UPDATED: %s<div id="diag" class="diag"></div></div>
</div>
<script>
(function(){
  var current='%d';
  var lastOk=(new Date()).getTime();
  var clientOffline=false;
  var diagnostics=location.search.indexOf('diagnostics=1')>=0;
  function size(){var d=document.getElementById('diag');if(diagnostics&&d){d.style.display='block';d.innerHTML='VIEWPORT: '+(document.documentElement.clientWidth||window.innerWidth)+' x '+(document.documentElement.clientHeight||window.innerHeight);}}
  function offline(){var s=document.getElementById('state'),f=document.getElementById('fresh');clientOffline=true;document.body.className='offline';if(s){s.innerHTML='OFFLINE';}if(f){f.innerHTML='STALE';}}
  function poll(){var x=new XMLHttpRequest(),finished=false;function next(ok){if(finished){return;}finished=true;if(ok){lastOk=(new Date()).getTime();}else if((new Date()).getTime()-lastOk>=90000){offline();}setTimeout(poll,15000);}x.onreadystatechange=function(){if(x.readyState===4){if(x.status===200){if(clientOffline||x.responseText.replace(/\\s/g,'')!==current){location.reload(true);return;}next(true);}else{next(false);}}};x.open('GET','revision.txt?t='+(new Date().getTime()),true);x.timeout=5000;x.ontimeout=function(){next(false);};x.onerror=function(){next(false);};x.send(null);}
  size();setTimeout(poll,15000);
}());
</script>
</body>
</html>""" % (
        state_class,
        source,
        freshness,
        label,
        account_line,
        session_items,
        project,
        title,
        step_items,
        tests,
        snapshot.revision,
        updated,
        snapshot.revision,
    )
    return document.encode("utf-8")


# Compact 5x7 ASCII font. Unsupported glyphs are rendered as question marks.
_FONT: Dict[str, Sequence[str]] = {
    " ": ("00000",) * 7,
    "?": ("01110", "10001", "00001", "00010", "00100", "00000", "00100"),
    ".": ("00000", "00000", "00000", "00000", "00000", "00110", "00110"),
    ":": ("00000", "00100", "00100", "00000", "00100", "00100", "00000"),
    "-": ("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
    "_": ("00000", "00000", "00000", "00000", "00000", "00000", "11111"),
    "/": ("00001", "00010", "00010", "00100", "01000", "01000", "10000"),
    "[": ("01110", "01000", "01000", "01000", "01000", "01000", "01110"),
    "]": ("01110", "00010", "00010", "00010", "00010", "00010", "01110"),
    ">": ("10000", "01000", "00100", "00010", "00100", "01000", "10000"),
    "!": ("00100", "00100", "00100", "00100", "00100", "00000", "00100"),
    "%": ("11001", "11010", "00100", "01000", "10110", "00110", "00000"),
    "#": ("01010", "11111", "01010", "01010", "11111", "01010", "00000"),
    "+": ("00000", "00100", "00100", "11111", "00100", "00100", "00000"),
    "@": ("01110", "10001", "10111", "10101", "10111", "10000", "01111"),
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00010", "00100", "01000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "10000", "11110", "00001", "00001", "11110"),
    "6": ("01110", "10000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00001", "01110"),
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01111", "10000", "10000", "10000", "10000", "10000", "01111"),
    "D": ("11110", "10001", "10001", "10001", "10001", "10001", "11110"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01111", "10000", "10000", "10111", "10001", "10001", "01111"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("01110", "00100", "00100", "00100", "00100", "00100", "01110"),
    "J": ("00001", "00001", "00001", "00001", "10001", "10001", "01110"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "10101", "01010"),
    "X": ("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "Y": ("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
    "Z": ("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
}


class _CoreTextRenderer:
    """Draw Unicode into an existing grayscale buffer with macOS frameworks."""

    _UTF8 = 0x08000100

    def __init__(self) -> None:
        self.cf = ctypes.CDLL(
            "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
        )
        self.cg = ctypes.CDLL(
            "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
        )
        self.ct = ctypes.CDLL(
            "/System/Library/Frameworks/CoreText.framework/CoreText"
        )
        pointer = ctypes.c_void_p
        index = ctypes.c_long
        scalar = ctypes.c_double

        self.cf.CFStringCreateWithBytes.argtypes = [
            pointer,
            pointer,
            index,
            ctypes.c_uint32,
            ctypes.c_ubyte,
        ]
        self.cf.CFStringCreateWithBytes.restype = pointer
        self.cf.CFDictionaryCreate.argtypes = [
            pointer,
            ctypes.POINTER(pointer),
            ctypes.POINTER(pointer),
            index,
            pointer,
            pointer,
        ]
        self.cf.CFDictionaryCreate.restype = pointer
        self.cf.CFAttributedStringCreate.argtypes = [pointer, pointer, pointer]
        self.cf.CFAttributedStringCreate.restype = pointer
        self.cf.CFRelease.argtypes = [pointer]

        self.ct.CTFontCreateWithName.argtypes = [pointer, scalar, pointer]
        self.ct.CTFontCreateWithName.restype = pointer
        self.ct.CTLineCreateWithAttributedString.argtypes = [pointer]
        self.ct.CTLineCreateWithAttributedString.restype = pointer
        self.ct.CTLineGetTypographicBounds.argtypes = [
            pointer,
            ctypes.POINTER(scalar),
            ctypes.POINTER(scalar),
            ctypes.POINTER(scalar),
        ]
        self.ct.CTLineGetTypographicBounds.restype = scalar
        self.ct.CTLineDraw.argtypes = [pointer, pointer]

        self.cg.CGColorSpaceCreateDeviceGray.restype = pointer
        self.cg.CGBitmapContextCreate.argtypes = [
            pointer,
            ctypes.c_size_t,
            ctypes.c_size_t,
            ctypes.c_size_t,
            ctypes.c_size_t,
            pointer,
            ctypes.c_uint32,
        ]
        self.cg.CGBitmapContextCreate.restype = pointer
        self.cg.CGContextSetGrayFillColor.argtypes = [pointer, scalar, scalar]
        self.cg.CGContextSetTextPosition.argtypes = [pointer, scalar, scalar]
        self.cg.CGColorSpaceRelease.argtypes = [pointer]
        self.cg.CGContextRelease.argtypes = [pointer]
        self.font_attribute = pointer.in_dll(
            self.ct, "kCTFontAttributeName"
        ).value

    def _string(self, value: str):
        encoded = value.encode("utf-8")
        storage = ctypes.create_string_buffer(encoded)
        reference = self.cf.CFStringCreateWithBytes(
            None, storage, len(encoded), self._UTF8, 0
        )
        return reference

    def draw(
        self,
        canvas: "Canvas",
        x: int,
        y: int,
        value: str,
        scale: int,
        color: int,
    ) -> bool:
        references = []
        color_space = None
        context = None
        try:
            font_name = self._string("Hiragino Sans GB")
            references.append(font_name)
            if not font_name:
                return False
            font = self.ct.CTFontCreateWithName(font_name, float(7 * scale), None)
            references.append(font)
            if not font:
                return False
            keys = (ctypes.c_void_p * 1)(self.font_attribute)
            values = (ctypes.c_void_p * 1)(font)
            attributes = self.cf.CFDictionaryCreate(
                None, keys, values, 1, None, None
            )
            references.append(attributes)
            if not attributes:
                return False
            text = self._string(value.upper())
            references.append(text)
            if not text:
                return False
            attributed = self.cf.CFAttributedStringCreate(None, text, attributes)
            references.append(attributed)
            if not attributed:
                return False
            line = self.ct.CTLineCreateWithAttributedString(attributed)
            references.append(line)
            if not line:
                return False

            buffer_type = ctypes.c_ubyte * len(canvas.pixels)
            buffer = buffer_type.from_buffer(canvas.pixels)
            color_space = self.cg.CGColorSpaceCreateDeviceGray()
            if not color_space:
                return False
            context = self.cg.CGBitmapContextCreate(
                buffer,
                canvas.width,
                canvas.height,
                8,
                canvas.width,
                color_space,
                0,
            )
            if not context:
                return False
            ascent = ctypes.c_double()
            descent = ctypes.c_double()
            leading = ctypes.c_double()
            self.ct.CTLineGetTypographicBounds(
                line,
                ctypes.byref(ascent),
                ctypes.byref(descent),
                ctypes.byref(leading),
            )
            gray = max(0.0, min(1.0, color / 255.0))
            self.cg.CGContextSetGrayFillColor(context, gray, 1.0)
            baseline = canvas.height - y - ascent.value
            self.cg.CGContextSetTextPosition(context, float(x), baseline)
            self.ct.CTLineDraw(line, context)
            return True
        except (AttributeError, OSError, TypeError, ValueError):
            return False
        finally:
            if context:
                self.cg.CGContextRelease(context)
            if color_space:
                self.cg.CGColorSpaceRelease(color_space)
            for reference in reversed(references):
                if reference:
                    self.cf.CFRelease(reference)


try:
    _SYSTEM_TEXT = _CoreTextRenderer() if sys.platform == "darwin" else None
except (AttributeError, OSError, TypeError, ValueError):
    _SYSTEM_TEXT = None


class Canvas:
    def __init__(self, width: int, height: int) -> None:
        self.width = width
        self.height = height
        self.pixels = bytearray([255]) * (width * height)

    def rect(self, x: int, y: int, width: int, height: int, color: int = 0) -> None:
        left, top = max(0, x), max(0, y)
        right, bottom = min(self.width, x + width), min(self.height, y + height)
        if left >= right or top >= bottom:
            return
        row = bytes([color]) * (right - left)
        for py in range(top, bottom):
            start = py * self.width + left
            self.pixels[start : start + len(row)] = row

    def line(
        self, x0: int, y0: int, x1: int, y1: int, width: int = 1, color: int = 0
    ) -> None:
        dx = abs(x1 - x0)
        sx = 1 if x0 < x1 else -1
        dy = -abs(y1 - y0)
        sy = 1 if y0 < y1 else -1
        error = dx + dy
        while True:
            self.rect(x0 - width // 2, y0 - width // 2, width, width, color)
            if x0 == x1 and y0 == y1:
                break
            doubled = 2 * error
            if doubled >= dy:
                error += dy
                x0 += sx
            if doubled <= dx:
                error += dx
                y0 += sy

    def disk(self, cx: int, cy: int, radius: int, color: int = 0) -> None:
        radius_squared = radius * radius
        for y in range(cy - radius, cy + radius + 1):
            extent = int(max(0, radius_squared - (y - cy) ** 2) ** 0.5)
            self.rect(cx - extent, y, extent * 2 + 1, 1, color)

    def upper_ring(
        self, cx: int, cy: int, inner: int, outer: int, color: int = 0
    ) -> None:
        inner_squared = inner * inner
        outer_squared = outer * outer
        for y in range(cy - outer, cy + 1):
            for x in range(cx - outer, cx + outer + 1):
                distance = (x - cx) ** 2 + (y - cy) ** 2
                if inner_squared <= distance <= outer_squared:
                    self.rect(x, y, 1, 1, color)

    def text(self, x: int, y: int, value: str, scale: int, color: int = 0) -> None:
        upper = value.upper()
        if (
            any(char not in _FONT for char in upper)
            and _SYSTEM_TEXT is not None
            and _SYSTEM_TEXT.draw(self, x, y, value, scale, color)
        ):
            return
        cursor = x
        for char in upper:
            glyph = _FONT.get(char, _FONT["?"])
            for gy, bits in enumerate(glyph):
                for gx, bit in enumerate(bits):
                    if bit == "1":
                        self.rect(cursor + gx * scale, y + gy * scale, scale, scale, color)
            cursor += 6 * scale

    def dynamic_text(
        self, x: int, y: int, value: str, scale: int, color: int = 0
    ) -> None:
        """Render every dynamic title through one proportional font path."""
        if (
            _SYSTEM_TEXT is not None
            and _SYSTEM_TEXT.draw(self, x, y, value, scale, color)
        ):
            return
        self.text(x, y, value, scale, color)


def _cell_width(value: str) -> int:
    width = 0
    for char in value:
        if unicodedata.combining(char):
            continue
        width += 2 if unicodedata.east_asian_width(char) in {"W", "F"} else 1
    return width


def _fit(value: str, max_chars: int) -> str:
    if _cell_width(value) <= max_chars:
        return value
    target = max(0, max_chars - 1)
    fitted = ""
    for char in value:
        candidate = fitted + char
        if _cell_width(candidate) > target:
            break
        fitted = candidate
    return fitted + "." if max_chars > 0 else ""


def _wrap(value: str, max_chars: int, max_lines: int = 2) -> List[str]:
    words = value.split()
    if not words:
        return [""]
    lines: List[str] = []
    current = ""
    for word in words:
        candidate = word if not current else current + " " + word
        if _cell_width(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
            if len(lines) == max_lines:
                break
    if current and len(lines) < max_lines:
        lines.append(current)
    if len(lines) == max_lines and " ".join(lines) != " ".join(words):
        lines[-1] = _fit(lines[-1], max_chars)
    return [_fit(line, max_chars) for line in lines]


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def _render_compact_png(snapshot: Snapshot, width: int, height: int) -> bytes:
    canvas = Canvas(width, height)
    margin = max(12, min(width, height) // 32)
    border = max(3, min(width, height) // 120)
    canvas.rect(0, 0, width, border)
    canvas.rect(0, height - border, width, border)
    canvas.rect(0, 0, border, height)
    canvas.rect(width - border, 0, border, height)

    small = max(2, min(width // 180, height // 260))
    medium = max(3, min(width // 120, height // 170))
    large = max(5, min(width // 65, height // 100))
    header = "CODEX PANEL / " + snapshot.source
    canvas.text(margin, margin, _fit(header, max(1, (width - 2 * margin) // (6 * small) - 9)), small)
    revision = "REV %d" % snapshot.revision
    canvas.text(width - margin - len(revision) * 6 * small, margin, revision, small)
    rule_y = margin + 9 * small
    canvas.rect(margin, rule_y, width - 2 * margin, border)

    label = STATUS_LABELS[snapshot.status]
    state_y = rule_y + margin
    state_height = 11 * large
    if snapshot.status in {"waiting_approval", "failed", "offline"}:
        canvas.rect(margin, state_y, width - 2 * margin, state_height, 0)
        color = 255
    else:
        canvas.rect(margin, state_y, width - 2 * margin, border, 0)
        canvas.rect(margin, state_y + state_height - border, width - 2 * margin, border, 0)
        canvas.rect(margin, state_y, border, state_height, 0)
        canvas.rect(width - margin - border, state_y, border, state_height, 0)
        color = 0
    max_state_chars = max(1, (width - 4 * margin) // (6 * large))
    fitted_label = _fit(label, max_state_chars)
    state_x = (width - len(fitted_label) * 6 * large) // 2
    canvas.text(state_x, state_y + 2 * large, fitted_label, large, color)

    y = state_y + state_height + margin
    max_medium_chars = max(1, (width - 2 * margin) // (6 * medium))
    max_small_chars = max(1, (width - 2 * margin) // (6 * small))
    if snapshot.account:
        account = snapshot.account
        account_text = account.email or "ACCOUNT"
        if account.plan_type:
            account_text += " / " + account.plan_type
        canvas.text(margin, y, _fit(account_text, max_small_chars), small)
        y += 9 * small
        quota = []
        if account.primary:
            quota.append("PRIMARY %d%%" % account.primary.remaining_percent)
        if account.secondary:
            quota.append("SECONDARY %d%%" % account.secondary.remaining_percent)
        canvas.text(margin, y, _fit(" / ".join(quota) or "USAGE UNAVAILABLE", max_small_chars), small)
    else:
        canvas.text(margin, y, "ACCOUNT USAGE UNAVAILABLE", small)
    y += 11 * small
    canvas.rect(margin, y, width - 2 * margin, border)
    y += 4 * small

    sessions = snapshot.sessions
    if not sessions:
        canvas.text(margin, y, "NO ACTIVE TASKS", medium)
        y += 10 * medium
    else:
        session_scale = small if len(sessions) > 2 else medium
        session_chars = max(1, (width - 2 * margin) // (6 * session_scale))
        for session in sessions:
            if y + 18 * session_scale >= height - margin - 16 * small:
                break
            prefix = "%s #%s %s" % (
                STATUS_LABELS[session.status],
                session.task,
                session.project,
            )
            canvas.text(margin, y, _fit(prefix, session_chars), session_scale)
            y += 8 * session_scale
            canvas.text(margin, y, _fit(session.title, session_chars), session_scale)
            y += 10 * session_scale
            canvas.rect(margin, y, width - 2 * margin, max(1, border // 2))
            y += 3 * session_scale
        if snapshot.overflow and y + 8 * small < height - margin - 16 * small:
            canvas.text(margin, y, "+%d MORE TASKS" % snapshot.overflow, small)

    # The native Kindle client overlays locally animated pet frames here. The
    # Mac frame intentionally keeps this rectangle white to prevent ghosted
    # panel text from bleeding through the A2 refresh region.
    if width >= 700 and height >= 900:
        pet_width = min(384, width // 2)
        pet_height = min(416, height // 3)
        canvas.rect(width - border - pet_width, height - border - pet_height, pet_width, pet_height, 255)

    footer_y = height - margin - 16 * small
    canvas.rect(margin, footer_y, width - 2 * margin, border)
    canvas.text(margin, footer_y + 3 * small, _fit("TESTS: " + snapshot.tests, max_small_chars), small)
    canvas.text(margin, footer_y + 12 * small, _fit("UPDATED: " + _display_time(snapshot.updated_at), max_small_chars), small)

    scanlines = b"".join(
        b"\x00" + bytes(canvas.pixels[row * width : (row + 1) * width])
        for row in range(height)
    )
    signature = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return signature + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", zlib.compress(scanlines, 9)) + _png_chunk(b"IEND", b"")


_HEADLINES = {
    "idle": "ALL CAUGHT UP",
    "working": "CODEX AT WORK",
    "waiting_approval": "ACTION REQUIRED",
    "done": "TURN COMPLETE",
    "failed": "TASK FAILED",
    "offline": "CONNECTION LOST",
    "stale": "STATUS STALE",
}

_WEEKDAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")

# Keep the task identity hierarchy at full black. Supporting execution details
# use one dark gray so they remain readable on PW4 without competing with the
# status, project, and session name.
_TASK_PRIMARY_INK = 0
_TASK_SECONDARY_INK = 32


def _encode_canvas(canvas: Canvas) -> bytes:
    scanlines = b"".join(
        b"\x00" + bytes(canvas.pixels[row * canvas.width : (row + 1) * canvas.width])
        for row in range(canvas.height)
    )
    signature = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", canvas.width, canvas.height, 8, 0, 0, 0, 0)
    return signature + _png_chunk(b"IHDR", ihdr) + _png_chunk(
        b"IDAT", zlib.compress(scanlines, 9)
    ) + _png_chunk(b"IEND", b"")


def _outline(canvas: Canvas, x: int, y: int, width: int, height: int, line: int = 3) -> None:
    canvas.rect(x, y, width, line)
    canvas.rect(x, y + height - line, width, line)
    canvas.rect(x, y, line, height)
    canvas.rect(x + width - line, y, line, height)


def _right_text(canvas: Canvas, right: int, y: int, value: str, scale: int, color: int = 0) -> None:
    text = value.upper()
    canvas.text(right - _cell_width(text) * 6 * scale, y, text, scale, color)


def _center_text(
    canvas: Canvas, center: int, y: int, value: str, scale: int, color: int = 0
) -> None:
    text = value.upper()
    canvas.text(center - (_cell_width(text) * 6 * scale) // 2, y, text, scale, color)


def _quota_label(window_minutes: Optional[int], fallback: str) -> str:
    if window_minutes == 300:
        return "5H"
    if window_minutes == 10080:
        return "WEEK"
    if window_minutes and window_minutes % 1440 == 0:
        return "%dD" % (window_minutes // 1440)
    return fallback


def _reset_label(resets_at: Optional[int], include_weekday: bool) -> str:
    if resets_at is None:
        return ""
    try:
        reset = datetime.fromtimestamp(resets_at, ZoneInfo("Asia/Shanghai"))
    except (OverflowError, OSError, ValueError):
        return ""
    if include_weekday:
        return "%s %02d:%02d" % (
            _WEEKDAYS[reset.weekday()],
            reset.hour,
            reset.minute,
        )
    return "%02d:%02d" % (reset.hour, reset.minute)


def _draw_quota(
    canvas: Canvas, x: int, y: int, width: int, label: str, remaining: int
) -> int:
    remaining = max(0, min(100, remaining))
    canvas.text(x, y, label, 3)
    _right_text(canvas, x + width, y - 4, "%d%%" % remaining, 5)
    bar_y = y + 50
    _outline(canvas, x, bar_y, width, 25, 3)
    inner_width = width - 10
    canvas.rect(x + 5, bar_y + 5, int(inner_width * remaining / 100.0), 15)
    return bar_y + 44


def _draw_clock_footer(
    canvas: Canvas,
    x: int,
    y: int,
    width: int,
    height: int,
    snapshot: Snapshot,
    now: Optional[datetime] = None,
) -> None:
    current = _shanghai_time(now)
    canvas.rect(x, y, width, 4)
    clock_text = "%02d/%02d %s %02d:%02d" % (
        current.month,
        current.day,
        _WEEKDAYS[current.weekday()],
        current.hour,
        current.minute,
    )
    clock_scale = 5 if width >= 900 and height >= 90 else 3
    canvas.text(x, y + 24, clock_text, clock_scale)
    updated = snapshot.updated_at.astimezone(ZoneInfo("Asia/Shanghai"))
    right = x + width
    _right_text(canvas, right, y + 18, "UPDATED %02d:%02d" % (updated.hour, updated.minute), 2)
    _right_text(canvas, right, y + 55, snapshot.freshness.upper(), 3)


def render_clock_png(
    snapshot: Snapshot,
    width: int = 1008,
    height: int = 96,
    now: Optional[datetime] = None,
) -> bytes:
    canvas = Canvas(width, height)
    _draw_clock_footer(canvas, 0, 0, width, height, snapshot, now=now)
    return _encode_canvas(canvas)


def _draw_sun(canvas: Canvas, x: int, y: int) -> None:
    canvas.disk(x, y, 7)
    for x0, y0, x1, y1 in (
        (x, y - 17, x, y - 12),
        (x, y + 12, x, y + 17),
        (x - 17, y, x - 12, y),
        (x + 12, y, x + 17, y),
        (x - 12, y - 12, x - 8, y - 8),
        (x + 8, y - 8, x + 12, y - 12),
        (x - 12, y + 12, x - 8, y + 8),
        (x + 8, y + 8, x + 12, y + 12),
    ):
        canvas.line(x0, y0, x1, y1, 3)


def _fill_polygon(
    canvas: Canvas, points: Tuple[Tuple[int, int], ...], color: int = 0
) -> None:
    """Fill a small polygon without adding a raster dependency."""
    min_y = min(point[1] for point in points)
    max_y = max(point[1] for point in points)
    for scan_y in range(min_y, max_y + 1):
        intersections = []
        for index, first in enumerate(points):
            second = points[(index + 1) % len(points)]
            if first[1] == second[1]:
                continue
            low, high = sorted((first, second), key=lambda point: point[1])
            if not (low[1] <= scan_y < high[1]):
                continue
            ratio = (scan_y - low[1]) / float(high[1] - low[1])
            intersections.append(round(low[0] + ratio * (high[0] - low[0])))
        intersections.sort()
        for left, right in zip(intersections[::2], intersections[1::2]):
            canvas.rect(left, scan_y, right - left + 1, 1, color)


def _draw_wifi(canvas: Canvas, x: int, y: int, connected: bool) -> None:
    color = 0 if connected else 170
    _fill_polygon(
        canvas,
        (
            (x - 22, y - 11),
            (x - 16, y - 17),
            (x, y - 22),
            (x + 16, y - 17),
            (x + 22, y - 11),
            (x + 16, y - 5),
            (x, y - 11),
            (x - 16, y - 5),
        ),
        color,
    )
    _fill_polygon(
        canvas,
        (
            (x - 14, y),
            (x - 9, y - 5),
            (x, y - 8),
            (x + 9, y - 5),
            (x + 14, y),
            (x + 9, y + 5),
            (x, y + 1),
            (x - 9, y + 5),
        ),
        color,
    )
    _fill_polygon(
        canvas,
        ((x - 7, y + 10), (x, y + 4), (x + 7, y + 10), (x, y + 18)),
        color,
    )
    if not connected:
        canvas.line(x - 20, y - 17, x + 20, y + 17, 4)
        canvas.line(x + 20, y - 17, x - 20, y + 17, 4)


def _draw_battery(
    canvas: Canvas,
    x: int,
    y: int,
    level: int,
    charging: bool,
    include_dynamic: bool,
) -> None:
    level = max(0, min(100, level))
    _outline(canvas, x, y, 68, 26, 2)
    canvas.rect(x + 68, y + 7, 6, 12)
    if charging:
        _fill_polygon(
            canvas,
            (
                (x + 30, y + 3),
                (x + 13, y + 16),
                (x + 29, y + 13),
                (x + 24, y + 23),
                (x + 52, y + 8),
                (x + 35, y + 11),
            ),
        )
    elif include_dynamic:
        fill_width = int(58 * level / 100.0)
        if fill_width:
            canvas.rect(x + 5, y + 5, fill_width, 16)


def _control_clock(value: Optional[datetime]) -> str:
    current = _shanghai_time(value)
    return "%02d/%02d %s %02d:%02d" % (
        current.month,
        current.day,
        _WEEKDAYS[current.weekday()],
        current.hour,
        current.minute,
    )


def _draw_control_bar(
    canvas: Canvas,
    brightness: int,
    wifi_connected: bool,
    battery_level: int,
    charging: bool,
    now: Optional[datetime],
    include_dynamic: bool,
) -> None:
    brightness = max(0, min(24, brightness))
    battery_level = max(0, min(100, battery_level))
    canvas.text(22, 20, "KCP", 4)
    _draw_sun(canvas, 130, 34)
    canvas.text(163, 19, "-", 4)
    _outline(canvas, 200, 17, 480, 28, 3)
    if include_dynamic and brightness:
        canvas.rect(205, 22, int(470 * brightness / 24.0), 18)
    canvas.text(699, 19, "+", 4)
    if include_dynamic:
        canvas.text(724, 22, str(brightness), 3)
    _draw_wifi(canvas, 813, 35, wifi_connected)
    if include_dynamic:
        canvas.text(850, 22, "%d%%" % battery_level, 3)
    _draw_battery(canvas, 950, 21, battery_level, charging, include_dynamic)
    canvas.rect(0, 68, canvas.width, 4)


def _draw_usb_ssh_control_bar(
    canvas: Canvas,
    brightness: int,
    now: Optional[datetime],
    include_dynamic: bool,
) -> None:
    brightness = max(0, min(24, brightness))
    canvas.text(22, 20, "USB SSH", 3)
    if include_dynamic:
        canvas.text(115, 18, _control_clock(now), 4)
    _draw_sun(canvas, 514, 34)
    canvas.text(547, 19, "-", 4)
    _outline(canvas, 583, 17, 164, 28, 3)
    if include_dynamic and brightness:
        canvas.rect(588, 22, int(154 * brightness / 24.0), 18)
    canvas.text(765, 19, "+", 4)
    if include_dynamic:
        canvas.text(811, 22, str(brightness), 3)
    _draw_wifi(canvas, 894, 34, True)
    _outline(canvas, 948, 14, 92, 42, 3)
    canvas.text(959, 22, "EXIT", 3)
    canvas.rect(0, 68, canvas.width, 4)


def render_control_bar_png(
    width: int = 1072,
    height: int = 72,
    brightness: int = 12,
    wifi_connected: bool = True,
    battery_level: int = 86,
    charging: bool = True,
    now: Optional[datetime] = None,
    include_dynamic: bool = True,
) -> bytes:
    """Render the Kindle-owned top status and control bar."""
    if (width, height) != (1072, 72):
        raise ValueError("control bar must match the PW4 shell geometry")
    canvas = Canvas(width, height)
    _draw_control_bar(
        canvas,
        brightness,
        wifi_connected,
        battery_level,
        charging,
        now,
        include_dynamic,
    )
    return _encode_canvas(canvas)


def render_usb_ssh_control_bar_png(
    width: int = 1072,
    height: int = 72,
    brightness: int = 12,
    now: Optional[datetime] = None,
    include_dynamic: bool = True,
) -> bytes:
    """Render the local USB SSH maintenance controls."""
    if (width, height) != (1072, 72):
        raise ValueError("USB SSH control bar must match the PW4 shell geometry")
    canvas = Canvas(width, height)
    _draw_usb_ssh_control_bar(canvas, brightness, now, include_dynamic)
    return _encode_canvas(canvas)


def _turn_label(
    started_at: Optional[datetime], ended_at: Optional[datetime], now: datetime
) -> str:
    if started_at is None:
        return "TURN --"
    effective_end = ended_at or now
    minutes = max(0, int((effective_end - started_at).total_seconds() // 60))
    if minutes < 60:
        return "TURN %02dM" % minutes
    hours, remainder = divmod(minutes, 60)
    return "TURN %dH%02d" % (hours, remainder)


def _draw_session_card(
    canvas: Canvas,
    session,
    x: int,
    y: int,
    width: int,
    height: int,
    now: datetime,
    focused: bool = False,
) -> None:
    attention = session.status in {"waiting_approval", "failed"}
    _outline(canvas, x, y, width, height, 3)
    color = _TASK_PRIMARY_INK
    header_color = 255 if attention else 0
    if attention:
        canvas.rect(x, y, width, 50)
    if focused:
        canvas.rect(x + 7, y + 7, 8, height - 14)
    padding = 20
    status = STATUS_LABELS[session.status]
    canvas.text(x + padding, y + 13, status, 3, header_color)
    source_label = _source_short(session.source)
    _right_text(
        canvas,
        x + width - padding,
        y + 17,
        "%s #%s" % (source_label, session.task),
        2,
        header_color,
    )
    project_y = y + max(64, int(height * 0.24))
    project_scale = 3
    project_chars = max(1, (width - 2 * padding) // (6 * project_scale))
    canvas.text(
        x + padding,
        project_y,
        _fit(session.project, project_chars),
        project_scale,
        color,
    )
    name_y = y + max(102, int(height * 0.42))
    name_scale = 4
    name_chars = max(1, (width - 2 * padding) // (6 * name_scale))
    canvas.dynamic_text(
        x + padding,
        name_y,
        _fit(session.name, name_chars),
        name_scale,
        color,
    )
    metadata_y = y + max(140, int(height * 0.58))
    metadata_color = _TASK_SECONDARY_INK
    model = (session.model or "--").upper()
    permission_mode = (session.permission_mode or "--").upper()
    tool_name = (session.tool_name or "--").upper()
    canvas.text(
        x + padding,
        metadata_y,
        _fit("MODEL " + model, 23),
        2,
        metadata_color,
    )
    canvas.text(
        x + 320,
        metadata_y,
        _fit("MODE " + permission_mode, 18),
        2,
        metadata_color,
    )
    if height < 320:
        canvas.text(
            x + padding,
            metadata_y + 21,
            _fit("TOOL " + tool_name, 27),
            2,
            metadata_color,
        )
        _right_text(
            canvas,
            x + width - padding,
            metadata_y + 21,
            "SUBAGENTS %d" % session.subagent_count,
            2,
            metadata_color,
        )
    else:
        canvas.text(
            x + padding,
            metadata_y + 23,
            _fit("TOOL " + tool_name, 42),
            2,
            metadata_color,
        )
        subagents = "SUBAGENTS %d / START %d / STOP %d" % (
            session.subagent_count,
            session.subagent_started,
            session.subagent_stopped,
        )
        canvas.text(
            x + padding,
            metadata_y + 46,
            _fit(subagents, 42),
            2,
            metadata_color,
        )
        types = "TYPES " + (
            "/".join(value.upper() for value in session.subagent_types) or "--"
        )
        canvas.text(
            x + padding,
            metadata_y + 69,
            _fit(types, 42),
            2,
            metadata_color,
        )
    metric_y = y + height - 34
    canvas.text(
        x + padding,
        metric_y,
        _turn_label(session.turn_started_at, session.turn_ended_at, now),
        2,
        _TASK_SECONDARY_INK,
    )
    plan = (
        "PLAN %d/%d" % (session.plan_completed, session.plan_total)
        if session.plan_total
        else "PLAN --"
    )
    _right_text(
        canvas,
        x + width - padding,
        metric_y,
        plan,
        2,
        _TASK_SECONDARY_INK,
    )


_PW4_TASK_ZONE_TOP = 348
_PW4_TASK_ZONE_BOTTOM = 1276
_PW4_TASK_CARD_HEIGHTS = {1: 400, 2: 320, 3: 260, 4: 220}


def _pw4_task_layout(count: int) -> Tuple[int, Tuple[int, ...]]:
    visible_count = max(1, min(4, count))
    card_height = _PW4_TASK_CARD_HEIGHTS[visible_count]
    free = (
        _PW4_TASK_ZONE_BOTTOM
        - _PW4_TASK_ZONE_TOP
        - visible_count * card_height
    )
    spacing = free // (visible_count + 1)
    positions = tuple(
        _PW4_TASK_ZONE_TOP + spacing + index * (card_height + spacing)
        for index in range(visible_count)
    )
    return card_height, positions


def _draw_dashboard_footer(
    canvas: Canvas,
    snapshot: Snapshot,
    now: Optional[datetime],
) -> None:
    current = _shanghai_time(now)
    footer_y = canvas.height - 76
    canvas.rect(0, footer_y, canvas.width, 4)
    canvas.text(
        32,
        footer_y + 34,
        "%02d/%02d %s"
        % (current.month, current.day, _WEEKDAYS[current.weekday()]),
        2,
        32,
    )
    canvas.text(
        176,
        footer_y + 26,
        "%02d:%02d" % (current.hour, current.minute),
        3,
    )
    if snapshot.revision == 0:
        fallback_state = (
            "OFFLINE" if "offline" in snapshot.title.lower() else "STALE"
        )
        footer_status = "UPDATED -- / %s" % fallback_state
    else:
        updated = snapshot.updated_at.astimezone(ZoneInfo("Asia/Shanghai"))
        footer_status = "UPDATED %02d:%02d / %s" % (
            updated.hour,
            updated.minute,
            snapshot.freshness.upper(),
        )
    _right_text(
        canvas,
        canvas.width - 32,
        footer_y + 25,
        footer_status,
        2,
    )


def _aggregate_hero(snapshot: Snapshot, visual_status: str) -> tuple[str, str, str]:
    if snapshot.focus_task:
        focused = next(
            (item for item in snapshot.sessions if item.task == snapshot.focus_task),
            None,
        )
        return (
            STATUS_LABELS[visual_status],
            _HEADLINES[visual_status],
            "FOCUS #%s / %s / %s"
            % (
                snapshot.focus_task,
                snapshot.project,
                focused.name if focused else snapshot.title,
            ),
        )
    if not snapshot.sessions and visual_status in {"offline", "stale"}:
        return (
            STATUS_LABELS[visual_status],
            _HEADLINES[visual_status],
            "WAITING FOR A FRESH STATUS SOURCE",
        )
    counts = {status: 0 for status in STATUS_LABELS}
    for session in snapshot.sessions:
        counts[session.status] += 1
    if counts["waiting_approval"]:
        badge = "ACTION"
        headline = "%d NEEDS YOU" % counts["waiting_approval"]
    elif counts["failed"]:
        badge = "FAILED"
        headline = "%d FAILED" % counts["failed"]
    elif counts["working"]:
        badge = "ACTIVE"
        headline = "%d ACTIVE" % counts["working"]
    elif counts["offline"]:
        badge = "WARNING"
        headline = "%d OFFLINE" % counts["offline"]
    else:
        badge = "IDLE"
        headline = "ALL CAUGHT UP"
    detail = "%d WORKING / %d WAITING / %d RECENT" % (
        counts["working"],
        counts["waiting_approval"],
        counts["done"] + counts["failed"],
    )
    return badge, headline, detail


def _source_short(value: str) -> str:
    label = (value or "MAC").upper().split(".", 1)[0]
    return _fit(label or "MAC", 14)


def _draw_source_filters(
    canvas: Canvas,
    snapshot: Snapshot,
    x: int,
    y: int,
    width: int,
    height: int,
) -> None:
    sources = snapshot.sources[:2]
    if len(sources) < 2:
        return
    entries = [("all", "ALL", sum(item.task_count for item in sources))]
    entries.extend(
        (item.source, _source_short(item.source), item.task_count) for item in sources
    )
    cell_width = width // 3
    canvas.rect(x, y, width, 3)
    for index, (source, label, count) in enumerate(entries):
        cell_x = x + index * cell_width
        actual_width = width - index * cell_width if index == 2 else cell_width
        selected = snapshot.selected_source == source
        if selected:
            canvas.rect(cell_x, y + 3, actual_width, height - 3)
        if index:
            canvas.rect(cell_x, y, 2, height)
        text = "%s %d" % (label, count)
        text_width = len(text) * 12
        canvas.text(
            cell_x + max(10, (actual_width - text_width) // 2),
            y + 15,
            text,
            2,
            255 if selected else 0,
        )


def _draw_compact_account(
    canvas: Canvas,
    source,
    x: int,
    y: int,
    width: int,
) -> None:
    account = source.account
    canvas.text(x, y, _source_short(source.source), 3)
    freshness = source.freshness.upper()
    if source.freshness == "fresh" and account is not None:
        freshness = account.freshness.upper()
    _right_text(canvas, x + width, y + 6, freshness, 2)
    if account is None:
        canvas.text(x, y + 35, "USAGE UNAVAILABLE", 2)
        return
    account_line = "%s / %s" % (account.plan_type.upper(), account.email)
    canvas.text(x, y + 34, _fit(account_line, 31), 2)
    quota_y = y + 66
    for index, (window, fallback) in enumerate(
        ((account.primary, "5 HOURS"), (account.secondary, "WEEK"))
    ):
        row_y = quota_y + index * 76
        if window is None:
            canvas.text(x, row_y, fallback + " --", 2)
            continue
        canvas.text(x, row_y, _quota_label(window.window_minutes, fallback), 2)
        _right_text(canvas, x + width, row_y - 5, "%d%%" % window.remaining_percent, 3)
        track_y = row_y + 24
        _outline(canvas, x, track_y, width, 20, 2)
        fill = max(0, min(width - 8, (width - 8) * window.remaining_percent // 100))
        if fill:
            canvas.rect(x + 4, track_y + 4, fill, 12)
        reset = _reset_label(window.resets_at, index == 1)
        if reset:
            canvas.text(x, track_y + 25, "RESET " + reset, 2)


def _render_pw4_canvas(
    snapshot: Snapshot,
    width: int,
    height: int,
    now: Optional[datetime],
    task_page: int,
) -> Canvas:
    canvas = Canvas(width, height)
    margin = 32
    right = width - margin
    body_y = 72 if height >= 1448 else 0
    current = _shanghai_time(now)
    if body_y:
        _draw_control_bar(canvas, 12, True, 86, True, current, True)

    multi_source = len(snapshot.sources) >= 2
    if multi_source and snapshot.selected_source == "all":
        source = "ALL MACS"
    else:
        source = _fit(snapshot.source.upper(), 34)
    visual_status = (
        "stale"
        if snapshot.status == "offline" and "STALE" in snapshot.title.upper()
        else snapshot.status
    )
    pet_visual_status = snapshot.pet_status
    hero_y = body_y + 32
    hero_h = 210
    _outline(canvas, margin, hero_y, width - 2 * margin, hero_h, 4)
    hero_label = _fit(source + " / CODEX DESKTOP", 39)
    canvas.text(margin + 20, hero_y + 18, hero_label, 3)
    badge, headline, detail = _aggregate_hero(snapshot, visual_status)
    if multi_source:
        online = sum(item.freshness != "offline" for item in snapshot.sources)
        badge = "%d / %d ONLINE" % (online, len(snapshot.sources))
    badge_w = max(138, len(badge) * 18 + 36)
    badge_x = right - badge_w - 30
    _outline(canvas, badge_x, hero_y + 18, badge_w, 50, 3)
    canvas.text(badge_x + 18, hero_y + 29, badge, 3)
    canvas.text(margin + 20, hero_y + 72, _fit(headline, 21), 7)
    if (
        not snapshot.focus_task
        and not snapshot.sessions
        and visual_status not in {"offline", "stale"}
    ):
        detail = "NO ACTIVE TASKS"
    elif snapshot.focus_task and visual_status == "stale":
        detail = "LAST UPDATE IS GETTING OLD"
    elif snapshot.focus_task and visual_status == "offline":
        detail = "WAITING FOR A FRESH STATUS SOURCE"
    canvas.text(margin + 20, hero_y + (132 if multi_source else 148), _fit(detail, 52), 3)
    if multi_source:
        _draw_source_filters(
            canvas,
            snapshot,
            margin,
            hero_y + 164,
            width - 2 * margin,
            hero_h - 164,
        )

    left_x = margin
    left_w = 570
    right_x = 658
    right_w = right - right_x
    content_y = body_y + 284

    sessions = snapshot.sessions
    canvas.text(left_x, content_y, "TASKS %d" % (len(sessions) + snapshot.overflow), 4)
    if not sessions:
        card_y = body_y + 630
        card_h = 330
        _outline(canvas, left_x, card_y, left_w, card_h, 3)
        canvas.text(left_x + 28, card_y + 38, "READY", 7)
        canvas.text(left_x + 28, card_y + 150, "START A TASK ON YOUR MAC", 3)
        canvas.text(left_x + 28, card_y + 206, "IT WILL APPEAR HERE", 3)
    else:
        max_page = max(0, (len(sessions) - 1) // 4)
        page = max(0, min(task_page, max_page))
        visible = sessions[page * 4 : page * 4 + 4]
        card_h, card_positions = _pw4_task_layout(len(visible))
        if len(sessions) > 4:
            first = page * 4 + 1
            last = min(len(sessions), first + 3)
            _right_text(
                canvas,
                left_x + left_w,
                content_y + 2,
                "%d-%d/%d" % (first, last, len(sessions)),
                2,
                85,
            )
        for session, card_y in zip(visible, card_positions):
            _draw_session_card(
                canvas,
                session,
                left_x,
                body_y + card_y,
                left_w,
                card_h,
                current,
                focused=session.task == snapshot.focus_task,
            )

    canvas.text(right_x, content_y, "USAGE", 4)
    account_y = body_y + 348
    quota_y = body_y + 396
    if multi_source:
        for index, source_snapshot in enumerate(snapshot.sources[:2]):
            _draw_compact_account(
                canvas,
                source_snapshot,
                right_x,
                account_y + index * 216,
                right_w,
            )
    elif snapshot.account:
        account = snapshot.account
        account_line = "%s / %s" % (account.plan_type.upper(), account.email)
        canvas.text(right_x, account_y, _fit(account_line, 31), 2)
        if account.primary:
            quota_y = _draw_quota(
                canvas,
                right_x,
                quota_y,
                right_w,
                _quota_label(account.primary.window_minutes, "PRIMARY"),
                account.primary.remaining_percent,
            )
            reset = _reset_label(account.primary.resets_at, False)
            if reset:
                canvas.text(right_x, quota_y + 2, "RESET " + reset, 2)
                quota_y += 34
        if account.secondary:
            quota_y = _draw_quota(
                canvas,
                right_x,
                quota_y + 2,
                right_w,
                _quota_label(account.secondary.window_minutes, "SECONDARY"),
                account.secondary.remaining_percent,
            )
            reset = _reset_label(account.secondary.resets_at, True)
            if reset:
                canvas.text(right_x, quota_y + 2, "RESET " + reset, 2)
    else:
        canvas.text(right_x, account_y, "USAGE UNAVAILABLE", 3)

    canvas.text(
        right_x,
        body_y + (800 if multi_source else 783),
        "WUBAI / " + STATUS_LABELS[pet_visual_status],
        3,
    )
    # The Kindle client overlays a locally animated 384 x 416 pet here.
    canvas.rect(640, body_y + 828, 384, 416, 255)
    _draw_dashboard_footer(canvas, snapshot, current)
    return canvas


def _render_pw4_dashboard(
    snapshot: Snapshot,
    width: int,
    height: int,
    now: Optional[datetime],
    task_page: int,
) -> bytes:
    canvas = _render_pw4_canvas(snapshot, width, height, now, task_page)
    return _encode_canvas(canvas)


def _crop_canvas(canvas: Canvas, x: int, y: int, width: int, height: int) -> Canvas:
    if x < 0 or y < 0 or width <= 0 or height <= 0:
        raise ValueError("invalid crop rectangle")
    if x + width > canvas.width or y + height > canvas.height:
        raise ValueError("crop rectangle exceeds canvas")
    cropped = Canvas(width, height)
    for row in range(height):
        source = (y + row) * canvas.width + x
        target = row * width
        cropped.pixels[target : target + width] = canvas.pixels[
            source : source + width
        ]
    return cropped


def render_pw4_regions(
    snapshot: Snapshot,
    now: Optional[datetime] = None,
    task_page: int = 0,
) -> Dict[str, bytes]:
    """Render deterministic fixed regions from one consistent PW4 canvas."""
    canvas = _render_pw4_canvas(snapshot, 1072, 1376, now, task_page)
    return {
        name: _encode_canvas(_crop_canvas(canvas, *rectangle))
        for name, rectangle in PW4_REGION_RECTS.items()
    }


def render_png(
    snapshot: Snapshot,
    width: int,
    height: int,
    now: Optional[datetime] = None,
    task_page: int = 0,
) -> bytes:
    if width >= 900 and height >= 1200:
        return _render_pw4_dashboard(snapshot, width, height, now, task_page)
    return _render_compact_png(snapshot, width, height)
