"""Windows toast notifications through PowerShell (no extra dependencies).

Title, message and the file to open are passed through environment variables, so
no user text is ever spliced into PowerShell code (no quoting problems, no injection).
Not exercised on a real Windows machine by the test suite: command construction only.
"""

from __future__ import annotations

import base64
import os
import subprocess

from garmin_brief.platform.base import Notification, NotifyError

TOAST_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$title = [System.Security.SecurityElement]::Escape($env:GB_TITLE)
$msg = [System.Security.SecurityElement]::Escape($env:GB_MESSAGE)
$launch = ''
if ($env:GB_OPEN) {
  $uri = [System.Security.SecurityElement]::Escape(([System.Uri]$env:GB_OPEN).AbsoluteUri)
  $launch = " activationType=`"protocol`" launch=`"$uri`""
}
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml("<toast$launch><visual><binding template=`"ToastGeneric`"><text>$title</text><text>$msg</text></binding></visual></toast>")
$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
$appId = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show($toast)
"""


def encoded_script() -> str:
    return base64.b64encode(TOAST_SCRIPT.encode("utf-16-le")).decode("ascii")


def build_command() -> list[str]:
    return ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded_script()]


def build_env(note: Notification) -> dict[str, str]:
    env = dict(os.environ)
    env["GB_TITLE"] = note.title
    env["GB_MESSAGE"] = note.message
    env["GB_OPEN"] = str(note.open_path.resolve()) if note.open_path else ""
    return env


def send(note: Notification) -> str:
    try:
        subprocess.run(build_command(), env=build_env(note), check=True, capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        raise NotifyError(f"notification failed: {type(exc).__name__}") from exc
    return "powershell-toast"
