"""Builds and loads compact, binary-free `reference-recipe.json.gz` for runtime migration.

Extracts ONLY the minimal structural class closure (~600 classes out of ~42,000) and
minimal method code slices (~250 functions) needed by `symbol_migrator` + `profile_migrator`,
producing a ~150 KB portable recipe with zero Ankama binaries or full `dump.cs`.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import json
from pathlib import Path
import sys

import capstone

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from dump_parser import ClassDef, DumpIndex, FieldDef, MethodDef, parse_dump_cs
from il2cpp_reader import read_il2cpp_dump_index
from pe_utils import PeImage
from profile_migrator import _collect_profile_classes
from symbol_migrator import (
    _PRIV_IMPL_PREFIX,
    _discover_ref_ownership,
    _extract_referenced_obf_bases,
    _lookup_kind_map,
    is_obfuscated_class,
    split_nested,
    strip_generic_args,
)


class RecipePeImage:
    """Lightweight PeImage-compatible reader backed by pre-extracted function code slices."""

    def __init__(self, funcs: dict[int, bytes]) -> None:
        self._funcs = funcs  # start_rva -> raw bytes
        self._cs = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
        self._cs.detail = True

    def function_bounds(self, start_rva: int, fallback_max: int = 0x4000) -> tuple[int, int]:
        code = self._funcs.get(start_rva)
        if code is not None:
            return (start_rva, start_rva + len(code))
        return (start_rva, start_rva)

    def read_rva(self, rva: int, size: int) -> bytes:
        code = self._funcs.get(rva)
        if code is not None:
            return code[:size]
        for start, buf in self._funcs.items():
            if start <= rva < start + len(buf):
                off = rva - start
                return buf[off:off + size]
        return b""

    def disasm_range(self, start_rva: int, size: int) -> list[capstone.CsInsn]:
        code = self.read_rva(start_rva, size)
        if not code:
            return []
        return list(self._cs.disasm(code, start_rva))

    def disasm_function(self, start_rva: int, max_bytes: int = 0x40000) -> list[capstone.CsInsn]:
        code = self._funcs.get(start_rva)
        if not code:
            return []
        return list(self._cs.disasm(code[:max_bytes], start_rva))


def _serialize_class(cls: ClassDef) -> dict:
    return {
        "ns": cls.namespace,
        "n": cls.name,
        "k": cls.kind,
        "p": list(cls.parents),
        "t": cls.typedef_index,
        "f": [
            [f.name, f.type_name, f.offset, f.is_static, f.is_readonly, f.is_const, list(f.attrs), f.const_value]
            for f in cls.fields
        ],
        "m": [
            [m.name, m.ret_type, list(m.param_types), m.is_static, m.rva, m.slot,
             [[g[0], g[1]] for g in m.generic_insts]]
            for m in cls.methods
        ],
    }


def _deserialize_class(d: dict) -> ClassDef:
    key = (d["ns"], d["n"])
    fields = [
        FieldDef(
            name=f[0], type_name=f[1], offset=f[2],
            is_static=f[3], is_readonly=f[4], is_const=f[5],
            attrs=tuple(f[6]), index=i, const_value=f[7],
        )
        for i, f in enumerate(d["f"])
    ]
    methods = [
        MethodDef(
            name=m[0], ret_type=m[1], param_types=tuple(m[2]),
            is_static=m[3], rva=m[4], slot=m[5],
            attrs=(), generic_insts=tuple((g[0], g[1]) for g in m[6]),
            index=i, class_key=key,
        )
        for i, m in enumerate(d["m"])
    ]
    return ClassDef(
        namespace=d["ns"], name=d["n"], kind=d["k"],
        parents=tuple(d["p"]), typedef_index=d["t"],
        fields=fields, methods=methods,
    )


def build_reference_recipe(
    ref_profile: dict,
    ref_symbols: dict,
    ref_dump: DumpIndex,
    ref_pe: PeImage,
) -> dict:
    """Build a compact portable recipe dictionary from a verified reference build."""
    class_entries, field_entries, method_entries, array_entries = _discover_ref_ownership(ref_symbols, ref_dump)
    ref_kinds = _lookup_kind_map(ref_dump)
    ref_by_base: dict[str, ClassDef] = {}
    for cls in ref_dump.classes:
        if cls.namespace == "":
            ref_by_base.setdefault(strip_generic_args(cls.name), cls)

    # 1. Seed class keys from symbols + profile.
    seed_keys: set[tuple[str, str]] = set()
    for c in class_entries.values():
        seed_keys.add(c.key)
    for c, _ in field_entries.values():
        seed_keys.add(c.key)
    for c, _ in method_entries.values():
        seed_keys.add(c.key)
    for items in array_entries.values():
        for c, _ in items:
            seed_keys.add(c.key)
    for zr in ref_symbols["zoneRenderers"]:
        c = ref_dump.find_class("", zr["class"])
        if c:
            seed_keys.add(c.key)
    for si in ref_symbols["staticIsolation"]:
        c = ref_dump.find_class(si["namespace"], si["name"])
        if c:
            seed_keys.add(c.key)
    seed_keys.update(_collect_profile_classes(ref_profile, ref_dump))

    # 2. Expand 1-hop obfuscated neighbors + nested children + implementing classes for interface methods.
    keep_keys: set[tuple[str, str]] = set(seed_keys)
    obf_bases_kept: set[str] = set()
    for k in list(seed_keys):
        cls = ref_dump.find_class(*k)
        if cls is None:
            continue
        if is_obfuscated_class(cls):
            obf_bases_kept.add(strip_generic_args(cls.name))
            outer, _ = split_nested(cls.name)
            if outer and outer in ref_by_base:
                keep_keys.add(ref_by_base[outer].key)
                obf_bases_kept.add(outer)
            for p in cls.parents:
                for b in _extract_referenced_obf_bases(p, ref_kinds):
                    if b in ref_by_base:
                        keep_keys.add(ref_by_base[b].key)
                        obf_bases_kept.add(b)
            for f in cls.fields:
                if not f.is_const:
                    for b in _extract_referenced_obf_bases(f.type_name, ref_kinds):
                        if b in ref_by_base:
                            keep_keys.add(ref_by_base[b].key)
                            obf_bases_kept.add(b)

    # Include nested children of kept obfuscated classes + concrete impls of kept interfaces + unobfuscated referrers.
    kept_iface_bases = {
        strip_generic_args(c.name)
        for k in keep_keys
        for c in (ref_dump.find_class(*k),)
        if c is not None and c.kind == "interface" and c.namespace == ""
    }
    for cls in ref_dump.classes:
        if cls.namespace.startswith(_PRIV_IMPL_PREFIX):
            continue
        if cls.key in keep_keys:
            continue
        if cls.namespace == "":
            outer, _ = split_nested(cls.name)
            if outer and outer in obf_bases_kept:
                keep_keys.add(cls.key)
                continue
        # Keep any unobfuscated class referencing our kept obfuscated types (for anchor seeding & incoming_refs).
        if not is_obfuscated_class(cls):
            refs: set[str] = set()
            for p in cls.parents:
                refs.update(_extract_referenced_obf_bases(p, ref_kinds))
            for f in cls.fields:
                if not f.is_const:
                    refs.update(_extract_referenced_obf_bases(f.type_name, ref_kinds))
            if refs & obf_bases_kept:
                keep_keys.add(cls.key)
                continue
        # Keep concrete implementors of kept interface methods (so _find_concrete_impl_rva works).
        if cls.kind == "class" and any(strip_generic_args(p) in kept_iface_bases for p in cls.parents):
            keep_keys.add(cls.key)

    # 3. Collect all function start RVAs that will be disassembled during migration.
    func_rvas: set[int] = set()
    # All methods in `method_entries` (plus their concrete impls if interface).
    for _, (rc, rm) in method_entries.items():
        if rm.rva > 0:
            func_rvas.add(rm.rva)
        else:
            ib = strip_generic_args(rc.name)
            for cls in ref_dump.classes:
                if cls.kind == "class" and any(strip_generic_args(p) == ib for p in cls.parents):
                    for m in cls.methods:
                        if m.name == rm.name and m.arity == rm.arity and m.rva > 0:
                            func_rvas.add(m.rva)
                            keep_keys.add(cls.key)
                            break

    # All profile site enclosing methods + callees.
    all_prof_rvas: list[int] = [int(ref_profile["update_rva"], 16)]
    for s in ref_profile["scoped"]:
        all_prof_rvas.append(int(s["site"], 16))
        all_prof_rvas.append(int(s["original"], 16))
    for o in ref_profile["options"]:
        all_prof_rvas.append(int(o["site"], 16))
    for e in ref_profile["interface"]:
        all_prof_rvas.append(int(e["site"], 16))

    for rva in all_prof_rvas:
        m = ref_dump.method_at_rva(rva)
        if m is not None:
            func_rvas.add(m[0])
            keep_keys.add(m[1].class_key)

    # Extract raw x64 bytes for each needed function AND keep classes of direct callees inside those functions
    # (so `_window_features` and `_code_fingerprint` resolve the exact same callee class names!).
    funcs_b64: dict[str, str] = {}
    for frva in sorted(func_rvas):
        begin, end = ref_pe.function_bounds(frva)
        size = min(end - begin, 0x20000)
        if size <= 0:
            continue
        code = ref_pe.read_rva(begin, size)
        funcs_b64[hex(begin)] = base64.b64encode(code).decode("ascii")
        for ins in ref_pe.disasm_range(begin, min(size, 0x8000)):
            if ins.mnemonic == "call" and ins.operands and ins.operands[0].type == 2:
                entries = ref_dump.methods_starting_at_rva(ins.operands[0].imm)
                if entries:
                    keep_keys.add(entries[0][1].class_key)

    # Also keep exact class kinds map for all obfuscated types mentioned anywhere in kept classes.
    kept_classes: list[ClassDef] = []
    mentioned_obf: set[str] = set(obf_bases_kept)
    for k in sorted(keep_keys):
        c = ref_dump.find_class(*k)
        if c is not None:
            kept_classes.append(c)
            for p in c.parents:
                mentioned_obf.update(_extract_referenced_obf_bases(p, ref_kinds))
            for f in c.fields:
                mentioned_obf.update(_extract_referenced_obf_bases(f.type_name, ref_kinds))
            for m in c.methods:
                mentioned_obf.update(_extract_referenced_obf_bases(m.ret_type, ref_kinds))
                for pt in m.param_types:
                    mentioned_obf.update(_extract_referenced_obf_bases(pt, ref_kinds))

    # Minimal stub classes for mentioned-but-not-kept obfuscated bases (only need their `kind` for canonicalize_type!).
    kept_bases = {strip_generic_args(c.name) for c in kept_classes if c.namespace == ""}
    kind_stubs = {b: ref_kinds[b] for b in sorted(mentioned_obf) if b in ref_kinds and b not in kept_bases}

    max_tdi = max((c.typedef_index for c in ref_dump.classes), default=1)
    return {
        "schema": 1,
        "ref_version": ref_profile["version"],
        "max_typedef_index": max_tdi,
        "ref_symbols": ref_symbols,
        "ref_profile": ref_profile,
        "classes": [_serialize_class(c) for c in kept_classes],
        "kind_stubs": kind_stubs,
        "functions_b64": funcs_b64,
    }


def save_reference_recipe(recipe: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(recipe, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    with gzip.open(path, "wb", compresslevel=9) as f:
        f.write(raw)


def load_reference_recipe(path: Path) -> tuple[dict, dict, DumpIndex, RecipePeImage]:
    """Load `reference-recipe.json.gz` into `(ref_profile, ref_symbols, ref_dump, ref_pe)`."""
    with gzip.open(path, "rb") as f:
        recipe = json.loads(f.read().decode("utf-8"))

    classes = [_deserialize_class(d) for d in recipe["classes"]]
    # Add stub entries for kind-only obfuscated bases so `_lookup_kind_map(ref_dump)` matches full dump!
    for base, kind in recipe.get("kind_stubs", {}).items():
        classes.append(ClassDef(namespace="", name=base, kind=kind, parents=(), typedef_index=-1))
    # Preserve original `max_typedef_index` via a sentinel dummy class if needed.
    max_tdi = recipe.get("max_typedef_index", 1)
    if max((c.typedef_index for c in classes), default=0) < max_tdi:
        classes.append(ClassDef(namespace="__recipe_sentinel__", name="__max_tdi__", kind="class", parents=(), typedef_index=max_tdi))

    ref_dump = DumpIndex(classes)
    funcs = {int(k, 16): base64.b64decode(v) for k, v in recipe["functions_b64"].items()}
    ref_pe = RecipePeImage(funcs)
    return (recipe["ref_profile"], recipe["ref_symbols"], ref_dump, ref_pe)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build compact reference-recipe.json.gz from a verified build")
    parser.add_argument("--ref-profile", required=True, type=Path)
    parser.add_argument("--ref-symbols", required=True, type=Path)
    parser.add_argument("--ref-assembly", required=True, type=Path)
    parser.add_argument("--ref-metadata", type=Path, default=None)
    parser.add_argument("--ref-dump", type=Path, default=None)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)

    ref_profile = json.loads(args.ref_profile.read_text(encoding="utf-8"))
    # Exclude FileCheck interception site (operation 210) so GameAssembly FileCheck is never hooked.
    ref_profile["scoped"] = [
        s for s in ref_profile.get("scoped", [])
        if s.get("operation") != 210 and s.get("name") != "file_check_version_dll"
    ]
    ref_symbols = json.loads(args.ref_symbols.read_text(encoding="utf-8"))
    ref_pe = PeImage(args.ref_assembly)
    if args.ref_metadata is not None:
        ref_dump = read_il2cpp_dump_index(args.ref_assembly, args.ref_metadata, pe=ref_pe)
    elif args.ref_dump is not None:
        ref_dump = parse_dump_cs(args.ref_dump)
    else:
        raise SystemExit("Specify --ref-metadata or --ref-dump")

    recipe = build_reference_recipe(ref_profile, ref_symbols, ref_dump, ref_pe)
    save_reference_recipe(recipe, args.out)
    sz = args.out.stat().st_size
    print(
        f"Saved {args.out} ({sz / 1024:.1f} KiB): "
        f"classes={len(recipe['classes'])}, kind_stubs={len(recipe['kind_stubs'])}, "
        f"functions={len(recipe['functions_b64'])}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
