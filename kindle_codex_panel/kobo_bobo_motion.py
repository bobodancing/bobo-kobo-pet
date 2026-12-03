"""Build the monochrome desk animations from the original Bobo pixel art."""

from functools import lru_cache
from pathlib import Path

from .kobo_fullscreen import PETS, SIZE, _font, _monochrome, _sprite_luminance
from .kobo_ui import ROOT


TILE = (208, 184)
CROP = (20, 0, 228, 184)
MOTIONS = ("roam", "tap", "work", "wait", "done", "ear", "key", "glance", "rest", "search")
BOBO_MOTION_ASSETS = tuple(f"bobo-motion-{name}.pbm" for name in MOTIONS)

# Transform a complete source pose. Offsets are measured in source pixels.
# Low, shoulder-level anchors keep the face, legs, and tail attached.
POSES = {
    "roam": (
        ("抬耳", "idle", dict(ear=5, sway=2)),
        ("前爪離地", "walk", dict(front=-5, tail=3)),
        ("伸出前爪", "walk", dict(front=-8, back=2, lean=-3, tail=6)),
        ("前爪落地", "walk", dict(front=1, lean=-4, tail=4)),
        ("提起後腳", "idle", dict(front=0, back=-8, lean=-3, tail=5)),
        ("後腳落地", "idle", dict(back=0, lean=-2, tail=2, dip=3)),
        ("低頭探聞", "idle", dict(lean=-4, dip=8, tail=-2)),
        ("鼻尖靠近", "idle", dict(lean=-6, dip=15, ear=-2, tail=-3)),
        ("嗅聞抖耳", "idle", dict(lean=-4, dip=11, ear=4, tail=-1)),
        ("抬頭站定", "idle", dict()),
    ),
    "tap": (
        ("停住腳步", "walk", dict(front=-4, tail=3)),
        ("前爪收回", "walk", dict(front=-1, lean=3, tail=2)),
        ("雙腳踩穩", "idle", dict(seat=3)),
        ("抬耳轉頭", "idle", dict(ear=6, sway=-3, seat=3)),
        ("抬頭", "wait", dict(dip=5, seat=3)),
        ("望向你", "wait", dict(dip=-2, ear=3, seat=4)),
        ("耳朵外抖", "wait", dict(ear=5, sway=-5, seat=4)),
        ("耳朵回正", "wait", dict(sway=2, seat=4)),
        ("收頭", "idle", dict(ear=3, dip=3, seat=5)),
        ("安靜坐定", "idle", dict(seat=6, tail=-2)),
    ),
    "work": (
        ("注意計算機", "idle", dict(ear=5, prop=30)),
        ("向前靠近", "walk", dict(lean=-6, front=-3, prop=30)),
        ("短爪搭住", "work", dict(dip=2, offset=-6)),
        ("拉近外框", "work", dict(dip=5, offset=-2)),
        ("靠近身前", "work", dict(dip=4, offset=5)),
        ("放穩", "work", dict(dip=2, offset=10)),
        ("第一次按鍵", "work", dict(dip=6, offset=10, key=True)),
        ("鬆開按鍵", "work", dict(dip=1, offset=10)),
        ("第二次按鍵", "work", dict(dip=8, offset=10, key=True)),
        ("專心工作", "work", dict(offset=10)),
    ),
    "wait": (
        ("爪子還在旁邊", "idle", dict(dip=6, prop=47, paw=(78, 145))),
        ("放開按鍵", "idle", dict(dip=5, prop=47, paw=(74, 137))),
        ("把爪子收回", "idle", dict(dip=4, prop=47, paw=(82, 138))),
        ("耳朵抬起", "idle", dict(ear=7, prop=47, paw=(89, 143))),
        ("開始抬頭", "idle", dict(dip=-5, ear=4, seat=2, prop=47)),
        ("抬眼看你", "wait", dict(dip=5, seat=3, prop=47)),
        ("安靜坐穩", "wait", dict(dip=2, seat=5, prop=47)),
        ("頭抬到位", "wait", dict(dip=-2, seat=5, prop=47)),
        ("耳朵放鬆", "wait", dict(dip=-1, sway=4, seat=5, prop=47)),
        ("等你回答", "wait", dict(seat=5, prop=47)),
    ),
    "done": (
        ("放開計算機", "idle", dict(dip=4, prop=47, paw=(76, 137))),
        ("抬頭看見完成", "wait", dict(ear=4, prop=47)),
        ("壓低蓄力", "idle", dict(dip=10, seat=9, tail=-3, prop=47)),
        ("前爪離地", "walk", dict(front=-8, dip=-3, jump=4, prop=47)),
        ("舉起成果", "celebrate", dict(jump=10, dip=2, prop=47)),
        ("跳到最高點", "celebrate", dict(jump=18, ear=3, prop=47)),
        ("開始落下", "celebrate", dict(jump=10, tail=4, prop=47)),
        ("落地", "celebrate", dict(jump=0, seat=3, prop=47)),
        ("放下成果", "idle", dict(dip=6, seat=7, prop=47)),
        ("坐定", "idle", dict(seat=6, prop=47)),
    ),
}

