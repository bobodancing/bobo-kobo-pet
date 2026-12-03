"""Render the browser-free Libra H2O view as a one-bit bitmap."""

from functools import lru_cache
from io import BytesIO
import json
from pathlib import Path
import re

from .kobo_ui import ROOT, pet_catalog
from .i18n import EN, ZH, localized_asset, tr

SIZE = (632, 840)
PETS = ("rice-mouse", "striped-mouse")
IDLE_VARIANTS = ("idle-body", "ears", "scratch", "sniff", "walk-a", "walk-b")
WORK_VARIANTS = ("work-reach", "work-pull", "work-ready", "work-press")
TOOLBAR_ASSET = "toolbar.pbm"
RECONNECT_ASSETS = ("desk-searching.pbm", "desk-disconnected.pbm")
ROOM_SCENES = ("ready", "approach", "opening", "study", "closing", "closed", "stretch", "rest")
ROOM_UI_ASSET = "room-ui.pbm"
BOBO_ROOM_ASSETS = tuple(f"room-bobo-{scene}.pbm" for scene in ROOM_SCENES)
BOBO_INSET = (205, 182, 187, 255)
REPLY_FONT = 23
REPLY_LINE_HEIGHT = 29
DIALOG_BOTTOM = 792
COMPACT_DIALOG_BOTTOM = 711
REPLY_BOTTOM = DIALOG_BOTTOM - 7
REPLY_RAIL_BOTTOM = REPLY_BOTTOM - 22
REPLY_TRAILING = "，。！？；：、）》】」』〕］…"
NOTE_TOP = 532
NOTE_WIDTH = 511
NOTE_LINE_HEIGHT = REPLY_FONT + 9
NOTE_ROWS = 1 + (REPLY_BOTTOM - NOTE_TOP - REPLY_FONT) // NOTE_LINE_HEIGHT
STATES = {
    "idle": ("待機", "我在這裡等你。"),
    "working": ("工作中", "Codex 正在處理任務。"),
    "waiting_approval": ("等你回覆", "有一件事需要你確認。"),
    "done": ("已完成", "Codex 已結束這輪任務。"),
    "failed": ("需處理", "執行遇到問題。"),
    "offline": ("離線", "暫時連不上工作台。"),
}
DEMO = {
    "idle": {},
    "working": {"message": "行情資料整理好了。我正在算費後績效。"},
    "waiting_approval": {"message": "有一段行情少了資料，等你決定怎麼處理。"},
    "done": {"message": "回測跑完了。費後績效與最大回撤已寫入報告，等你驗收。"},
}
DESK_TEXT_ASSETS = tuple(f"{PETS[1]}-{state}.pbm" for state in (*DEMO, "offline"))
FONT_FILES = (
    "C:/Windows/Fonts/msjh.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
)


@lru_cache(maxsize=8)
def _font(size):
    from PIL import ImageFont

    for path in FONT_FILES:
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    raise OSError("Microsoft JhengHei, PingFang or Noto Sans CJK is required.")


def _text_lines(draw, value, font, width):
    lines = []
    for paragraph in value.splitlines():
        line = ""
        for char in paragraph:
            if line and draw.textlength(line + char, font=font) > width:
                lines.append(line)
                line = char.lstrip()
            else:
                line += char
        lines.append(line)
    return lines


def _text_block(draw, value, x, y, size, width, max_lines):
    font = _font(size)
    lines = list(_readable_lines(draw, value, font, width))
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        while lines[-1] and draw.textlength(lines[-1] + "…", font=font) > width:
            lines[-1] = lines[-1][:-1]
        lines[-1] += "…"
    for line in lines:
        draw.text((x, y), line, fill=0, font=font, anchor="lt")
        y += size + 9
    return y


@lru_cache(maxsize=1)
def desk_note_lines(value):
    from PIL import Image, ImageDraw

    measure = ImageDraw.Draw(Image.new("1", (1, 1)))
    lines = _text_lines(measure, value, _font(REPLY_FONT), NOTE_WIDTH)
    if len(lines) > NOTE_ROWS:
        raise ValueError(f"便條在 Kobo 對話框最多顯示 {NOTE_ROWS} 行，請減少換行。")
    return tuple(lines)


