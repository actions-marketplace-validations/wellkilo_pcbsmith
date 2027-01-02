"""Smoke-test a built wheel in isolation against the README and the Playground library."""

import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
PLAY = ROOT / "docs" / "playground"


def check(wheel: Path) -> None:
    with TemporaryDirectory() as folder:
        work = Path(folder)
        target = work / "installed"
        subprocess.run([sys.executable, "-m", "pip", "install", "--no-index", "--no-deps", "--target", str(target),
                        str(wheel.resolve())], cwd=work, check=True)
        env = dict(os.environ, PYTHONPATH=str(target), PCBSMITH_KICAD_SHARE=str(work), PCBSMITH_CACHE=str(work / "cache"))
        lib = json.loads((PLAY / "kicadlib.json").read_text(encoding="utf-8"))
        for key, text in lib["footprints"].items():
            group, name = key.split(":")
            dest = work / "footprints" / f"{group}.pretty" / f"{name}.kicad_mod"
            dest.parent.mkdir(exist_ok=True, parents=True)
            dest.write_text(text, encoding="utf-8")
        (work / "symbols").mkdir()
        for group, text in lib["symbols"].items():
            (work / "symbols" / f"{group}.kicad_sym").write_text(text, encoding="utf-8")

        def run(*args):
            return subprocess.check_output([sys.executable, "-m", "pcbsmith", *args], cwd=work, env=env, text=True)

        for readme in ("README.md", "README.zh-CN.md"):
            spec = (ROOT / readme).read_text(encoding="utf-8").split("```yaml\n", 1)[1].split("```", 1)[0]
            (work / "intro.yaml").write_text(spec, encoding="utf-8")
            result = json.loads(run("check", "intro.yaml", "--json"))
            assert result["ok"] and result["parts"] == 8 and result["nets"] == 6, result
        run("init", "--example", "bme280-probe")
        probe = (work / "bme280-probe.yaml").read_text(encoding="utf-8")
        assert (ROOT / "examples" / "bme280-probe.yaml").read_text(encoding="utf-8") in probe
        preview = subprocess.check_output(
            [sys.executable, "-c", "from pcbsmith.playground import run; import sys; print(run(sys.stdin.read(), route=True))"],
            input=probe, cwd=work, env=env, text=True)
        route = json.loads(preview)["stats"]["routing"]
        assert route["routed"] == route["total"] > 0 and not route["violations"], route
        result = json.loads(run("check", "bme280-probe.yaml", "--json"))
        assert result["ok"] and result["board"] == [24, 18] and result["nets"] == 4, result
        print(f"{wheel.name}: both READMEs and bme280-probe passed")


if __name__ == "__main__":
    manifest = json.loads((PLAY / "manifest.json").read_text(encoding="utf-8"))
    check(PLAY / manifest["wheel"])
    for path in sys.argv[1:]:
        check(Path(path))
