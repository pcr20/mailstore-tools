"""Phase 4 draft: live-instance logic against fakes (no MailStore, no Windows)."""
import os
import subprocess

import pytest

from mailarchive import live, paul_tools
from mailarchive.config import Config

PLIST = [dict(id=3, name="Lupin IMAP", connector="imap", type="A"),
         dict(id=7, name="Paul Gmail", connector="gmail", type="A")]
IDLE = lambda: '"System Idle Process","0","Services","0","8 K"\n"explorer.exe","4321","Console","1","90,000 K"\n'
BUSY = lambda: IDLE() + '"MailStoreHome.exe","9876","Console","1","250,000 K"\n'


@pytest.fixture
def cfg(tmp_path):
    return Config(dict(data_dir=str(tmp_path / "Data"),
                       live=dict(exe=r"C:\MS\MailStoreHomePortable.exe", timeout=60,
                                 download_dir=str(tmp_path / "dl"))), str(tmp_path / "set"))


class FakeProc:
    def __init__(self, code=0, hang=False):
        self.code, self.hang = code, hang

    def wait(self, timeout=None):
        if self.hang:
            raise subprocess.TimeoutExpired("x", timeout)
        return self.code


def test_running_detection(cfg):
    s = live.live_settings(cfg)
    assert live.running(s, IDLE) == [] and live.running(s, BUSY) == ["MailStoreHome.exe"]


def test_refuses_when_mailstore_is_open(cfg):
    started = []
    out = live.archive_run(cfg, "7", plist=PLIST, tasklist=BUSY, popen=lambda *a, **k: started.append(a))
    assert out["outcome"] == "refused" and not started


def test_run_builds_command_and_reports(cfg):
    seen = {}

    def popen(cmd, **kw):
        seen["cmd"] = cmd
        return FakeProc(0)

    out = live.archive_run(cfg, "paul gmail", plist=PLIST, tasklist=IDLE, popen=popen)
    assert seen["cmd"] == r'"C:\MS\MailStoreHomePortable.exe" /c archive --id="7"'
    assert out["outcome"] == "completed" and out["profile_id"] == 7 and out["exit_code"] == 0
    assert live.archive_run(cfg, 3, plist=PLIST, tasklist=IDLE, popen=lambda c, **k: FakeProc(2))["outcome"] == "failed"


def test_timeout_leaves_it_running(cfg):
    out = live.archive_run(cfg, 3, plist=PLIST, tasklist=IDLE, popen=lambda c, **k: FakeProc(hang=True))
    assert out["outcome"] == "timeout" and "left running" in out["note"]


def test_waits_for_real_process_after_launcher_exits(cfg):
    states = [BUSY(), BUSY(), IDLE()]
    calls = {"n": 0}

    def tasklist():
        calls["n"] += 1
        if calls["n"] == 1:
            return IDLE()                       # the pre-flight check
        return states.pop(0) if states else IDLE()

    out = live.archive_run(cfg, 3, plist=PLIST, tasklist=tasklist, popen=lambda c, **k: FakeProc(0),
                           sleep=lambda s: None)
    assert out["outcome"] == "completed" and not states


def test_profile_resolution():
    assert live.resolve_profile("3", PLIST)["name"] == "Lupin IMAP"
    assert live.resolve_profile("LUPIN imap", PLIST)["id"] == 3
    with pytest.raises(live.LiveError):
        live.resolve_profile("nope", PLIST)
    with pytest.raises(live.LiveError):
        live.resolve_profile("x", [dict(id=1, name="x"), dict(id=2, name="X")])


def test_profiles_shape(cfg):
    rows = [(3, "Lupin IMAP ", "imap    ", "A")]
    assert live.profiles(cfg, source_factory=lambda: rows) == [dict(id=3, name="Lupin IMAP", connector="imap", type="A")]


def test_temp_dir_must_be_outside_synced_folders():
    with pytest.raises(live.LiveError):
        live.check_temp_dir(r"C:\Users\x\OneDrive\Apps\tmp")
    assert live.check_temp_dir(r"C:\Temp\mailarchive")


def test_refresh_refuses_while_open_and_reports_new_mail(cfg):
    with pytest.raises(live.LiveError):
        live.refresh_index(cfg, tasklist=BUSY, build=lambda *a, **k: 1 / 0)
    called = {}

    def build(c, **kw):
        called.update(kw)
        return dict(ok=True)

    out = live.refresh_index(cfg, tasklist=IDLE, build=build)
    assert out == dict(ok=True, new_messages=0, messages=0) and called["optimize"] is False


def test_fingerprint_detects_change(tmp_path):
    d = tmp_path / "Data"
    d.mkdir()
    (d / "MailStoreFileGroup.key").write_text("k")
    (d / "1.dat").write_bytes(b"abc")
    a = live.archive_fingerprint(str(d))
    assert a["MailStoreFileGroup.key"][2] and a["1.dat"][2] is None
    assert a == live.archive_fingerprint(str(d))
    (d / "1.dat").write_bytes(b"abcd")
    assert a != live.archive_fingerprint(str(d))


def test_live_tool_set_matches_historic_names(built, tmp_path):
    a, ids, cfg0 = built
    setdir = os.path.dirname(cfg0.index)
    tools = paul_tools.live_tools(setdir)
    from mailarchive.tools import make_tools
    assert set(make_tools(None)) <= set(tools)
    assert {"mail_archive_run", "mail_archive_profiles", "mail_archive_refresh"} <= set(tools)
    seen = []
    paul_tools.register(lambda fn, name, description: seen.append((name, bool(description))), setdir)
    assert len(seen) == len(tools) and all(d for _n, d in seen)
