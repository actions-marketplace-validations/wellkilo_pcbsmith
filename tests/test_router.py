"""Freerouting wrapper: progress parsing, giving up on boards that will not route, timeouts."""

import sys
import textwrap

from pcbsmith.router import Freerouting, parse_unrouted


def _fake(tmp_path, body: str):
    """A stand-in for the Freerouting CLI: a Python script (a .cmd wrapper on Windows)."""
    if sys.platform == "win32":
        script = tmp_path / "fake_freerouting.py"
        script.write_text(textwrap.dedent(body))
        exe = tmp_path / "fake-freerouting.cmd"
        exe.write_text(f'@"{sys.executable}" "{script}" %*\r\n')
    else:
        exe = tmp_path / "fake-freerouting"
        exe.write_text(f"#!{sys.executable}\n" + textwrap.dedent(body))
        exe.chmod(0o755)
    dsn = tmp_path / "b.dsn"
    dsn.write_text("(pcb b)")
    return Freerouting(exe), dsn, tmp_path / "b.ses"


def test_parse_unrouted():
    log = "started with 45 unrouted nets\npass #1 (7 unrouted and 0 violations)\npass #2 (0 unrouted and 0 violations)"
    assert parse_unrouted(log) == 0
    assert parse_unrouted("nothing here") is None


def test_gives_up_when_patience_runs_out(tmp_path):
    fr, dsn, ses = _fake(tmp_path, """
        import sys, time
        for n in (9, 4, 3, 5, 3):
            print(f"pass completed with score 1 ({n} unrouted and 0 violations)", flush=True)
            time.sleep(0.2)
        time.sleep(30)
    """)
    run = fr.route(dsn, ses, patience=2, timeout=20)
    assert not run.ok and run.unrouted == 3 and run.seconds < 10
    assert "gave up" in run.log_tail[-1]


def test_complete_route_is_not_cut_short(tmp_path):
    fr, dsn, ses = _fake(tmp_path, """
        import sys, time
        out = sys.argv[sys.argv.index("-do") + 1]
        print("pass (2 unrouted and 0 violations)", flush=True)
        print("pass (0 unrouted and 0 violations)", flush=True)
        time.sleep(2.5)                      # "optimizing" past the patience limit
        open(out, "w").write("(session b)")
    """)
    run = fr.route(dsn, ses, patience=1, timeout=20)
    assert run.ok and run.unrouted == 0


def test_timeout(tmp_path):
    fr, dsn, ses = _fake(tmp_path, """
        import time
        print("pass (0 unrouted and 0 violations)", flush=True)
        time.sleep(30)
    """)
    run = fr.route(dsn, ses, timeout=1)
    assert not run.ok and "timed out" in run.log_tail[-1]


def test_keeps_going_while_it_improves(tmp_path):
    fr, dsn, ses = _fake(tmp_path, """
        import time
        for n in range(9, 1, -1):
            print(f"pass ({n} unrouted and 0 violations)", flush=True)
            time.sleep(0.25)
        time.sleep(30)
    """)
    run = fr.route(dsn, ses, patience=1.0, timeout=20)
    # past the 1 s patience, but a connection fewer every 0.25 s: stopped only after the last gain
    assert not run.ok and run.unrouted == 2 and 2.0 < run.seconds < 6


def test_docker_paths_on_windows(tmp_path):
    from pcbsmith.kicad import KiCadCli
    cli = KiCadCli("docker", "docker", "kicad/kicad:10.0.9-full")
    board = str(tmp_path / "b" / "board.kicad_pcb")
    cmd = cli._cmd(["pcb", "drc", "-o", str(tmp_path / "b" / "drc.json"), board, "--format", "json"], tmp_path,
                   windows=True)
    assert cmd[cmd.index("-v") + 1] == f"{tmp_path.resolve()}:/work" and cmd[cmd.index("-w") + 1] == "/work"
    assert cmd[-4:] == ["/work/b/drc.json", "/work/b/board.kicad_pcb", "--format", "json"]
