import dataclasses
import plistlib
import subprocess
from pathlib import Path

import pytest

from garmin_brief.config import Config
from garmin_brief.platform import macos_schedule as mac
from garmin_brief.platform import windows_schedule as win
from garmin_brief.platform.base import JobSpec, ScheduleError
from garmin_brief.schedule import make_job_spec

SPEC = JobSpec(Path("/Users/me/projects/garmin-daily-brief"), "/opt/homebrew/bin/uv", ((9, 45), (10, 5), (10, 25), (10, 45)),
               claude_path="/Users/me/.local/bin/claude", logs_dir=Path("/Users/me/projects/garmin-daily-brief/logs"))


def spec_in(tmp_path):
    return dataclasses.replace(SPEC, logs_dir=tmp_path / "logs")


class Recorder:
    def __init__(self, results=None):
        self.calls, self.results = [], results or {}

    def __call__(self, cmd):
        self.calls.append(cmd)
        rc, out = self.results.get(cmd[1] if len(cmd) > 1 else cmd[0], (0, ""))
        return subprocess.CompletedProcess(cmd, rc, stdout=out, stderr="err" if rc else "")


def test_spec_time_and_uv_command():
    assert SPEC.time_text == "09:45" and SPEC.interval_minutes == 20
    assert SPEC.schedule_text == "daily 09:45, 10:05, 10:25, 10:45"
    assert SPEC.run_args() == ["/opt/homebrew/bin/uv", "run", "--quiet", "--project", str(SPEC.project_root),
                               "python", "-m", "garmin_brief", "morning", "--scheduled"]


def test_plist_runs_morning_under_caffeinate_at_configured_time():
    p = mac.build_plist(SPEC)
    assert p["ProgramArguments"][:3] == ["/usr/bin/caffeinate", "-i", "/opt/homebrew/bin/uv"]
    assert p["ProgramArguments"][-4:] == ["-m", "garmin_brief", "morning", "--scheduled"]
    # one calendar trigger per attempt: a trigger missed while asleep fires on wake, no run waits in-process
    assert p["StartCalendarInterval"] == [{"Hour": 9, "Minute": 45}, {"Hour": 10, "Minute": 5},
                                          {"Hour": 10, "Minute": 25}, {"Hour": 10, "Minute": 45}]
    assert "StartInterval" not in p and "KeepAlive" not in p
    assert p["WorkingDirectory"] == str(SPEC.project_root)


def test_plist_path_lets_launchd_find_uv_and_claude():
    path = mac.build_plist(SPEC)["EnvironmentVariables"]["PATH"].split(":")
    assert path[0] == "/opt/homebrew/bin" and "/Users/me/.local/bin" in path and "/usr/bin" in path
    assert len(path) == len(set(path))


def test_plist_contains_no_secrets_or_health_data():
    text = plistlib.dumps(mac.build_plist(SPEC)).decode()
    for needle in ("password", "token", "garmin_tokens", "config.toml"):
        assert needle not in text.lower()


def test_install_replaces_existing_job_then_bootstraps(tmp_path):
    run = Recorder({"bootout": (3, "")})            # bootout fails when nothing is loaded: must be ignored
    path = mac.install(spec_in(tmp_path), path=tmp_path / "x.plist", run=run)
    cmds = [c[:2] for c in run.calls]
    assert cmds == [["launchctl", "bootout"], ["launchctl", "bootstrap"]]
    assert run.calls[1][-1] == str(path) and run.calls[1][2].startswith("gui/")
    assert plistlib.loads(path.read_bytes())["Label"] == mac.LABEL


def test_install_failure_is_reported(tmp_path):
    run = Recorder({"bootstrap": (5, "")})
    with pytest.raises(ScheduleError, match="bootstrap failed"):
        mac.install(spec_in(tmp_path), path=tmp_path / "x.plist", run=run)


def test_remove_unloads_and_deletes_file(tmp_path):
    p = tmp_path / "x.plist"
    mac.install(spec_in(tmp_path), path=p, run=Recorder())
    run = Recorder()
    assert mac.remove(path=p, run=run) is True and not p.exists()
    assert run.calls[0][:2] == ["launchctl", "bootout"]
    assert mac.remove(path=p, run=Recorder()) is False


