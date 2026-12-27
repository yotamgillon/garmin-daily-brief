"""Every CLI command must be wired to a handler, and the handlers must run without NameErrors."""

import pytest

from garmin_brief import cli

COMMANDS = ["login", "fetch", "digest", "backfill", "morning", "schedule", "setup", "doctor", "sync-status"]


def test_every_subcommand_has_a_handler_function():
    for name in COMMANDS:
        assert hasattr(cli, f"cmd_{name.replace('-', '_')}"), name


def test_every_registered_subcommand_is_covered_by_this_test():
    parser = cli.build_parser()
    sub = next(a for a in parser._actions if a.dest == "command")
    assert sorted(sub.choices) == sorted(COMMANDS)      # add new commands here so they get a handler check


def test_main_dispatches_each_command(monkeypatch):
    called = []
    for name in COMMANDS:
        monkeypatch.setattr(cli, f"cmd_{name.replace('-', '_')}", lambda *a, _n=name, **k: called.append(_n) or 0)
    argv = {
        "login": ["login"], "fetch": ["fetch", "--date", "2026-03-01"], "digest": ["digest", "--day", "yesterday"],
        "backfill": ["backfill"], "morning": ["morning"], "schedule": ["schedule", "status"], "setup": ["setup"],
        "doctor": ["doctor"], "sync-status": ["sync-status"],
    }
    for name in COMMANDS:
        assert cli.main(argv[name]) == 0
    assert called == COMMANDS


def test_schedule_status_runs_end_to_end_without_errors(monkeypatch, capsys):
    from garmin_brief.platform.base import ScheduleStatus
    monkeypatch.setattr("garmin_brief.platform.schedule_status", lambda: ScheduleStatus(True, "daily 09:45", "loaded"))
    assert cli.main(["schedule", "status"]) == 0
    assert "installed: True" in capsys.readouterr().out


def test_login_needed_exits_3_with_instruction(monkeypatch, capsys):
    from garmin_brief import garmin_client as gcl
    monkeypatch.setattr(cli, "load_config", lambda: __import__("garmin_brief.config", fromlist=["Config"]).Config())
    monkeypatch.setattr(gcl.GarminSession, "from_tokens", classmethod(lambda cls: (_ for _ in ()).throw(gcl.LoginRequired("none"))))
    assert cli.main(["fetch", "--date", "2026-03-01"]) == 3
    assert "python -m garmin_brief login" in capsys.readouterr().err
