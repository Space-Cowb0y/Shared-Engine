#!/usr/bin/env python3
"""Autonomous update & build pipeline for Shared-Engine on any Dofus 3 version.

Detects the installed Dofus 3 version, preserves verified reference snapshots outside the
game folder (immune to Ankama Launcher updates), automatically dumps new IL2CPP metadata
with Il2CppDumper-v39 when a new version is detected, migrates `symbols-<ver>.json` and
`profile-<ver>.json`, validates all 395 binary sites byte-for-byte, and compiles a
verified standalone `version.dll` outside the Dofus installation directory.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

PROJECT_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
for _p in (str(PROJECT_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from dump_parser import parse_dump_cs
from pe_utils import PeImage
from profile_migrator import migrate_profile, verify_profile_with_assembler
from symbol_migrator import sha256_file

DEFAULT_REFS_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "a1pa/data/files/shared-engine-refs"
DEFAULT_OUT_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "a1pa/data/files/shared-engine-dist"
DEFAULT_WORK_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "a1pa/data/files/shared-engine-obj"
DEFAULT_DUMPER = PROJECT_DIR.parent / "Il2CppDumper-v39/publish/Il2CppDumper.exe"
DEFAULT_EXISTING_DUMPS_ROOT = PROJECT_DIR.parent


def resolve_vcvars64() -> Path:
    """Locate Visual Studio x64 `vcvars64.bat`, supporting both vswhere and BuildTools installs."""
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
                    str(vswhere),
                    "-latest",
                    "-products", "*",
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
            for edition in ("BuildTools", "Community", "Professional", "Enterprise"):
                cand = root / f"Microsoft Visual Studio/{year}/{edition}/VC/Auxiliary/Build/vcvars64.bat"
                if cand.is_file():
                    return cand
    raise RuntimeError("vcvars64.bat introuvable (installer Visual Studio / Build Tools C++ x64).")


def detect_dofus_dir_and_version(explicit_dir: Path | None, explicit_version: str | None) -> tuple[Path, str]:
    """Resolve the Dofus 3 installation directory and normalized version string (e.g. `3.8.4.9`)."""
    release_loc: Path | None = None
    release_ver: str | None = None

    appdata = os.environ.get("APPDATA")
    if appdata:
        release_path = Path(appdata) / "zaap/repositories/production/dofus/dofus3/release.json"
        if release_path.is_file():
            try:
                data = json.loads(release_path.read_text(encoding="utf-8"))
                loc = data.get("location")
                if isinstance(loc, str) and loc:
                    release_loc = Path(loc)
                raw_ver = data.get("version") or data.get("repositoryVersion")
                if isinstance(raw_ver, str):
                    # Ankama formats versions like `6.0_3.8.4.9`; extract the dotted game version.
                    tail = raw_ver.split("_")[-1]
                    m = re.search(r"\d+(?:\.\d+){1,4}", tail)
                    if m:
                        release_ver = m.group(0)
            except (OSError, ValueError):
                pass

    dofus_dir = (explicit_dir or release_loc or (Path(os.environ.get("LOCALAPPDATA", "")) / "Ankama/Dofus-dofus3")).resolve()
    if not (dofus_dir / "GameAssembly.dll").is_file():
        raise FileNotFoundError(f"GameAssembly.dll introuvable dans {dofus_dir}")

    version = explicit_version or release_ver
    if not version:
        # Fallback: compute a deterministic synthetic numeric version from global-metadata hash.
        meta = locate_metadata(dofus_dir)
        short = int(sha256_file(meta)[:8], 16)
        version = f"3.0.{short >> 16}.{short & 0xFFFF}"
    if not re.fullmatch(r"\d+(?:\.\d+){1,4}", version):
        raise ValueError(f"Format de version invalide : {version!r} (attendu ex: 3.8.4.9)")
    return (dofus_dir, version)


def locate_metadata(dofus_dir: Path) -> Path:
    for rel in ("Dofus_Data/il2cpp_data/Metadata/global-metadata.dat", "global-metadata.dat"):
        p = dofus_dir / rel
        if p.is_file():
            return p
    raise FileNotFoundError(f"global-metadata.dat introuvable dans {dofus_dir}")


def run_il2cpp_dumper(
    dumper_exe: Path,
    assembly: Path,
    metadata: Path,
    out_dir: Path,
) -> Path:
    """Run Il2CppDumper-v39 headlessly (with RequireAnyKey=false) and return `dump.cs` path."""
    if not dumper_exe.is_file():
        raise FileNotFoundError(f"Il2CppDumper.exe introuvable : {dumper_exe}")
    out_dir.mkdir(parents=True, exist_ok=True)
    dump_cs = out_dir / "dump.cs"

    # Run from a temp working copy of config.json with RequireAnyKey=false so it never blocks.
    with tempfile.TemporaryDirectory(prefix="il2cppdumper-") as tmp:
        tmp_dir = Path(tmp)
        for item in dumper_exe.parent.iterdir():
            if item.name.lower() == "config.json":
                cfg = json.loads(item.read_text(encoding="utf-8"))
                cfg["RequireAnyKey"] = False
                cfg["GenerateDummyDll"] = False
                cfg["GenerateStruct"] = False
                (tmp_dir / "config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")
            else:
                dst = tmp_dir / item.name
                try:
                    os.symlink(item, dst)
                except OSError:
                    if item.is_file():
                        shutil.copy2(item, dst)
                    elif item.is_dir():
                        shutil.copytree(item, dst)

        exe = tmp_dir / dumper_exe.name
        proc = subprocess.run(
            [str(exe), str(assembly), str(metadata), str(out_dir)],
            cwd=tmp_dir,
            capture_output=True,
            text=True,
            timeout=300,
        )
        if not dump_cs.is_file() or dump_cs.stat().st_size < 1_000_000:
            raise RuntimeError(
                f"Il2CppDumper n'a pas produit dump.cs (code={proc.returncode}):\n"
                f"{proc.stdout[-800:]}\n{proc.stderr[-800:]}"
            )
    return dump_cs


def save_reference_snapshot(
    refs_dir: Path,
    version: str,
    assembly: Path,
    dump_cs: Path,
    profile_json: Path,
    symbols_json: Path,
) -> Path:
    """Persist a verified reference snapshot outside `D:\\Dofus-dofus3` for future migrations."""
    snap = refs_dir / version
    snap.mkdir(parents=True, exist_ok=True)
    for src, dst_name in (
        (assembly, "GameAssembly.dll"),
        (dump_cs, "dump.cs"),
        (profile_json, f"profile-{version}.json"),
        (symbols_json, f"symbols-{version}.json"),
    ):
        dst = snap / dst_name
        if not dst.is_file() or dst.stat().st_size != src.stat().st_size:
            shutil.copy2(src, dst)
    return snap


def _version_tuple(ver: str) -> tuple[int, ...]:
    return tuple(int(p) for p in ver.split("."))


def find_best_reference_snapshot(refs_dir: Path, explicit_ref_version: str | None = None) -> tuple[str, Path, Path, Path, Path]:
    """Locate the newest complete reference snapshot `(version, assembly, dump_cs, profile_json, symbols_json)`."""
    if not refs_dir.is_dir():
        raise FileNotFoundError(f"Aucun snapshot de référence trouvé dans {refs_dir}")

    candidates: list[tuple[tuple[int, ...], str, Path, Path, Path, Path]] = []
    for entry in refs_dir.iterdir():
        if not entry.is_dir():
            continue
        ver = entry.name
        if explicit_ref_version and ver != explicit_ref_version:
            continue
        if not re.fullmatch(r"\d+(?:\.\d+){1,4}", ver):
            continue
        asm = entry / "GameAssembly.dll"
        dmp = entry / "dump.cs"
        prof = entry / f"profile-{ver}.json"
        sym = entry / f"symbols-{ver}.json"
        if asm.is_file() and dmp.is_file() and prof.is_file() and sym.is_file():
            candidates.append((_version_tuple(ver), ver, asm, dmp, prof, sym))

    if not candidates:
        raise FileNotFoundError(f"Aucun snapshot complet dans {refs_dir} (ref={explicit_ref_version})")
    candidates.sort(key=lambda t: t[0], reverse=True)
    _, ver, asm, dmp, prof, sym = candidates[0]
    return (ver, asm, dmp, prof, sym)


def _find_cached_dump(version: str, assembly_sha: str, refs_dir: Path, work_dir: Path) -> Path | None:
    """Reuse an existing `dump.cs` for `version` if already dumped (saves ~20s)."""
    for cand in (
        refs_dir / version / "dump.cs",
        work_dir / f"dumps/{version}-{assembly_sha[:12]}/dump.cs",
        DEFAULT_EXISTING_DUMPS_ROOT / f"dump-{version}-v39/dump.cs",
    ):
        if cand.is_file() and cand.stat().st_size > 1_000_000:
            return cand
    return None


def compile_standalone_dll(
    assembly: Path,
    out_dir: Path,
    work_dir: Path,
    vcvars: Path,
) -> tuple[Path, dict]:
    """Compile verified `version.dll` using Shared-Engine's own `build_standalone` module."""
    from scripts import build_standalone, patch_profiles, profile_catalog

    # Reload profiles so freshly written JSONs are registered immediately.
    profile_catalog.PROFILES.clear()
    profile_catalog.register_file_profiles()

    out_dir = out_dir.resolve()
    if out_dir.is_relative_to(assembly.resolve().parent):
        raise ValueError(f"Le dossier de sortie {out_dir} doit être en dehors de l'installation Dofus.")

    source = assembly.read_bytes()
    profile, metadata = profile_catalog.checked_profile(assembly, source)
    version = profile["version"]
    unity_player = assembly.with_name("UnityPlayer.dll")
    if sha256_file(unity_player) != profile["unity_player_sha256"]:
        raise RuntimeError("UnityPlayer.dll ne correspond pas au profil vérifié.")

    scoped_table, options_table, iface_table, deroul_table = patch_profiles.patch_tables(profile)
    descriptor = patch_profiles.assemble_standalone_patch(
        source,
        profile["update_rva"],
        patch_profiles.UPDATE_PROLOGUE,
        scoped_table,
        options_table,
        iface_table,
        cycle_visuel=True,
        deroulement_prologues=deroul_table,
    )
    inputs_sha256 = (
        hashlib.sha256(source).digest(),
        bytes.fromhex(profile["metadata_sha256"]),
        bytes.fromhex(profile["unity_player_sha256"]),
    )

    # Supply our resolved vcvars64.bat (handles BuildTools installs where vswhere returns empty).
    orig_vcvars = build_standalone.vcvars64_path
    build_standalone.vcvars64_path = lambda: vcvars
    try:
        dll_path = build_standalone.build_standalone_dll(
            out_dir,
            work_dir,
            version,
            patch_descriptor=descriptor,
            inputs_sha256=inputs_sha256,
        )
    finally:
        build_standalone.vcvars64_path = orig_vcvars
    return (dll_path, descriptor)


