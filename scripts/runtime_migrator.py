#!/usr/bin/env python3
"""Self-contained on-the-fly profile & symbols generator (`shared-engine-migrator.exe`).

Invoked automatically by `version.dll` whenever Dofus 3 updates to a new version (cache miss).
Needs ZERO Il2CppDumper.exe, ZERO .NET runtime, ZERO Visual Studio, and ZERO Ankama reference
binaries: it reads only the embedded `reference-recipe.json.gz` (~150-350 KiB) plus the
installed Dofus 3 `GameAssembly.dll`, `UnityPlayer.dll`, and `global-metadata.dat`, then
generates and byte-verifies `symbols.json` and `profile.json` in `--out-dir`.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import struct
import sys
import time
import traceback

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from il2cpp_reader import read_il2cpp_dump_index
from pe_utils import PeImage
from profile_migrator import migrate_profile
from recipe_builder import load_reference_recipe
from symbol_migrator import sha256_file


def default_recipe_path() -> Path:
    """Locate `reference-recipe.json.gz` next to the PyInstaller bundle or in `core/recipes/`."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        cand = Path(meipass) / "reference-recipe.json.gz"
        if cand.is_file():
            return cand
    exe_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else SCRIPTS_DIR.parent
    for cand in (
        exe_dir / "reference-recipe.json.gz",
        exe_dir / "core/recipes/reference-recipe.json.gz",
        SCRIPTS_DIR.parent / "core/recipes/reference-recipe.json.gz",
    ):
        if cand.is_file():
            return cand
    raise FileNotFoundError("reference-recipe.json.gz introuvable.")


def locate_metadata(dofus_dir: Path) -> Path:
    for rel in ("Dofus_Data/il2cpp_data/Metadata/global-metadata.dat", "global-metadata.dat"):
        p = dofus_dir / rel
        if p.is_file():
            return p
    raise FileNotFoundError(f"global-metadata.dat introuvable dans {dofus_dir}")


def detect_version(dofus_dir: Path, explicit: str | None) -> str:
    if explicit:
        return explicit
    appdata = os.environ.get("APPDATA")
    if appdata:
        rel = Path(appdata) / "zaap/repositories/production/dofus/dofus3/release.json"
        if rel.is_file():
            try:
                data = json.loads(rel.read_text(encoding="utf-8"))
                raw_ver = data.get("version") or data.get("repositoryVersion")
                if isinstance(raw_ver, str):
                    m = re.search(r"\d+(?:\.\d+){1,4}", raw_ver.split("_")[-1])
                    if m:
                        return m.group(0)
            except (OSError, ValueError):
                pass
    meta = locate_metadata(dofus_dir)
    short = int(sha256_file(meta)[:8], 16)
    return f"3.0.{short >> 16}.{short & 0xFFFF}"


def _log_file_path() -> Path:
    local_app = os.environ.get("LOCALAPPDATA")
    base = Path(local_app) / "DofusSharedEngine" if local_app else Path.home() / ".dofus-shared-engine"
    return base / "migrator.log"


def _log(msg: str, *, also_stdout: bool = False) -> None:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    line = f"[{ts}] {msg}"
    try:
        lp = _log_file_path()
        lp.parent.mkdir(parents=True, exist_ok=True)
        if lp.is_file() and lp.stat().st_size > 1_000_000:
            lp.write_text("", encoding="utf-8")
        with lp.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
    if also_stdout and sys.stdout is not None:
        try:
            print(msg, flush=True)
        except OSError:
            pass


def verify_profile_bytes_against_pe(profile_data: dict, pe: PeImage) -> None:
    """Self-contained byte-for-byte site integrity check (mirrors patch_profiles.assemble_standalone_patch)."""
    update_rva = int(profile_data["update_rva"], 16)
    expected_update = bytes.fromhex(profile_data.get("update_prologue_hex", "40574883ec20"))
    if pe.read_rva(update_rva, len(expected_update)) != expected_update:
        raise RuntimeError(f"Compositor.Update prologue mismatch at 0x{update_rva:x}")

    seen: set[int] = set()
    for call in profile_data["scoped"]:
        site = int(call["site"], 16)
        orig = int(call["original"], 16)
        expected = b"\xe8" + struct.pack("<i", orig - site - 5)
        if site in seen or pe.read_rva(site, 5) != expected:
            raise RuntimeError(f"Scoped site mismatch: {call['name']} @ 0x{site:x}")
        seen.add(site)

    for opt in profile_data["options"]:
        site = int(opt["site"], 16)
        dst = opt["destination_register"]
        expected = bytes((0x48, 0x8B, 0x80 | (dst << 3), 0xB8, 0, 0, 0))
        if site in seen or pe.read_rva(site, len(expected)) != expected:
            raise RuntimeError(f"Option site mismatch: {opt['name']} @ 0x{site:x}")
        seen.add(site)

    for iface in profile_data["interface"]:
        site = int(iface["site"], 16)
        expected = bytes.fromhex(iface["original_hex"])
        if site in seen or pe.read_rva(site, len(expected)) != expected:
            raise RuntimeError(f"Interface site mismatch: {iface['name']} @ 0x{site:x}")
        seen.add(site)


