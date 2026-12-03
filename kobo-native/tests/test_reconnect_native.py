"""Run the ARM bridge's portable reconnect validators under WASI and Node."""

import argparse
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


RUNNER = """
import fs from 'node:fs';
import { WASI } from 'node:wasi';
const wasi = new WASI({ version: 'preview1', preopens: { '/profile': process.env.BOBO_SIM_DIR } });
const module = await WebAssembly.compile(fs.readFileSync(process.env.BOBO_SIM_WASM));
wasi.start(await WebAssembly.instantiate(module, wasi.getImportObject()));
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zig", default="zig")
    parser.add_argument("--node", default="node")
    args = parser.parse_args()
    tests = Path(__file__).resolve().parent
    with TemporaryDirectory(prefix="bobo-kobo-reconnect-test-") as folder:
        sim = Path(folder)
        obj = sim / "reconnect_crypto.o"
        wasm = sim / "reconnect.wasm"
        subprocess.run([args.zig, "build-obj", "-target", "wasm32-wasi", "-O", "ReleaseSmall",
                        "-femit-bin=" + str(obj), str(tests.parent / "reconnect_crypto.zig")], check=True)
        subprocess.run([args.zig, "cc", "-target", "wasm32-wasi", "-O2", "-UNDEBUG", str(tests / "reconnect_sim.c"),
                        str(obj), "-o", str(wasm)], check=True)
        subprocess.run([args.node, "--input-type=module", "-"], input=RUNNER, text=True,
                       env={**os.environ, "BOBO_SIM_WASM": str(wasm), "BOBO_SIM_DIR": str(sim)}, check=True)
        assert (sim / "reconnect-ip.kdp").read_text(encoding="ascii") == "192.168.110.213\n"


if __name__ == "__main__":
    main()
