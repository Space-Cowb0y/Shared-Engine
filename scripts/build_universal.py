#!/usr/bin/env python3
"""Compile la DLL universelle `version.dll` (sans aucun fichier Dofus ni JSON requis au build time).

Tous les symboles IL2CPP (`symbols.json`) et le profil de patch (`profile.json`) sont chargés
et assemblés en mémoire au démarrage de Dofus (ou générés à la volée par `shared-engine-migrator.exe`
lors d'une mise à jour du client).
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import subprocess
import sys

PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from scripts.artifact_publish import stage_artifact
from scripts.artifact_validation import verify_standalone_version_dll_exports
from scripts.core_build import CORE_DIR, CORE_SOURCES, core_source_sha256, verify_core_build, write_core_build_header

STANDALONE_DIR = PROJECT_DIR / "standalone"
UNIVERSAL_STANDALONE_SOURCES = (
    CORE_DIR / "host/hot_attach_client.cpp",
    STANDALONE_DIR / "host/background_host.cpp",
    STANDALONE_DIR / "host/background_surface.cpp",
    STANDALONE_DIR / "launcher/neutral_zaap_protocol.cpp",
    STANDALONE_DIR / "launcher/neutral_zaap_stub.cpp",
    STANDALONE_DIR / "host/standalone_host.cpp",
    STANDALONE_DIR / "bootstrap/runtime_patch_assembler.cpp",
    STANDALONE_DIR / "bootstrap/standalone_mem_patcher.cpp",
    STANDALONE_DIR / "bootstrap/standalone_version_proxy.cpp",
    STANDALONE_DIR / "diagnostics/crash_report.cpp",
    STANDALONE_DIR / "diagnostics/log_archive.cpp",
    STANDALONE_DIR / "diagnostics/sentry_guard.cpp",
    STANDALONE_DIR / "diagnostics/session_diagnostics.cpp",
    STANDALONE_DIR / "diagnostics/session_header.cpp",
    STANDALONE_DIR / "loading/startup_loading.cpp",
)


def resolve_vcvars64() -> Path:
    env_override = os.environ.get("VCVARS64_PATH")
    if env_override:
        p = Path(env_override)
        if p.is_file():
            return p

    pf86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
    pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    vswhere = pf86 / "Microsoft Visual Studio/Installer/vswhere.exe"
    if vswhere.is_file():
        try:
            inst = subprocess.check_output(
                [
                    str(vswhere), "-latest", "-products", "*",
                    "-requires", "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                    "-property", "installationPath",
                ],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
            if inst:
                cand = Path(inst) / "VC/Auxiliary/Build/vcvars64.bat"
                if cand.is_file():
                    return cand
        except (OSError, subprocess.SubprocessError):
            pass

    for root in (pf, pf86):
        for year in ("2022", "2026", "2019"):
            for edition in ("Enterprise", "Professional", "Community", "BuildTools"):
                cand = root / f"Microsoft Visual Studio/{year}/{edition}/VC/Auxiliary/Build/vcvars64.bat"
                if cand.is_file():
                    return cand
    raise RuntimeError("vcvars64.bat introuvable : installer Visual Studio / Build Tools C++ x64.")


@contextmanager
def _lock_work_directory(build_dir: Path):
    import msvcrt

    build_dir.mkdir(parents=True, exist_ok=True)
    with (build_dir / "universal-build.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise RuntimeError(f"Une compilation utilise déjà {build_dir}.") from error
        yield


def build_loading_resource(vcvars: Path, build_dir: Path, migrator_exe: Path | None = None) -> tuple[Path, Path]:
    msbuild = vcvars.parents[3] / "MSBuild/Current/Bin/amd64/MSBuild.exe"
    loading_dir = STANDALONE_DIR / "loading"
    project = loading_dir / "SharedLoading.csproj"
    output = build_dir / "loading"
    intermediate = build_dir / "loading-obj"
    subprocess.run(
        [
            str(msbuild), str(project), "/nologo", "/v:minimal", "/p:Configuration=Release",
            f"/p:OutputPath={output}{os.sep}", f"/p:IntermediateOutputPath={intermediate}{os.sep}",
        ],
        cwd=build_dir,
        check=True,
        timeout=180,
    )
    executable = output / "SharedLoading.exe"
    header = loading_dir / "startup_loading_resource.h"
    script = build_dir / "startup-loading.rc"
    rc_lines = [
        "#pragma code_page(65001)",
        f'#include "{header.as_posix()}"',
        f'SHARED_LOADING_RESOURCE RCDATA "{executable.as_posix()}"',
    ]
    if migrator_exe is not None:
        resolved = migrator_exe.resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"Migrator introuvable pour inclusion RCDATA : {resolved}")
        rc_lines.append(f'SHARED_MIGRATOR_RESOURCE RCDATA "{resolved.as_posix()}"')
    script.write_text("\n".join(rc_lines) + "\n", encoding="utf-8")
    return script, script.with_suffix(".res")


def build_universal_dll(output_dir: Path, build_dir: Path, migrator_exe: Path | None = None) -> Path:
    vcvars = resolve_vcvars64()
    output_dir = output_dir.resolve()
    build_dir = build_dir.resolve()
    with _lock_work_directory(build_dir):
        generated = build_dir / "generated"
        core_revision = write_core_build_header(generated)
        resource_script, loading_resource = build_loading_resource(vcvars, build_dir, migrator_exe=migrator_exe)
        output_dir.mkdir(parents=True, exist_ok=True)

        sources = " ".join(f'"{src}"' for src in (CORE_SOURCES + UNIVERSAL_STANDALONE_SOURCES))
        dll_out = output_dir / "version.dll"
        def_file = STANDALONE_DIR / "bootstrap/version_proxy.def"
        batch = build_dir / "compiler-universal.cmd"
        with stage_artifact(dll_out) as staged:
            commandes = (
                f'@echo off\ncall "{vcvars}" >nul\nif errorlevel 1 exit /b 1\n'
                f'rc /nologo /fo "{loading_resource}" "{resource_script}"\nif errorlevel 1 exit /b 1\n'
                f'cl /nologo /MP /Brepro /std:c++17 /O2 /W4 /WX /EHsc /MT /utf-8 /DUNICODE /D_UNICODE '
                f'/D_WIN32_WINNT=0x0A00 /DWINVER=0x0A00 /DNTDDI_VERSION=0x0A000002 '
                f'/DDOFUS_SHARED_ENGINE /I"{generated}" /I"{CORE_DIR}" /I"{PROJECT_DIR}" /LD {sources} '
                f'"{loading_resource}" /Fo"{build_dir}\\\\" /Fe"{staged}" '
                f'/link /DEF:"{def_file}" /Brepro /DEBUG:NONE /NOCOFFGRPINFO /INCREMENTAL:NO '
                f'/DYNAMICBASE /HIGHENTROPYVA /NXCOMPAT /CETCOMPAT '
                f'/IMPLIB:"{build_dir / "version.lib"}" kernel32.lib user32.lib gdi32.lib advapi32.lib dwmapi.lib shell32.lib ws2_32.lib bcrypt.lib ole32.lib setupapi.lib cabinet.lib\n'
                'exit /b %errorlevel%\n'
            )
            batch.write_text(commandes, encoding="utf-8")
            subprocess.run(
                [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", str(batch)],
                cwd=build_dir,
                env={k: v for k, v in os.environ.items() if k.upper() not in {"CL", "_CL_", "LINK", "_LINK_"}},
                check=True,
                timeout=240,
            )
            if core_source_sha256() != core_revision:
                raise RuntimeError("Les sources du cœur ont changé pendant la compilation.")
            verify_core_build(staged, core_revision)
            verify_standalone_version_dll_exports(staged)
        return dll_out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=PROJECT_DIR / "dist", help="Dossier de sortie pour version.dll.")
    parser.add_argument("--work", type=Path, default=PROJECT_DIR / "obj", help="Dossier temporaire MSVC.")
    parser.add_argument("--migrator", type=Path, default=None, help="Chemin vers shared-engine-migrator.exe à embarquer dans version.dll.")
    args = parser.parse_args(argv)

    dll = build_universal_dll(args.out, args.work, migrator_exe=args.migrator)
    sha = hashlib.sha256(dll.read_bytes()).hexdigest()
    print(f"version.dll universel compilé : {dll} (sha256={sha})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