def _readable_lines(draw, value, font, width):
    for paragraph in value.split("\n"):
        line = ""
        for word in re.findall(rf" +|(?:[!-~]+|.)[{REPLY_TRAILING}]*", paragraph):
            if line and draw.textlength(line + word, font=font) > width:
                yield line.rstrip()
                line = ""
            word = word if line else word.lstrip()
            if word and draw.textlength(word, font=font) > width:
                pieces = _text_lines(draw, word, font, width)
                yield from pieces[:-1]
                word = pieces[-1]
            line += word
        yield line.rstrip()


def reply_layout(payload, *, compact=False):
    from PIL import Image, ImageDraw

    data = json.loads(payload)
    body = data.get("reply_full")
    if not body or data.get("status") != "done":
        return None
    measure = ImageDraw.Draw(Image.new("1", (1, 1)))
    title = data.get("title") or tr(data.get("language", ZH), STATES["done"][1])
    top = 536 + 39 * min(2, sum(1 for _ in _readable_lines(measure, title, _font(30), 511)))
    bottom = COMPACT_DIALOG_BOTTOM - 7 if compact else REPLY_BOTTOM
    font = _font(REPLY_FONT)
    wide = tuple(_readable_lines(measure, body, font, 523))
    if (len(wide) - 1) * REPLY_LINE_HEIGHT + REPLY_FONT <= bottom - top:
        return top, (wide,)

    rows = 1 + (bottom - 18 - top - REPLY_FONT) // REPLY_LINE_HEIGHT
    lines = list(_readable_lines(measure, body, font, 491))
    pages, page = [], []
    for line in lines:
        if line or page:
            page.append(line)
        if len(page) == rows:
            if not page[-1]:
                page.pop()
            pages.append(tuple(page))
            page = []
    if page:
        pages.append(tuple(page))
    return top, tuple(pages)


