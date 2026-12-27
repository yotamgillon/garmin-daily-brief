"""Windows scheduler: Task Scheduler, driven by `schtasks` with an XML definition.

The XML is needed because `schtasks /Create` flags cannot set "run as soon as possible
after a scheduled start is missed" (StartWhenAvailable). Not run on a real Windows
machine by the test suite: only command and XML construction are tested.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Callable
from xml.sax.saxutils import escape

from garmin_brief.platform.base import JobSpec, ScheduleError, ScheduleStatus

TASK_NAME = "GarminDailyBrief-Morning"
Runner = Callable[[list[str]], "subprocess.CompletedProcess[str]"]


def _run(cmd: list[str]) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(cmd, capture_output=True, text=True, timeout=60)


def _repetition(spec: JobSpec) -> str:
    """Repeat the trigger every interval until the last retry time (+1 min so it is included)."""
    if spec.interval_minutes <= 0 or len(spec.times) < 2:
        return ""
    duration = (len(spec.times) - 1) * spec.interval_minutes + 1
    return (f"<Repetition><Interval>PT{spec.interval_minutes}M</Interval>"
            f"<Duration>PT{duration}M</Duration><StopAtDurationEnd>false</StopAtDurationEnd></Repetition>")


def build_xml(spec: JobSpec) -> str:
    args = spec.run_args()
    command, arguments = args[0], subprocess.list2cmdline(args[1:])
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Garmin daily brief: fetch data, summarize with Claude, notify.</Description></RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>2026-01-01T{spec.hour:02d}:{spec.minute:02d}:00</StartBoundary>
      {_repetition(spec)}
      <Enabled>true</Enabled>
      <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author"><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <StartWhenAvailable>true</StartWhenAvailable>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <RunOnlyIfNetworkAvailable>true</RunOnlyIfNetworkAvailable>
    <ExecutionTimeLimit>PT3H</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(command)}</Command>
      <Arguments>{escape(arguments)}</Arguments>
      <WorkingDirectory>{escape(str(spec.project_root))}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def install(spec: JobSpec, *, name: str = TASK_NAME, run: Runner = _run) -> str:
    with tempfile.TemporaryDirectory(prefix="garmin-brief-task-") as tmp:
        xml_path = Path(tmp) / "task.xml"
        xml_path.write_text(build_xml(spec), encoding="utf-16")  # schtasks /XML expects UTF-16
        proc = run(["schtasks", "/Create", "/TN", name, "/XML", str(xml_path), "/F"])
    if proc.returncode != 0:
        raise ScheduleError(f"schtasks /Create failed: {(proc.stderr or proc.stdout).strip()}")
    return name


def remove(*, name: str = TASK_NAME, run: Runner = _run) -> bool:
    proc = run(["schtasks", "/Delete", "/TN", name, "/F"])
    return proc.returncode == 0


def status(*, name: str = TASK_NAME, run: Runner = _run) -> ScheduleStatus:
    proc = run(["schtasks", "/Query", "/TN", name, "/FO", "LIST", "/V"])
    if proc.returncode != 0:
        return ScheduleStatus(False, detail="not installed")
    info = {}
    for line in proc.stdout.splitlines():
        k, sep, v = line.partition(":")
        if sep:
            info[k.strip()] = v.strip()
    detail = ", ".join(f"{k}: {info[k]}" for k in ("Status", "Last Run Time", "Last Result", "Next Run Time") if k in info)
    found = re.search(r'--project\s+(?:"([^"]+)"|(\S+))', info.get("Task To Run", ""))
    project = (found.group(1) or found.group(2)) if found else None
    return ScheduleStatus(True, info.get("Start Time") and f"daily {info['Start Time']}", detail, None, project)