def generate_runtime_bundle(
    dofus_dir: Path,
    out_dir: Path,
    *,
    recipe_path: Path | None = None,
    version_override: str | None = None,
    verbose: bool = False,
) -> tuple[Path, Path]:
    """Generate and verify `symbols.json` and `profile.json` in `out_dir` for `dofus_dir`."""
    t0 = time.perf_counter()
    dofus_dir = dofus_dir.resolve()
    assembly = dofus_dir / "GameAssembly.dll"
    unity_player = dofus_dir / "UnityPlayer.dll"
    metadata = locate_metadata(dofus_dir)
    version = detect_version(dofus_dir, version_override)

    asm_sha = sha256_file(assembly)
    meta_sha = sha256_file(metadata)
    up_sha = sha256_file(unity_player)

    r_path = recipe_path or default_recipe_path()
    ref_profile, ref_symbols, ref_dump, ref_pe = load_reference_recipe(r_path)

    # Fast path: if the installed Dofus matches the recipe version byte-for-byte, emit directly after PE verification!
    if (ref_profile.get("assembly_sha256") == asm_sha
            and ref_profile.get("metadata_sha256") == meta_sha
            and ref_profile.get("unity_player_sha256") == up_sha):
        tgt_pe = PeImage(assembly)
        verify_profile_bytes_against_pe(ref_profile, tgt_pe)
        tgt_symbols, tgt_profile = ref_symbols, ref_profile
        mode = "exact_recipe"
    else:
        tgt_pe = PeImage(assembly)
        tgt_dump = read_il2cpp_dump_index(assembly, metadata, pe=tgt_pe)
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
            raise RuntimeError("Symbol migration invariants failed:\n" + "\n".join(inv_errors))
        verify_profile_bytes_against_pe(tgt_profile, tgt_pe)
        mode = "migrated"

    out_dir.mkdir(parents=True, exist_ok=True)
    sym_out = out_dir / "symbols.json"
    prof_out = out_dir / "profile.json"
    for dst, payload in ((sym_out, tgt_symbols), (prof_out, tgt_profile)):
        tmp = dst.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, dst)

    summary = (
        f"[runtime_migrator] {mode} version={version} in {time.perf_counter()-t0:.2f}s -> {out_dir} "
        f"(scoped={len(tgt_profile['scoped'])}, options={len(tgt_profile['options'])}, "
        f"interface={len(tgt_profile['interface'])}, unwind={len(tgt_profile['unwind_prologues'])})"
    )
    _log(summary, also_stdout=verbose)
    return (sym_out, prof_out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dofus-dir", required=True, type=Path, help="Dossier d'installation Dofus 3.")
    parser.add_argument("--out-dir", required=True, type=Path, help="Dossier de sortie pour symbols.json et profile.json.")
    parser.add_argument("--recipe", type=Path, default=None, help="Chemin explicite vers reference-recipe.json.gz.")
    parser.add_argument("--version", default=None, help="Version cible explicite.")
    parser.add_argument("--force-full-migrate", action="store_true", help="Ignorer le fast-path SHA-256 pour tester la migration complète.")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    try:
        if args.force_full_migrate:
            t0 = time.perf_counter()
            dofus_dir = args.dofus_dir.resolve()
            assembly = dofus_dir / "GameAssembly.dll"
            unity_player = dofus_dir / "UnityPlayer.dll"
            metadata = locate_metadata(dofus_dir)
            version = detect_version(dofus_dir, args.version)
            r_path = args.recipe or default_recipe_path()
            ref_profile, ref_symbols, ref_dump, ref_pe = load_reference_recipe(r_path)
            tgt_pe = PeImage(assembly)
            tgt_dump = read_il2cpp_dump_index(assembly, metadata, pe=tgt_pe)
            tgt_symbols, tgt_profile, report = migrate_profile(
                ref_profile,
                ref_symbols,
                ref_dump,
                ref_pe,
                tgt_dump,
                tgt_pe,
                target_version=version,
                target_assembly_sha256=sha256_file(assembly),
                target_metadata_sha256=sha256_file(metadata),
                target_unity_player_sha256=sha256_file(unity_player),
                verbose=args.verbose and sys.stdout is not None,
            )
            inv_errors = report["symbols_report"]["invariant_errors"]
            if inv_errors:
                raise RuntimeError("Symbol migration invariants failed:\n" + "\n".join(inv_errors))
            verify_profile_bytes_against_pe(tgt_profile, tgt_pe)
            args.out_dir.mkdir(parents=True, exist_ok=True)
            for dst, payload in ((args.out_dir / "symbols.json", tgt_symbols), (args.out_dir / "profile.json", tgt_profile)):
                tmp = dst.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                os.replace(tmp, dst)
            _log(f"[runtime_migrator] force_full_migrate PASSED in {time.perf_counter()-t0:.2f}s -> {args.out_dir}", also_stdout=True)
            return 0

        generate_runtime_bundle(
            args.dofus_dir,
            args.out_dir,
            recipe_path=args.recipe,
            version_override=args.version,
            verbose=args.verbose,
        )
        return 0
    except Exception:
        tb = traceback.format_exc()
        _log(f"[runtime_migrator] FAILED:\n{tb}")
        if sys.stderr is not None:
            try:
                sys.stderr.write(tb)
            except OSError:
                pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