def _draw_reply(draw, layout, index, bottom):
    top, pages = layout
    for row, line in enumerate(pages[index - 1]):
        draw.text((55, top + row * REPLY_LINE_HEIGHT), line, font=_font(REPLY_FONT), fill=0, anchor="lt")
    if len(pages) > 1:
        left = 572
        rail_bottom = bottom - 22
        height = rail_bottom - top
        thumb = max(12, height // len(pages))
        y = top + (height - thumb) * (index - 1) // (len(pages) - 1)
        draw.rounded_rectangle((left, top, left + 7, rail_bottom), radius=3, outline=0)
        draw.rounded_rectangle((left + 1, y, left + 6, y + thumb), radius=2, fill=0)
        draw.text((580, bottom - 1), f"{index} / {len(pages)}", font=_font(16), fill=0, anchor="rb")


def _idle_sprite(sprite, variant, pet_id):
    from PIL import Image, ImageDraw

    if variant == "walk-b":
        # Alternate the lifted paw while the other foot keeps its baseline.
        bounds = (90, 157, 124, 168) if pet_id == "rice-mouse" else (155, 140, 180, 152)
        left, top, right, bottom = bounds
        paw = sprite.crop(bounds).resize(
            (right - left, bottom - top - 5), Image.Resampling.NEAREST
        )
        sprite.paste((0, 0, 0, 0), bounds)
        sprite.paste(paw, (left, top))
        return sprite
    if variant == "sniff":
        leaning = Image.new("RGBA", sprite.size)
        direction = 1 if pet_id == "rice-mouse" else -1
        for y in range(sprite.height):
            drop = max(0, (145 - y) // 10)
            leaning.paste(sprite.crop((0, y, sprite.width, y + 1)),
                          (direction * (drop // 2), y + drop))
        return leaning
    if variant == "ears":
        tilted = Image.new("RGBA", sprite.size)
        for y in range(sprite.height):
            shift = min(6, max(0, (76 - y) // 7))
            tilted.paste(sprite.crop((0, y, sprite.width, y + 1)), (shift, y))
        return tilted
    if variant != "scratch":
        return sprite
    draw = ImageDraw.Draw(sprite)
    if pet_id == "rice-mouse":
        draw.ellipse((139, 94, 155, 111), fill="white", outline="black", width=2)
        draw.line((143, 97, 145, 101), fill="black", width=2)
        draw.line((131, 100, 127, 96), fill="black", width=2)
        draw.line((134, 95, 131, 90), fill="black", width=2)
    else:
        draw.rectangle((102, 90, 113, 101), fill="#aaaaaa", outline="black", width=3)
        draw.rectangle((88, 86, 91, 89), fill="black")
        draw.rectangle((93, 79, 96, 82), fill="black")
    return sprite


def _work_sprite(sprite, variant):
    from PIL import ImageDraw

    draw = ImageDraw.Draw(sprite)
    draw.rectangle((179, 100, 204, 124), fill=(0, 0, 0, 0))
    if variant == "work-ready":
        return sprite
    if variant == "work-press":
        draw.ellipse((149, 136, 168, 148), fill="white", outline="black", width=3)
        draw.line((174, 124, 175, 117), fill="black", width=3)
        draw.line((180, 125, 185, 121), fill="black", width=3)
        return sprite

    # Clear the keypad behind the original paw before moving it. The reaching
    # foreleg is drawn last so the paw stays in front of the calculator.
    draw.polygon([(139, 160), (152, 147), (163, 137), (168, 126), (208, 126),
                  (208, 167), (139, 167)], fill=(0, 0, 0, 0))
    offset = 20 if variant == "work-reach" else 10

    def keypad(points, color):
        draw.polygon([(x + offset, y) for x, y in points], fill=color)

    keypad(((137, 159), (171, 126), (207, 126), (207, 137), (196, 163), (191, 167),
            (137, 167)), "black")
    keypad(((141, 159), (173, 129), (203, 129), (183, 159)), "white")
    keypad(((169, 138), (176, 132), (197, 132), (192, 138)), "black")
    for x, y in ((165, 143), (174, 143), (183, 143), (159, 150), (168, 150),
                 (177, 150), (152, 156), (161, 156), (170, 156)):
        keypad(((x, y), (x + 4, y - 4), (x + 10, y - 4), (x + 6, y)), "black")
    wrist = 158 + offset
    foreleg = [(142, 128), (152, 130), (wrist - 7, 137), (wrist, 138)]
    draw.line(foreleg, fill="black", width=12, joint="curve")
    draw.line(foreleg, fill="white", width=6, joint="curve")
    draw.ellipse((wrist - 5, 134, wrist + 6, 143), fill="white", outline="black", width=2)
    return sprite


def _button(draw, bounds, text):
    left, top, right, bottom = bounds
    draw.rectangle(bounds, outline=0, width=2)
    draw.text(((left + right) // 2, (top + bottom) // 2), text,
              fill=0, font=_font(22), anchor="mm")


def _navigation(draw, y):
    timer_x, market_x, exit_x = 61, 134, 544
    draw.ellipse((timer_x - 13, y + 13, timer_x + 13, y + 39), outline=0, width=3)
    draw.line((timer_x - 5, y + 9, timer_x + 5, y + 9), fill=0, width=3)
    draw.line((timer_x, y + 9, timer_x, y + 14), fill=0, width=3)
    draw.line([(timer_x, y + 19), (timer_x, y + 26), (timer_x + 5, y + 29)],
              fill=0, width=3, joint="curve")
    draw.line([(market_x - 15, y + 13), (market_x - 15, y + 38), (market_x + 16, y + 38)],
              fill=0, width=3, joint="curve")
    draw.line([(market_x - 10, y + 31), (market_x - 3, y + 23),
               (market_x + 4, y + 28), (market_x + 14, y + 17)],
              fill=0, width=3, joint="curve")
    draw.line([(exit_x + 3, y + 20), (exit_x + 3, y + 13),
               (exit_x - 13, y + 13), (exit_x - 13, y + 39),
               (exit_x + 3, y + 39), (exit_x + 3, y + 33)],
              fill=0, width=3, joint="curve")
    draw.line((exit_x - 5, y + 26, exit_x + 15, y + 26), fill=0, width=3)
    draw.line([(exit_x + 10, y + 21), (exit_x + 15, y + 26), (exit_x + 10, y + 31)],
              fill=0, width=3, joint="curve")


def _monochrome(image):
    return image.point(lambda value: 255 if value >= 156 else 0, mode="1")


def _sprite_luminance(sprite, pet_id):
    luma = sprite.convert("L")
    if pet_id == "striped-mouse":
        pixels = luma.load()
        colors = sprite.load()
        # The native display is one-bit. Use a light ordered pattern for the
        # pink ear and tail fill while preserving the solid outline and glint.
        for y in range(sprite.height):
            for x in range((y * 2) % 4, sprite.width, 4):
                if colors[x, y] == BOBO_INSET:
                    pixels[x, y] = 0
    return luma


def _toolbar_image():
    from PIL import Image, ImageDraw

    image = Image.new("L", SIZE, 255)
    draw = ImageDraw.Draw(image)
    _navigation(draw, 26)
    return _monochrome(image)


def _reconnect_art(searching, language=ZH):
    from PIL import Image, ImageDraw

    image = Image.new("L", SIZE, 255)
    draw = ImageDraw.Draw(image)
    if searching:
        badge, title, lines = (
            ("Connecting", "Bobo is looking for your PC", ("It will reconnect automatically.",)) if language == EN else
            ("連線中", "波波正在找你的電腦", ("找到後會自動恢復連線。",))
        )
    else:
        badge, title, lines = (
            ("Offline", "Can't find your PC yet", ("Connect both devices to the same network.",
                                                   "Start the boboCoding service on your PC.")) if language == EN else
            ("離線", "暫時找不到你的電腦", ("請確認兩台裝置連上同一個網路，",
                                             "並在電腦開啟 boboCoding 服務。"))
        )
    badge_font = _font(20)
    width = max(90, round(draw.textlength(badge, font=badge_font)) + 24)
    draw.rectangle((55, 480, 55 + width, 516), fill=0)
    draw.text((55 + width // 2, 499), badge, font=badge_font, fill=255, anchor="mm")
    draw.text((55, 538), title, font=_font(30), fill=0, anchor="lt")
    for index, line in enumerate(lines):
        draw.text((57, 595 + index * 33), line, font=_font(21), fill=0, anchor="lt")
    if not searching:
        draw.rounded_rectangle((55, 690, 238, 747), radius=7, outline=0, width=2)
        draw.text((147, 719), "Search again" if language == EN else "重新搜尋",
                  font=_font(24), fill=0, anchor="mm")
    return _monochrome(image)


def _room_ui(language=ZH):
    from PIL import Image, ImageDraw

    image = Image.new("L", SIZE, 255)
    draw = ImageDraw.Draw(image)
    # Tile coordinates match the native painter in fullscreen.c.
    for index, title in enumerate((
        "專注房間", "專注中", "專注暫停", "專注完成", "休息中", "休息暫停",
        "休息結束", "專注完成", "長休息中", "長休息暫停", "長休結束",
    )):
        done = index in (3, 6, 7, 10)
        label = tr(language, title)
        font = _font(29 if done else 27)
        if done:
            draw.rectangle((0, index * 40, 279, index * 40 + 39), fill=0)
            if draw.textlength(label, font=font) > 264:
                font = _font(26)
        draw.text((140, index * 40 + 20), label, fill=255 if done else 0, font=font, anchor="mm")
    for index, label in enumerate(("開始專注", "暫停", "繼續", "開始休息", "開始長休", "開始下一輪", "開始下一組")):
        y = index * 56
        can_end = index in (1, 2)
        prompt = index >= 3
        x0, x1 = (288, 471) if can_end else (302, 617) if prompt else (336, 583)
        draw.rounded_rectangle((x0, y + 2, x1, y + 52), radius=3, fill=255 if prompt else 0, outline=0)
        draw.text(((x0 + x1 + 1) // 2, y + 27), tr(language, label), fill=0 if prompt else 255,
                  font=_font(23), anchor="mm")
        if can_end:
            draw.text((560, y + 27), tr(language, "結束本輪"), fill=0, font=_font(20), anchor="mm")
    draw.text((392, 425), tr(language, "← 返回桌寵"), fill=0, font=_font(19), anchor="mm")
    draw.text((524, 425), tr(language, "節奏"), fill=0, font=_font(22), anchor="mm")
    draw.text((544, 478), tr(language, "有問題待答"), fill=0, font=_font(23), anchor="mm")
    draw.text((336, 483), tr(language, "分鐘"), fill=0, font=_font(22), anchor="lm")
    for index in range(4):
        draw.text((80, 461 + index * 28), tr(language, "第 {round}／4 輪", round=index + 1),
                  fill=0, font=_font(20), anchor="mm")
    for index, minutes in enumerate((5, 3, 10)):
        draw.text((80, 573 + index * 28), tr(language, "休息 {minutes} 分鐘", minutes=minutes),
                  fill=0, font=_font(20), anchor="mm")
    for selected in (False, True):
        y = 648 + 56 * selected
        for index, (label, rhythm) in enumerate((("短專注", "15 / 3"), ("經典", "25 / 5"), ("長專注", "50 / 10"))):
            x = 48 + index * 184
            draw.rounded_rectangle((x, y + 1, x + 167, y + 54), radius=4, outline=0, width=2,
                                   fill=0 if selected else 255)
            color = 255 if selected else 0
            draw.text((x + 84, y + 15), tr(language, label), fill=color, font=_font(19), anchor="mm")
            draw.text((x + 84, y + 39), rhythm, fill=color, font=_font(18), anchor="mm")
    for digit in range(10):
        draw.text((digit * 56 + 28, 800), str(digit), fill=0, font=_font(72), anchor="mm")
    return _monochrome(image)


def _bobo_room_art(image, draw, scene):
    from PIL import Image, ImageDraw

    pet = PETS[1]
    folder = ROOT / "pets" / pet
    with Image.open(folder / "work.png") as source:
        work = source.convert("RGBA")
    draw.line((93, 617, 555, 617), fill=0, width=2)
    if scene in ("opening", "study"):
        sprite = work
        ink = ImageDraw.Draw(sprite)
        if scene == "opening":
            ink.rectangle((44, 146, 49, 150), fill="black")
        else:
            # The existing work sprite has small tap marks just above the keypad.
            ink.rectangle((33, 108, 58, 126), fill=(0, 0, 0, 0))
        x = 106
    else:
        keypad = work.crop((36, 128, 68, 164)).resize((52, 58), Image.Resampling.NEAREST)
        image.paste(keypad.convert("L"), (164, 579), keypad.getchannel("A"))
        pose = "walk" if scene in ("approach", "stretch") else "idle"
        with Image.open(folder / (pose + ".png")) as source:
            sprite = source.convert("RGBA")
        x = {"ready": 225, "approach": 158, "closing": 111, "closed": 137,
             "stretch": 173, "rest": 223}[scene]
    sprite = sprite.resize((416, 273), Image.Resampling.NEAREST)
    image.paste(_sprite_luminance(sprite, pet), (x, 371), sprite.getchannel("A"))


def _room_scene(name, pet_id=PETS[0], language=ZH):
    from PIL import Image, ImageDraw, ImageOps

    image = Image.new("L", SIZE, 255)
    draw = ImageDraw.Draw(image)
    _button(draw, (32, 26, 208, 76), tr(language, "返回桌寵"))
    draw.text((316, 51), tr(language, "專注房間"), fill=0, font=_font(29), anchor="mm")
    draw.line((40, 92, 592, 92), fill=0, width=2)
    draw.text((423, 216), tr(language, "分鐘"), fill=0, font=_font(23), anchor="mm")
    for index in range(5):
        x = 120 + 80 * index
        draw.rounded_rectangle((x, 270, x + 71, 300), radius=5, outline=0, width=2)

    if pet_id == PETS[1]:
        _bobo_room_art(image, draw, name)
        return _monochrome(image)

    draw.line((93, 646, 539, 646), fill=0, width=2)
    draw.rounded_rectangle((321, 508, 342, 641), radius=5, outline=0, width=4)
    draw.rounded_rectangle((493, 508, 514, 641), radius=5, outline=0, width=4)
    draw.line((342, 563, 493, 563), fill=0, width=4)
    draw.rounded_rectangle((302, 486, 530, 516), radius=7, fill=255, outline=0, width=4)

    if name == "study":
        draw.polygon([(357, 480), (378, 461), (424, 465), (469, 459), (488, 480),
                      (439, 490), (422, 486), (405, 491)], fill=255, outline=0, width=3)
        draw.line((424, 465, 422, 486), fill=0, width=2)
        draw.line((382, 473, 405, 478), fill=0, width=2)
        draw.line((440, 476, 462, 471), fill=0, width=2)
    elif name in ("opening", "closing"):
        cover = [(362, 480), (387, 449), (437, 454), (477, 469), (484, 484), (406, 492)]
        draw.polygon(cover, fill=255, outline=0, width=3)
        draw.line((387, 449, 416, 478, 484, 484), fill=0, width=3)
        for x in (365, 376) if name == "opening" else (460, 473):
            draw.line((x, 445, x - 4, 434), fill=0, width=3)
    else:
        draw.polygon([(367, 477), (389, 459), (480, 465), (466, 486), (379, 483)],
                     fill=255, outline=0, width=3)
        draw.line((377, 479, 464, 483, 475, 469), fill=0, width=2)
        draw.line((406, 465, 443, 468), fill=0, width=2)

    pet_frame = "walk" if name == "approach" else "idle"
    with Image.open(ROOT / "pets" / PETS[0] / (pet_frame + ".png")) as source:
        sprite = source.convert("RGBA")
    if name == "stretch":
        paw = ImageDraw.Draw(sprite)
        paw.line([(139, 126), (149, 114), (154, 104)], fill="black", width=11, joint="curve")
        paw.line([(139, 126), (149, 114), (154, 104)], fill="white", width=6, joint="curve")
        paw.ellipse((150, 99, 159, 108), fill="white", outline="black", width=2)
    if name in ("stretch", "rest"):
        sprite = ImageOps.mirror(sprite)
    sprite = sprite.resize((416, 273), Image.Resampling.NEAREST)
    x = {"ready": 28, "approach": 64, "rest": -34, "stretch": -21}.get(name, 108)
    image.paste(sprite.convert("L"), (x, 371), sprite.getchannel("A"))
    if name == "stretch":
        draw.line((99, 520, 86, 511), fill=0, width=3)
        draw.line((94, 531, 78, 529), fill=0, width=3)
    return _monochrome(image)


def _draw_note_toggle(draw, show_note):
    draw.rounded_rectangle((535, 480, 575, 516), radius=6, outline=0, width=2)
    if show_note:
        draw.line([(548, 506), (548, 502), (546, 501), (546, 491), (564, 491),
                   (564, 503), (553, 503), (548, 506)], fill=0, width=2, joint="curve")
    else:
        draw.line([(549, 488), (558, 488), (563, 493), (563, 508), (549, 508), (549, 488)],
                  fill=0, width=2, joint="curve")
        draw.line([(557, 489), (557, 494), (563, 494)], fill=0, width=2)
        draw.line([(552, 499), (560, 499)], fill=0)
        draw.line([(552, 503), (559, 503)], fill=0)


def _draw_usage(draw, left, values):
    font = _font(17)
    right = 566
    track_left = left + 74
    track_right = right - int(draw.textlength("100% left", font=font)) - 13
    for y, label, percent in zip((481, 499), ("5h", "weekly"), values):
        draw.text((left, y), label, font=font, fill=0, anchor="lt")
        if percent is not None:
            draw.rectangle((track_left, y + 2, track_right, y + 12), outline=0)
            inside = track_right - track_left - 3
            fill = round(inside * percent / 100)
            if fill:
                draw.rectangle((track_left + 2, y + 4, track_left + 1 + fill, y + 10), fill=0)
        text = "—" if percent is None else f"{percent}% left"
        draw.text((right, y), text, font=font, fill=0, anchor="rt")


def frame_image(data, pet_id, demo=False, variant="", layout=None, reply_page=1, *,
                compact=False, show_note=False):
    from PIL import Image, ImageDraw

    pet = next(pack for pack in pet_catalog(include_hidden=True) if pack["id"] == pet_id)
    language = data.get("language", ZH)
    status = data.get("status", "idle")
    if status not in STATES:
        status = "offline"
    label, default_title = STATES[status]
    available_note = data.get("desk_note", "") if not (demo or compact) else ""
    toggle = status == "done" and bool(available_note)
    note = available_note if status == "idle" or (toggle and show_note) else ""
    if note:
        label = "便條"
    label, default_title = tr(language, label), tr(language, default_title)
    image = Image.new("L", SIZE, 255)
    draw = ImageDraw.Draw(image)

    _navigation(draw, 26)

    frames = pet["poses"][status]
    walking_pose = variant == "walk-a" or (variant == "walk-b" and pet_id == "rice-mouse")
    frame = frames[1] if walking_pose and len(frames) > 1 else frames[0]
    with Image.open(ROOT / frame) as source:
        sprite = source.convert("RGBA")
        if variant in IDLE_VARIANTS:
            sprite = _idle_sprite(sprite, variant, pet_id)
        elif variant in WORK_VARIANTS:
            sprite = _work_sprite(sprite, variant)
        sprite = sprite.resize((384, 252), Image.Resampling.NEAREST)
        image.paste(_sprite_luminance(sprite, pet_id), (124, 148), sprite.getchannel("A"))
    if variant not in IDLE_VARIANTS:
        for x in range(202, 428, 8):
            draw.rectangle((x, 392, x + 3, 393), fill=0)
    draw.text((316, 421), tr(language, pet["name"]), fill=0, font=_font(26), anchor="mm")

    dialog_bottom = COMPACT_DIALOG_BOTTOM if demo or compact else DIALOG_BOTTOM
    draw.rectangle((39, 465, 597, dialog_bottom + 5), fill=0)
    draw.rectangle((34, 460, 592, dialog_bottom), fill=255, outline=0, width=2)
    draw.polygon([(302, 461), (313, 450), (324, 461)], fill=255)
    draw.line([(302, 461), (313, 450), (324, 461)], fill=0, width=2)
    label_width = 24 + int(draw.textlength(label, font=_font(21)))
    draw.rectangle((55, 480, 55 + label_width, 515), fill=0)
    draw.text((67, 497), label, fill=255, font=_font(21), anchor="lm")
    if toggle:
        _draw_note_toggle(draw, show_note)
    if note:
        for row, line in enumerate(desk_note_lines(note)):
            draw.text((55, NOTE_TOP + row * NOTE_LINE_HEIGHT), line,
                      font=_font(REPLY_FONT), fill=0, anchor="lt")
        return _monochrome(image)
    if status == "working" and data.get("usage"):
        _draw_usage(draw, 55 + label_width + 24, data["usage"])
    elif data.get("stale"):
        draw.text((66 + label_width, 497), tr(language, "進度待更新"), fill=0, font=_font(19), anchor="lm")
    y = _text_block(draw, data.get("title") or default_title, 55, 532, 30, 511, 2)
    reply = data.get("reply_preview")
    message = reply or data.get("message")
    if layout:
        _draw_reply(draw, layout, reply_page, dialog_bottom - 7)
    elif message:
        message_y = y + 4
        max_lines = (dialog_bottom + 2 - message_y) // 32 if reply and not data.get("steps") else 2
        y = _text_block(draw, message, 55, message_y, 23, 511, max_lines)
    steps = data.get("steps", [])
    if steps and not layout:
        count = sum(step["state"] == "done" for step in steps)
        active = next((step["label"] for step in reversed(steps)
                       if step["state"] in ("active", "failed")), "")
        progress = f"{tr(language, '進度')} {count} / {len(steps)}"
        if active:
            progress += "　" + active
        _text_block(draw, progress, 55, y + 4, 18, 511, 1)
    _text_block(draw, "　".join(filter(None, (data.get("project"), data.get("updated")))),
                34, dialog_bottom + 20, 19, 558, 1)

    if demo:
        for x, text in zip((34, 178, 322, 466), ("待機", "執行", "等你", "完成")):
            _button(draw, (x, 777, x + 126, 823), tr(language, text))
    return _monochrome(image)


def _demo_status(status, language=ZH):
    sample = {"status": status, "language": language,
              **{key: tr(language, value) for key, value in DEMO[status].items()}}
    if status == "idle":
        return sample
    step_states = ("done", "done", "done") if status == "done" else ("done", "active", "pending")
    sample.update(
        project="Range Strat",
        title=tr(language, "M8 樣本外驗收"),
        steps=[{"label": tr(language, label), "state": state} for label, state in
               zip(("檢查行情資料", "樣本外回測", "輸出驗收報告"), step_states)],
    )
    return sample


def _encode_pbm(frame):
    output = BytesIO()
    frame.save(output, format="PPM")
    return output.getvalue()


@lru_cache(maxsize=12)
def _ordinary_frame_pbm(payload, pet_id, compact, show_note):
    return _encode_pbm(frame_image(json.loads(payload), pet_id, compact=compact, show_note=show_note))


def frame_pbm(payload, pet_id, reply_page=0, *, layout=None, compact=False, show_note=False):
    if not reply_page or show_note:
        return _ordinary_frame_pbm(payload, pet_id, compact, show_note)
    # Long replies live in the current StateStore event, outside the artwork cache.
    return _encode_pbm(frame_image(json.loads(payload), pet_id,
                                   layout=layout or reply_layout(payload, compact=compact),
                                   reply_page=reply_page, compact=compact))


def build_offline_frames(destination):
    destination.mkdir(parents=True, exist_ok=True)
    _toolbar_image().save(destination / TOOLBAR_ASSET)
    for states, asset in zip((True, False), RECONNECT_ASSETS):
        _reconnect_art(states).save(destination / asset)
    _room_ui().save(destination / ROOM_UI_ASSET)
    for scene in ROOM_SCENES:
        _room_scene(scene).save(destination / f"room-{scene}.pbm")
        _room_scene(scene, PETS[1]).save(destination / f"room-bobo-{scene}.pbm")
    for pet in PETS:
        for status in DEMO:
            frame_image(_demo_status(status), pet, demo=True).save(destination / f"{pet}-{status}.pbm")
        frame_image({"status": "offline"}, pet).save(destination / f"{pet}-offline.pbm")
        for variant in IDLE_VARIANTS:
            frame_image({"status": "idle"}, pet, variant=variant, compact=True).save(
                destination / f"{pet}-{variant}.pbm"
            )
    for variant in WORK_VARIANTS:
        frame_image({"status": "working"}, PETS[0], variant=variant, compact=True).save(
            destination / f"{PETS[0]}-{variant}.pbm"
        )
    build_english_frames(destination)


def build_english_frames(destination):
    for states, asset in zip((True, False), RECONNECT_ASSETS):
        _reconnect_art(states, EN).save(destination / localized_asset(asset))
    _room_ui(EN).save(destination / localized_asset(ROOM_UI_ASSET))
    for scene, name in zip(ROOM_SCENES, BOBO_ROOM_ASSETS):
        _room_scene(scene, PETS[1], EN).save(destination / localized_asset(name))
    for state, name in zip((*DEMO, "offline"), DESK_TEXT_ASSETS):
        data = _demo_status(state, EN) if state in DEMO else {"status": state, "language": EN}
        frame_image(data, PETS[1], demo=state in DEMO).save(destination / localized_asset(name))


if __name__ == "__main__":
    from kindle_codex_panel.boboview import build_market_frames
    from kindle_codex_panel.kobo_bobo_motion import build_motion_atlases
    from kindle_codex_panel.kobo_room_motion import build_room_motion_atlases

    destination = ROOT.parents[1] / "kobo-native" / "fullscreen"
    build_offline_frames(destination)
    build_market_frames(destination)
    build_motion_atlases(destination)
    build_room_motion_atlases(destination)