for gesture, base, change in (
    ("ear", "roam", {"ear": 3}),
    ("key", "work", {"dip": 4, "key": True}),
    ("glance", "wait", {"dip": -3, "ear": 2}),
    ("rest", "done", {"ear": 3}),
):
    label, pose, shape = POSES[base][-1]
    POSES[gesture] = ((label, pose, shape), (gesture, pose, {**shape, **change}), (label, pose, shape))

POSES["search"] = (
    ("停下來聽", "idle", dict(ear=2)),
    ("抬頭豎耳", "wait", dict(ear=7, dip=-3)),
    ("向左探頭", "idle", dict(ear=5, lean=-3, dip=1, offset=-4)),
    ("向左張望", "idle", dict(ear=4, lean=-9, dip=7, offset=-8)),
    ("左側稍停", "idle", dict(ear=2, lean=-6, dip=8, offset=-7)),
    ("抬頭換邊", "wait", dict(ear=5, dip=-2)),
    ("向右探頭", "idle", dict(mirror=True, ear=4, lean=-4, dip=2, offset=4)),
    ("向右張望", "idle", dict(mirror=True, ear=5, lean=-9, dip=7, offset=8)),
    ("右側稍停", "idle", dict(mirror=True, ear=2, lean=-5, dip=8, offset=7)),
    ("坐定", "idle", dict(seat=6)),
)

def _weight(value):
    return max(0, min(1, value))


@lru_cache(maxsize=5)
def _original(name):
    from PIL import Image, ImageDraw

    folder = ROOT / "pets" / PETS[1]
    with Image.open(folder / f"{name}.png") as image:
        sprite = image.convert("RGBA")
    ink = ImageDraw.Draw(sprite)
    if name == "wait":
        # The original question mark sits above the ear as a separate shape.
        ink.rectangle((0, 0, 79, 54), fill=(0, 0, 0, 0))
    elif name == "celebrate":
        # The original two motion marks under the report are replaced by movement.
        ink.rectangle((0, 151, 125, 167), fill=(0, 0, 0, 0))
        ink.rectangle((91, 126, 109, 128), fill="black")
        ink.rectangle((91, 133, 105, 135), fill="black")
    return sprite


def _deform(name, *, ear=0, sway=0, lean=0, dip=0, front=0, back=0, tail=0, seat=0):
    from PIL import Image

    source = _original(name)
    if not any((ear, sway, lean, dip, front, back, tail, seat)):
        return source
    sprite = Image.new("RGBA", source.size)
    inp, out = source.load(), sprite.load()
    for y in range(3, 166):
        crown = _weight((82 - y) / 49)
        muzzle = _weight((124 - y) / 61)
        paws = _weight((y - 123) / 22)
        haunch = _weight((y - 69) / 44) * _weight((151 - y) / 25)
        lash = _weight((125 - y) / 65)
        for x in range(28, 232):
            head = _weight((151 - x) / 55)
            fore = _weight((149 - x) / 40)
            tip = _weight((x - 176) / 32) * lash
            sx = x - round(head * (sway * crown + lean * muzzle) + tail * tip)
            sy = y - round(head * (dip * muzzle - ear * crown) + seat * haunch
                           + paws * (front * fore + back * (1 - fore)) + tail * tip / 2)
            if 0 <= sx < 256 and 0 <= sy < 168:
                out[x, y] = inp[sx, sy]
    return sprite


@lru_cache(maxsize=2)
def _calculator(pressed):
    # Keep the proportions and chunky keys of the original single calculator.
    from PIL import Image, ImageDraw

    prop = Image.new("RGBA", (36, 35))
    ink = ImageDraw.Draw(prop)
    ink.rectangle((0, 0, 35, 34), fill="black")
    ink.rectangle((5, 5, 30, 11), fill="#c3c3c3")
    for y in (16, 24):
        for x in (5, 14, 23):
            color = "white" if pressed and (x, y) == (14, 16) else "#c3c3c3"
            ink.rectangle((x, y, x + 5, y + 4), fill=color)
    return prop


