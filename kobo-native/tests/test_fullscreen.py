"""Run the native display loop under a simulated clock, touch device and framebuffer."""

import argparse
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parents[1]
SECTIONS = {
    "types": ("enum { WIDTH", "struct rect {"),
    "paint": ("static void paint_rows", "static int read_bitmap_asset("),
    "touch": ("struct touch_state {", "static const unsigned short exit_codes"),
    "loop": ("static int idle_delay(void)", "static int wait_until_stopped"),
}
RUNNER = r"""
import fs from "node:fs";
const bytes = fs.readFileSync(process.env.KOBO_SIM_WASM);
const cache = new Map();
let english = false;
const {instance} = await WebAssembly.instantiate(bytes, {env: {
    refresh_failure(observed, expected, at) {
        throw Error(`Unexpected refresh mask ${observed}, expected ${expected} at simulated millisecond ${at}`);
    },
    failure(code) {
        if (code >= 80000000) {
            const event = code - 80000000;
            throw Error("Wrong framebuffer pixels at simulated millisecond " + Math.floor(event / 100) +
                        ", near row " + (event % 100) * 10);
        }
        if (code >= 20000000 && code < 80000000) {
            const event = code - 20000000;
            throw Error("Wrong Bobo pixels at simulated millisecond " + Math.floor(event / 1000) +
                        ", row " + (event % 1000));
        }
        if (code >= 10000000) {
            throw Error("Unexpected scene " + (code % 10) +
                        " at simulated millisecond " + Math.floor((code - 10000000) / 10));
        }
        throw Error("Native simulation assertion failed at fullscreen_sim.c:" + code);
    },
    asset(pet, name, output) {
        const memory = new Uint8Array(instance.exports.memory.buffer);
        const variant = Buffer.from(memory.subarray(name, memory.indexOf(0, name))).toString();
        const prefix = pet < 0 ? "" : pet ? "striped-mouse-" : "rice-mouse-";
        const needsEnglish = pet === 1 && /^(idle|working|waiting_approval|done|offline)$/.test(variant) ||
            pet < 0 && /^(room-ui|room-bobo-(?:ready|approach|opening|study|closing|closed|stretch|rest)|boboview-(?:demo|empty|offline|detail-loading|detail-offline))$/.test(variant);
        const path = "kobo-native/fullscreen/" + prefix + variant + (english && needsEnglish ? "-en" : "") + ".pbm";
        if (!cache.has(path)) {
            const data = fs.readFileSync(path);
            const roomMotion = {"room-bobo-finish": 12, "room-bobo-wake": 12, "room-bobo-break": 12, "room-bobo-focus": 14}[variant];
            const [width, height] = roomMotion ? [536, 248 * roomMotion] :
                variant === "boboview-walk" ? [48, 216] : [632, 840];
            const header = "P4\n" + width + " " + height + "\n";
            const payloadLength = width / 8 * height;
            if (data.length !== payloadLength + header.length || data.subarray(0, header.length).toString() !== header) {
                throw Error("Invalid PBM: " + path);
            }
            cache.set(path, data.subarray(header.length));
        }
        memory.set(cache.get(path), output);
        return 0;
    }
}});
for (const locale of ["zh-TW", "en"]) for (const demo of [1, 0, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]) for (const rotation of [0, 2]) {
    if (locale === "en" && demo === 2) continue; // Rice is hidden from the current app.
    english = locale === "en";
    instance.exports.test(demo, rotation, english);
    console.log("Passed", demo === 11 ? "Inline searching, offline retry and recovery" :
                          demo === 10 ? "boboView detail, empty tap and network recovery" :
                          demo === 9 ? "Pomodoro presets, four rounds and long break" :
                          demo === 8 ? "Desk note toggle, reply position and state changes" :
                          demo === 7 ? "Inline reply gestures, local refresh and stale responses" :
                          demo === 6 ? "Bobo startup, direct timer shortcut and return" :
                          demo === 5 ? "Bobo motion, touch interruption and live state" :
                          demo === 4 ? "boboView offline footer walk and turn" :
                          demo === 3 ? "boboView footer walk, card refresh, LAN loss and return" :
                          demo === 2 ? "Retained Rice work animation" :
                          demo ? "offline demo" : "focus room, live Codex and reconnection",
                locale, "rotation", rotation);
}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zig", default="zig", help="path to Zig if it is not on PATH")
    parser.add_argument("--node", default="node", help="path to Node if it is not on PATH")
    args = parser.parse_args()
    source = (TESTS.parent / "fullscreen.c").read_text(encoding="utf-8")
    with TemporaryDirectory(prefix="kobo-fullscreen-") as folder:
        staging = Path(folder)
        for name, (start, end) in SECTIONS.items():
            first = source.index(start)
            last = source.index(end, first)
            (staging / (name + ".inc")).write_text(source[first:last], encoding="utf-8")
        wasm = staging / "fullscreen.wasm"
        subprocess.run(
            [args.zig, "cc", "-target", "wasm32-freestanding", "-O2", "-fno-builtin",
             "-Wl,--no-entry", "-Wl,--export-memory", "-Wl,-z,stack-size=1048576",
             "-I", folder, str(TESTS / "fullscreen_sim.c"), "-o", str(wasm)],
            cwd=ROOT, check=True,
        )
        subprocess.run(
            [args.node, "--input-type=module", "-"], input=RUNNER, text=True,
            env={**os.environ, "KOBO_SIM_WASM": str(wasm)}, cwd=ROOT, check=True,
        )


if __name__ == "__main__":
    main()
