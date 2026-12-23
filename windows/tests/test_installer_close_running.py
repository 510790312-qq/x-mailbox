"""Installer must close a running X邮箱 before overwriting its files.

A running pythonw.exe locks python\\*.pyd; without this, every upgrade
since the windowless launch surfaced NSIS's raw "cannot open file for
writing" dialog (freddy, v43 install). The close helper may only touch
processes running from the install directory.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_installer_closes_running_instance_before_writing_files():
    nsi = _read("installer.nsi")
    section = nsi.index('Section "安装 X邮箱"')
    call = nsi.index("Call CloseRunningXMailbox", section)
    write = nsi.index('File /r "${STAGING}\\*.*"', section)
    assert call < write


def test_uninstaller_closes_running_instance_before_deleting():
    nsi = _read("installer.nsi")
    section = nsi.index('Section "Uninstall"')
    call = nsi.index("Call un.CloseRunningXMailbox", section)
    delete = nsi.index('RMDir /r "$INSTDIR\\python"', section)
    assert call < delete


def test_close_failure_shows_chinese_guidance_not_raw_lock_dialog():
    nsi = _read("installer.nsi")
    assert "退出 X邮箱" in nsi
    assert "任务管理器" in nsi
    assert "Abort" in nsi


def test_close_helper_only_touches_install_dir_processes():
    script = _read("close-running.ps1")
    # Filtered by executable path under the install directory...
    assert "ExecutablePath.StartsWith($root" in script
    assert "OrdinalIgnoreCase" in script
    # ...graceful exit via the app's own shutdown endpoint first...
    assert "/api/shutdown" in script
    assert "X-CSRF-Token" in script
    # ...and force-stop only that filtered list, never a blanket
    # kill-by-image-name that would hit unrelated python processes.
    assert "Stop-Process -Id $proc.ProcessId" in script
    code = "\n".join(
        line for line in script.splitlines()
        if not line.lstrip().startswith("#")
    ).lower()
    assert "taskkill" not in code
    assert "pythonw.exe" not in code
    assert "python.exe" not in code


def test_pc_version_strings_agree():
    launcher = re.search(
        r'"XIAOPINGGUO_VERSION":\s*"([^"]+)"', _read("launcher.py")
    ).group(1)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}[a-z]", launcher)
    assert f"版本 {launcher}" in _read("mail_manager/static/index.html")
    assert f'!define VERSION "{launcher}"' in _read("installer.nsi")
    assert f'VERSION:-{launcher}' in _read("build-windows-installer.sh")
