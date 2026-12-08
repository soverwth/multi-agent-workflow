"""Package an offline product page as a Windows x64 desktop application."""

from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import tempfile
import urllib.request
import zipfile
from pathlib import Path

WINDOWS_EXECUTABLE = "application.exe"
WINDOWS_EXECUTABLE_KIND = "windows-executable"
_SDK_VERSION = "1.0.3537.50"
_SDK_SHA256 = "5ea526bbd728adda0da4d31219267e96460494a427e4894c4e09d9f320f4b9aa"
_SDK_ARCHIVE = f"microsoft.web.webview2.{_SDK_VERSION}.nupkg"
_SDK_URL = f"https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/{_SDK_VERSION}/{_SDK_ARCHIVE}"
_SDK_FILES = {
    "Microsoft.Web.WebView2.Core.dll": "lib/net462/Microsoft.Web.WebView2.Core.dll",
    "Microsoft.Web.WebView2.WinForms.dll": "lib/net462/Microsoft.Web.WebView2.WinForms.dll",
    "WebView2Loader.dll": "runtimes/win-x64/native/WebView2Loader.dll",
}


def windows_compiler() -> Path:
    if os.name != "nt":
        raise RuntimeError("PACKAGE_UNAVAILABLE: Windows x64 打包需要 Windows 构建机。")
    compiler = Path(os.environ.get("SystemRoot", "C:/Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    if not compiler.is_file():
        raise RuntimeError("PACKAGE_UNAVAILABLE: 找不到 .NET Framework C# 编译器。")
    return compiler


def _sdk_archive(cache: Path) -> Path:
    cache.mkdir(parents=True, exist_ok=True)
    archive = cache / _SDK_ARCHIVE
    if archive.is_file() and hashlib.sha256(archive.read_bytes()).hexdigest() == _SDK_SHA256:
        return archive
    with urllib.request.urlopen(_SDK_URL, timeout=20) as response:
        data = response.read(12 * 1024 * 1024)
    if hashlib.sha256(data).hexdigest() != _SDK_SHA256:
        raise RuntimeError("PACKAGE_FAILED: WebView2 SDK 的 SHA-256 校验失败。")
    with tempfile.TemporaryDirectory(prefix="webview2-", dir=cache) as directory:
        downloaded = Path(directory) / _SDK_ARCHIVE
        downloaded.write_bytes(data)
        os.replace(downloaded, archive)
    return archive


def build_windows_executable(html: str, *, cache: Path | None = None) -> bytes:
    compiler = windows_compiler()
    sdk = _sdk_archive(cache or Path(__file__).resolve().parents[3] / "work" / "package-tools")
    with tempfile.TemporaryDirectory(prefix="workflow-package-") as directory:
        staging = Path(directory)
        with zipfile.ZipFile(sdk) as archive:
            for name, member in _SDK_FILES.items():
                (staging / name).write_bytes(archive.read(member))
        page = html.encode("utf-8")
        (staging / "index.html").write_bytes(page)
        host = Path(__file__).with_name("windows_host.cs")
        arguments = [str(compiler), "/nologo", "/target:winexe", "/platform:x64", "/optimize+", "/codepage:65001"]
        arguments.extend([f"/out:{WINDOWS_EXECUTABLE}", "/reference:System.Windows.Forms.dll", "/reference:System.Drawing.dll"])
        arguments.extend(f"/reference:{name}" for name in _SDK_FILES if name.startswith("Microsoft."))
        arguments.extend(f"/resource:{name},{name}" for name in ["index.html", *_SDK_FILES])
        compiled = subprocess.run(
            [*arguments, str(host)], cwd=staging, capture_output=True, timeout=45,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if compiled.returncode:
            detail = (compiled.stdout + compiled.stderr).decode(errors="replace").strip()
            raise RuntimeError(f"PACKAGE_FAILED: Windows EXE 编译失败。{detail[:1500]}")
        executable = staging / WINDOWS_EXECUTABLE
        binary = executable.read_bytes()
        if not binary.startswith(b"MZ"):
            raise RuntimeError("PACKAGE_FAILED: 编译器未产出 Windows EXE。")
        verified = subprocess.run(
            [str(executable), "--verify-package", hashlib.sha256(page).hexdigest()], cwd=staging,
            timeout=20, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if verified.returncode:
            raise RuntimeError("PACKAGE_FAILED: EXE 内嵌应用校验失败。")
        return binary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("html", type=Path)
    parser.add_argument("exe", type=Path)
    args = parser.parse_args()
    binary = build_windows_executable(args.html.read_text(encoding="utf-8"))
    args.exe.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="package-write-", dir=args.exe.parent) as directory:
        result = Path(directory) / WINDOWS_EXECUTABLE
        result.write_bytes(binary)
        os.replace(result, args.exe)


if __name__ == "__main__":
    main()