def run_auto_update(
    *,
    dofus_dir: Path | None = None,
    version_override: str | None = None,
    refs_dir: Path = DEFAULT_REFS_DIR,
    out_dir: Path = DEFAULT_OUT_DIR,
    work_dir: Path = DEFAULT_WORK_DIR,
    dumper_exe: Path = DEFAULT_DUMPER,
    ref_version: str | None = None,
    force_migrate: bool = False,
    migrate_only: bool = False,
    snapshot_only: bool = False,
    verbose: bool = False,
) -> dict:
    """Execute the full autonomous detect -> snapshot -> migrate -> verify -> build pipeline."""
    t_start = time.perf_counter()
    game_dir, version = detect_dofus_dir_and_version(dofus_dir, version_override)
    assembly = (game_dir / "GameAssembly.dll").resolve()
    unity_player = (game_dir / "UnityPlayer.dll").resolve()
    metadata = locate_metadata(game_dir).resolve()

    asm_sha = sha256_file(assembly)
    meta_sha = sha256_file(metadata)
    up_sha = sha256_file(unity_player)
    print(f"[auto_update] Dofus {version} @ {game_dir}")
    print(f"  GameAssembly.dll SHA-256 : {asm_sha}")
    print(f"  global-metadata  SHA-256 : {meta_sha}")
    print(f"  UnityPlayer.dll  SHA-256 : {up_sha}")

    profiles_dir = PROJECT_DIR / "core/profiles"
    existing_profile_path = profiles_dir / f"profile-{version}.json"
    existing_symbols_path = profiles_dir / f"symbols-{version}.json"

    already_matches = False
    if existing_profile_path.is_file() and existing_symbols_path.is_file():
        ep = json.loads(existing_profile_path.read_text(encoding="utf-8"))
        if (ep.get("assembly_sha256") == asm_sha
                and ep.get("metadata_sha256") == meta_sha
                and ep.get("unity_player_sha256") == up_sha):
            already_matches = True

    # Always snapshot an already-verified live build so future updates never overwrite our baseline!
    if already_matches:
        snap_dir = refs_dir / version
        if not (snap_dir / "GameAssembly.dll").is_file() or not (snap_dir / "dump.cs").is_file():
            cached_dump = _find_cached_dump(version, asm_sha, refs_dir, work_dir)
            if cached_dump is None:
                print(f"[auto_update] Dumping {version} with Il2CppDumper-v39 for baseline snapshot...")
                dump_out = work_dir / f"dumps/{version}-{asm_sha[:12]}"
                cached_dump = run_il2cpp_dumper(dumper_exe, assembly, metadata, dump_out)
            save_reference_snapshot(refs_dir, version, assembly, cached_dump, existing_profile_path, existing_symbols_path)
            print(f"[auto_update] Saved baseline reference snapshot to {snap_dir}")
        if snapshot_only:
            return {"version": version, "action": "snapshot_only", "snapshot_dir": str(snap_dir)}

    migrated_now = False
    if not already_matches or force_migrate:
        r_ver, r_asm, r_dump_path, r_prof_path, r_sym_path = find_best_reference_snapshot(refs_dir, ref_version)
        print(f"[auto_update] Migrating from reference {r_ver} -> target {version}...")

        tgt_dump_path = _find_cached_dump(version, asm_sha, refs_dir, work_dir)
        if tgt_dump_path is None:
            print(f"[auto_update] Running Il2CppDumper-v39 on target {version}...")
            dump_out = work_dir / f"dumps/{version}-{asm_sha[:12]}"
            tgt_dump_path = run_il2cpp_dumper(dumper_exe, assembly, metadata, dump_out)

        ref_profile = json.loads(r_prof_path.read_text(encoding="utf-8"))
        ref_symbols = json.loads(r_sym_path.read_text(encoding="utf-8"))
        ref_dump = parse_dump_cs(r_dump_path)
        tgt_dump = ref_dump if tgt_dump_path.resolve() == r_dump_path.resolve() else parse_dump_cs(tgt_dump_path)
        ref_pe = PeImage(r_asm)
        tgt_pe = ref_pe if assembly == r_asm.resolve() else PeImage(assembly)

        tgt_symbols, tgt_profile, report = migrate_profile(
            ref_profile,
            ref_symbols,
            ref_dump,
            ref_pe,
            tgt_dump,
            tgt_pe,
            target_version=version,
            target_assembly_sha256=asm_sha,
            target_metadata_sha256=meta_sha,
            target_unity_player_sha256=up_sha,
            verbose=verbose,
        )

        inv_errors = report["symbols_report"]["invariant_errors"]
        if inv_errors:
            raise RuntimeError("Symbol migration invariant check failed:\n" + "\n".join(inv_errors))

        # Byte-for-byte assembler verification gate BEFORE touching `core/profiles/`.
        assembled = verify_profile_with_assembler(tgt_profile, assembly)
        print(
            f"[auto_update] Assembler gate PASSED: sites={len(assembled['sites'])}, "
            f"fixups={len(assembled['fixups'])}, unwind={len(assembled['unwinds'])}"
        )

        # Atomic write to core/profiles/.
        profiles_dir.mkdir(parents=True, exist_ok=True)
        for path, payload in (
            (existing_symbols_path, tgt_symbols),
            (existing_profile_path, tgt_profile),
        ):
            tmp_path = path.with_suffix(".json.tmp")
            tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(tmp_path, path)
        print(f"[auto_update] Wrote {existing_symbols_path.name} and {existing_profile_path.name}")

        # Snapshot this newly verified version for future updates!
        save_reference_snapshot(refs_dir, version, assembly, tgt_dump_path, existing_profile_path, existing_symbols_path)
        migrated_now = True
    else:
        print(f"[auto_update] Profile {version} already verified and up to date.")

    result: dict = {
        "version": version,
        "migrated": migrated_now,
        "profile": str(existing_profile_path),
        "symbols": str(existing_symbols_path),
    }

    if not migrate_only:
        vcvars = resolve_vcvars64()
        print(f"[auto_update] Building standalone version.dll via {vcvars}...")
        dll_path, desc = compile_standalone_dll(assembly, out_dir, work_dir, vcvars)
        dll_sha = sha256_file(dll_path)
        elapsed = time.perf_counter() - t_start
        print(
            f"[auto_update] READY in {elapsed:.1f}s -> {dll_path}\n"
            f"  version.dll SHA-256 : {dll_sha}\n"
            f"  sites={len(desc['sites'])}, fixups={len(desc['fixups'])}, unwind={len(desc['unwinds'])}"
        )
        result["dll"] = str(dll_path)
        result["dll_sha256"] = dll_sha
        result["sites"] = len(desc["sites"])

    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dofus-dir", type=Path, default=None, help="Dossier d'installation Dofus 3.")
    parser.add_argument("--version", default=None, help="Version cible explicite (ex: 3.8.5.0).")
    parser.add_argument("--refs-dir", type=Path, default=DEFAULT_REFS_DIR, help="Dossier des snapshots de référence.")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_DIR, help="Dossier de sortie pour version.dll.")
    parser.add_argument("--work", type=Path, default=DEFAULT_WORK_DIR, help="Dossier temporaire de travail/build.")
    parser.add_argument("--dumper", type=Path, default=DEFAULT_DUMPER, help="Chemin vers Il2CppDumper.exe (v39).")
    parser.add_argument("--ref-version", default=None, help="Version de référence explicite à utiliser.")
    parser.add_argument("--force-migrate", action="store_true", help="Forcer la re-migration même si le profil existe.")
    parser.add_argument("--migrate-only", action="store_true", help="Migrer et vérifier les profils sans compiler.")
    parser.add_argument("--snapshot-only", action="store_true", help="Sauvegarder uniquement le snapshot de référence.")
    parser.add_argument("--verbose", action="store_true", help="Afficher les détails de convergence.")
    args = parser.parse_args(argv)

    run_auto_update(
        dofus_dir=args.dofus_dir,
        version_override=args.version,
        refs_dir=args.refs_dir,
        out_dir=args.out,
        work_dir=args.work,
        dumper_exe=args.dumper,
        ref_version=args.ref_version,
        force_migrate=args.force_migrate,
        migrate_only=args.migrate_only,
        snapshot_only=args.snapshot_only,
        verbose=args.verbose,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
