"""Build the focus-room animation strips from the original Bobo sprites."""

from .kobo_bobo_motion import _deform, _original
from .kobo_fullscreen import PETS, _monochrome, _sprite_luminance


ROOM_MOTION_ASSETS = ("room-bobo-finish.pbm", "room-bobo-break.pbm")
# Byte-aligned crop shared with the native focus-room painter.
MOTION_BOX = (128, 416, 552, 640)
FRAME_WIDTH = MOTION_BOX[2] - MOTION_BOX[0]
FRAME_HEIGHT = MOTION_BOX[3] - MOTION_BOX[1]


def room_motion_frames():
    """Return the two animation clips as one-bit scene images."""
    from PIL import Image, ImageChops, ImageDraw, ImageOps

    keypad = _original("work").crop((36, 128, 68, 164)).resize((52, 58), Image.Resampling.NEAREST)
    keypad_luminance = keypad.convert("L")
    keypad_alpha = keypad.getchannel("A")

    def scene(pose, origin, *, flip=False, **shape):
        image = Image.new("L", (632, 840), 255)
        ImageDraw.Draw(image).line((93, 617, 555, 617), fill=0, width=2)
        sprite = _deform(pose, **shape)
        if pose == "work":
            # The original short paw and keypad stay connected during the push.
            sprite = sprite.copy()
            ImageDraw.Draw(sprite).rectangle((33, 108, 58, 126), fill=(0, 0, 0, 0))
        else:
            image.paste(keypad_luminance, (132, 579), keypad_alpha)
        if flip:
            sprite = ImageOps.mirror(sprite)
        sprite = sprite.resize((416, 273), Image.Resampling.NEAREST)
        image.paste(_sprite_luminance(sprite, PETS[1]), (origin, 371), sprite.getchannel("A"))
        return _monochrome(image)

    seated = scene("idle", 117, seat=4)
    finish = (
        *(scene("work", x, dip=dip) for x, dip in (
            (106, 0), (106, 3), (103, 4), (95, 4), (86, 3), (77, 2), (74, 0),
        )),
        scene("idle", 90, dip=2, ear=1, seat=4),
        scene("idle", 105, ear=3, seat=4),
        seated,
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
    )
    for clip in (finish, rest):
        if len(clip) != 10:
            raise ValueError("A focus-room transition must have ten frames.")
        for prev, frame in zip(clip, clip[1:]):
            box = ImageChops.logical_xor(prev, frame).getbbox()
            if not box or not (MOTION_BOX[0] <= box[0] < box[2] <= MOTION_BOX[2] and
                               MOTION_BOX[1] <= box[1] < box[3] <= MOTION_BOX[3]):
                raise ValueError(f"Invalid focus-room frame bounds: {box}")
    return finish, rest


def build_room_motion_atlases(destination):
    from PIL import Image

    destination.mkdir(parents=True, exist_ok=True)
    for name, frames in zip(ROOM_MOTION_ASSETS, room_motion_frames()):
        strip = Image.new("1", (FRAME_WIDTH, FRAME_HEIGHT * len(frames)), 1)
        for index, frame in enumerate(frames):
            strip.paste(frame.crop(MOTION_BOX), (0, index * FRAME_HEIGHT))
        strip.save(destination / name)
