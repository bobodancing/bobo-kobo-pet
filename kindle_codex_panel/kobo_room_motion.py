"""Build the focus-room animation strips from the original Bobo sprites."""

from .kobo_bobo_motion import _deform, _original
from .kobo_fullscreen import PETS, _monochrome, _room_scene, _sprite_luminance


ROOM_MOTION_ASSETS = ("room-bobo-finish.pbm", "room-bobo-break.pbm", "room-bobo-focus.pbm",
                      "room-bobo-wake.pbm")
# Byte-aligned crop shared with the native focus-room painter.
MOTION_BOX = (88, 400, 624, 648)
FRAME_WIDTH = MOTION_BOX[2] - MOTION_BOX[0]
FRAME_HEIGHT = MOTION_BOX[3] - MOTION_BOX[1]


def room_motion_frames():
    """Return scene strips for the opening, transitions and small recurring gestures."""
    from PIL import Image, ImageChops, ImageDraw, ImageOps

    keypad = _original("work").crop((36, 128, 68, 164)).resize((52, 58), Image.Resampling.NEAREST)
    keypad_luminance = keypad.convert("L")
    keypad_alpha = keypad.getchannel("A")

    def steady(name):
        image = Image.new("1", (632, 840), 1)
        image.paste(_room_scene(name, PETS[1]).crop((0, 320, 632, 696)), (0, 320))
        return image

    def scene(pose, origin, *, flip=False, pressed=False, prop=132, **shape):
        image = Image.new("L", (632, 840), 255)
        ImageDraw.Draw(image).line((93, 617, 555, 617), fill=0, width=2)
        sprite = _deform(pose, **shape)
        if pose == "work":
            # The original short paw and keypad stay connected during the push.
            sprite = sprite.copy()
            ink = ImageDraw.Draw(sprite)
            if pressed:
                ink.rectangle((44, 146, 49, 150), fill="black")
            else:
                ink.rectangle((33, 108, 58, 126), fill=(0, 0, 0, 0))
        else:
            image.paste(keypad_luminance, (prop, 579), keypad_alpha)
        if flip:
            sprite = ImageOps.mirror(sprite)
        sprite = sprite.resize((416, 273), Image.Resampling.NEAREST)
        image.paste(_sprite_luminance(sprite, PETS[1]), (origin, 371), sprite.getchannel("A"))
        return _monochrome(image)

    seated = scene("idle", 117, seat=4)
    finish = (
        *(scene("work", x, dip=dip) for x, dip in (
            (106, 0), (105, 3), (103, 4), (95, 4), (86, 3), (77, 2),
        )),
        scene("idle", 92, dip=4, seat=5),
        scene("idle", 106, dip=-3, ear=4, seat=4),
        scene("idle", 117, ear=-4, seat=4),
        seated,
        scene("idle", 117, ear=5, seat=4),
        scene("idle", 117, ear=-2, seat=4),
    )
    rest = (
        seated,
        scene("idle", 118, seat=1, ear=2),
        scene("idle", 127, flip=True),
        scene("walk", 143, flip=True, front=-4),
        scene("walk", 166, flip=True, back=-5),
        scene("idle", 187, flip=True, tail=2),
        scene("idle", 190, flip=True, seat=7, dip=9),
        scene("sleep", 192, flip=True, seat=3, dip=3),
        scene("sleep", 194, flip=True, tail=-3),
        scene("sleep", 194, flip=True),
        scene("sleep", 194, flip=True, seat=2),
        scene("sleep", 194, flip=True, seat=4, tail=1),
    )
    focus = (
        steady("ready"),
        scene("idle", 226, prop=164, ear=4, lean=-5),
        scene("walk", 199, prop=164, front=-5, tail=3),
        scene("walk", 172, prop=164, back=-5, tail=-2),
        scene("idle", 145, prop=164, dip=2),
        scene("work", 108, dip=2),
        scene("work", 119, dip=4),
        scene("work", 115, dip=6, pressed=True),
        scene("work", 110, dip=1),
        scene("work", 106, dip=8, pressed=True),
        scene("work", 106, dip=3),
        steady("study"),
        scene("work", 106, dip=5, pressed=True),
        scene("work", 106, dip=2),
    )
    wake = (
        rest[9],
        scene("sleep", 194, flip=True, seat=-2),
        scene("sleep", 194, flip=True, dip=-5),
        scene("idle", 194, flip=True, seat=9, dip=9),
        scene("idle", 194, flip=True, seat=5, ear=3, front=-4),
        scene("walk", 190, flip=True, front=-6, back=-3, tail=3),
        scene("idle", 185, flip=True, lean=3, ear=4),
        scene("idle", 177, seat=5, dip=3),
        scene("idle", 175, seat=3, ear=3),
        scene("idle", 175, seat=4),
        scene("idle", 175, seat=4, ear=5),
        scene("idle", 175, seat=4, dip=4),
    )
    for clip in (finish, rest, focus, wake):
        for prev, frame in zip(clip, clip[1:]):
            box = ImageChops.logical_xor(prev, frame).getbbox()
            if not box or not (MOTION_BOX[0] <= box[0] < box[2] <= MOTION_BOX[2] and
                               MOTION_BOX[1] <= box[1] < box[3] <= MOTION_BOX[3]):
                raise ValueError(f"Invalid focus-room frame bounds: {box}")
    return finish, rest, focus, wake


def build_room_motion_atlases(destination):
    from PIL import Image

    destination.mkdir(parents=True, exist_ok=True)
    for name, frames in zip(ROOM_MOTION_ASSETS, room_motion_frames()):
        strip = Image.new("1", (FRAME_WIDTH, FRAME_HEIGHT * len(frames)), 1)
        for index, frame in enumerate(frames):
            strip.paste(frame.crop(MOTION_BOX), (0, index * FRAME_HEIGHT))
        strip.save(destination / name)