def motion_frames():
    from PIL import Image, ImageDraw, ImageChops, ImageOps

    work_keypad = _original("work").crop((36, 128, 68, 164))
    for name in MOTIONS:
        frames = []
        for label, art, details in POSES[name]:
            knobs = details.copy()
            jump = knobs.pop("jump", 0)
            prop = knobs.pop("prop", None)
            paw = knobs.pop("paw", None)
            key = knobs.pop("key", False)
            offset = knobs.pop("offset", 9 if art == "celebrate" else 0)
            mirror = knobs.pop("mirror", False)
            body = _deform(art, **knobs)
            if mirror:
                body = ImageOps.mirror(body)
            if art == "work":
                # The focus room uses this complete pose so the short paw stays attached.
                body = body.copy()
                ink = ImageDraw.Draw(body)
                if key:
                    ink.rectangle((44, 146, 49, 150), fill="black")
                else:
                    ink.rectangle((33, 108, 58, 126), fill=(0, 0, 0, 0))
            tile = Image.new("RGBA", (256, 184))
            if prop is not None:
                if name == "work":
                    tile.alpha_composite(work_keypad, (prop, 142))
                else:
                    tile.alpha_composite(_calculator(key), (prop, 132))
            # When holding the report, the body leans back from the parked calculator.
            tile.alpha_composite(body, (offset, 14 - jump))
            if paw:
                ink = ImageDraw.Draw(tile)
                x, y = paw
                path = [(92, 138), (84, y - 1), (x, y)]
                ink.line(path, fill="black", width=11, joint="curve")
                ink.line(path, fill="#c3c3c3", width=5, joint="curve")
                ink.rectangle((x - 4, y - 3, x + 3, y + 3), fill="black")
                ink.rectangle((x - 2, y - 1, x + 1, y + 1), fill="#c3c3c3")
            left, top, right, bottom = tile.getbbox()
            if not (CROP[0] < left < right < CROP[2] and 0 < top < bottom < TILE[1]):
                raise ValueError(f"{name}: sprite outside tile: {(left, top, right, bottom)}")
            tile = tile.crop(CROP)
            mono = Image.new("L", TILE, 255)
            mono.paste(_sprite_luminance(tile, PETS[1]), mask=tile.getchannel("A"))
            frames.append((label, _monochrome(mono)))
        if any(not ImageChops.logical_xor(a[1], b[1]).getbbox() for a, b in zip(frames, frames[1:])):
            raise ValueError(f"{name}: expected distinct consecutive frames")
        yield name, frames


def build_motion_atlases(destination):
    from PIL import Image

    destination.mkdir(parents=True, exist_ok=True)
    for name, frames in motion_frames():
        atlas = Image.new("1", SIZE, 1)
        for index, (_, frame) in enumerate(frames):
            atlas.paste(frame, ((index % 3) * TILE[0], (index // 3) * TILE[1]))
        atlas.save(destination / f"bobo-motion-{name}.pbm")


def write_contact_sheet(destination):
    from PIL import Image, ImageDraw

    names = ("散步與嗅聞", "被點到", "開始工作", "等待回答", "工作完成",
             "抖耳", "輕按", "抬眼", "放鬆", "尋找電腦")
    width, height = 216, 231
    sheet = Image.new("RGB", (width * 10 + 24, height * len(names) + 20), "white")
    ink = ImageDraw.Draw(sheet)
    for line, ((_, frames), title) in enumerate(zip(motion_frames(), names)):
        top = line * height + 10
        ink.text((12, top), title, fill="#17212a", font=_font(19))
        for index, (label, frame) in enumerate(frames):
            x = index * width + 12
            ink.rectangle((x, top + 25, x + TILE[0], top + 207), outline="#c8c8c8")
            sheet.paste(frame, (x + 1, top + 25))
            ink.text((x + 4, top + 210), f"{index + 1:02d}  {label}", fill="#273237", font=_font(15))
    sheet.save(destination)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preview", type=Path)
    args = parser.parse_args()
    if args.preview:
        write_contact_sheet(args.preview)
    else:
        build_motion_atlases(ROOT.parents[1] / "kobo-native" / "fullscreen")