def test_status_not_installed_and_loaded(tmp_path):
    p = tmp_path / "x.plist"
    assert mac.status(path=p, run=Recorder()).installed is False
    mac.install(spec_in(tmp_path), path=p, run=Recorder())
    out = "gui/501/com.x = {\n\tstate = not running\n\tlast exit code = 0\n\truns = 4\n}\n"
    st = mac.status(path=p, run=Recorder({"print": (0, out)}))
    assert st.installed and st.schedule == "daily 09:45, 10:05, 10:25, 10:45"
    assert st.times == ("09:45", "10:05", "10:25", "10:45")
    assert st.project == str(SPEC.project_root)
    assert "state: not running" in st.detail and "last exit code: 0" in st.detail and "runs: 4" in st.detail
    assert "not loaded" in mac.status(path=p, run=Recorder({"print": (113, "")})).detail


def test_windows_xml_catches_up_missed_runs_and_runs_daily():
    xml = win.build_xml(SPEC)
    assert "<StartWhenAvailable>true</StartWhenAvailable>" in xml      # run ASAP after a missed start
    assert "T09:45:00</StartBoundary>" in xml and "<DaysInterval>1</DaysInterval>" in xml
    # repeats every 20 min through the last retry (10:45 = 60 min after the first; +1 so it is included)
    assert "<Interval>PT20M</Interval><Duration>PT61M</Duration>" in xml
    assert "<StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>" in xml
    assert "<LogonType>InteractiveToken</LogonType>" in xml and "RunLevel>LeastPrivilege" in xml   # no admin, toasts work
    assert "<Command>/opt/homebrew/bin/uv</Command>" in xml and "garmin_brief morning" in xml


def test_windows_xml_escapes_paths_with_special_characters():
    spec = JobSpec(Path("C:/Users/A & B/<proj>"), "C:/Program Files/uv/uv.exe", ((7, 5),))
    xml = win.build_xml(spec)
    assert "A &amp; B" in xml and "&lt;proj&gt;" in xml
    import xml.etree.ElementTree as ET
    ET.fromstring(xml.split("?>", 1)[1])      # well-formed
    assert "C:/Program Files/uv/uv.exe" in xml and "T07:05:00" in xml and "<Repetition>" not in xml   # no retries => no repetition


def test_windows_install_writes_utf16_xml_and_forces_overwrite(tmp_path):
    seen = {}

    def run(cmd):
        xml_path = Path(cmd[cmd.index("/XML") + 1])
        seen["raw"] = xml_path.read_bytes()
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, "", "")

    assert win.install(SPEC, run=run) == win.TASK_NAME
    assert seen["raw"][:2] in (b"\xff\xfe", b"\xfe\xff") and "StartWhenAvailable" in seen["raw"].decode("utf-16")
    assert seen["cmd"][:2] == ["schtasks", "/Create"] and "/F" in seen["cmd"]


def test_windows_status_parsing_and_missing_task():
    out = "TaskName: \\x\nStatus: Ready\nLast Run Time: 12/27/2026 9:45:00 AM\nLast Result: 0\nNext Run Time: 12/28/2026 9:45:00 AM\nStart Time: 9:45:00 AM\n"
    st = win.status(run=Recorder({"/Query": (0, out)}))
    assert st.installed and "Status: Ready" in st.detail and "Last Result: 0" in st.detail
    assert win.status(run=Recorder({"/Query": (1, "")})).installed is False
    assert win.remove(run=Recorder({"/Delete": (1, "")})) is False


def test_make_job_spec_uses_config_time(monkeypatch):
    monkeypatch.setattr("garmin_brief.schedule.shutil.which", lambda n: f"/bin/{n}")
    spec = make_job_spec(Config(morning_time="09:45"))
    assert (spec.hour, spec.minute, spec.uv_path, spec.claude_path) == (9, 45, "/bin/uv", "/bin/claude")
    assert spec.times == ((9, 45), (10, 5), (10, 25), (10, 45))


def test_make_job_spec_requires_uv(monkeypatch):
    monkeypatch.setattr("garmin_brief.schedule.shutil.which", lambda n: None)
    with pytest.raises(ScheduleError, match="uv"):
        make_job_spec(Config())
