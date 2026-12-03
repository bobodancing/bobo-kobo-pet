"""Build the static Kobo Libra H2O executable with Zig's standard cryptography."""

from argparse import ArgumentParser
from pathlib import Path
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory


def main():
    folder = Path(__file__).resolve().parent
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--zig", default="zig")
    parser.add_argument("--output", type=Path, default=folder / "kobo-desk-pet")
    args = parser.parse_args()
    target = ("-target", "arm-linux-musleabihf", "-mcpu=cortex_a9")
    with TemporaryDirectory(prefix="bobo-kobo-arm-") as temp:
        build = Path(temp)
        crypto = build / "reconnect_crypto.o"
        executable = build / "kobo-desk-pet"
        subprocess.run([args.zig, "build-obj", *target, "-O", "ReleaseSmall",
                        "-femit-bin=" + str(crypto), "reconnect_crypto.zig"], cwd=folder, check=True)
        subprocess.run([args.zig, "cc", *target, "-static", "-Os", "-s", "-std=c11", "-Wall", "-Wextra", "-Werror",
                        "bridge.c", "fullscreen.c", "reconnect.c", str(crypto), "-o", str(executable)], cwd=folder, check=True)
        copyfile(executable, args.output)


if __name__ == "__main__":
    main()
