"""Focused unit tests for dump_parser, symbol_migrator, profile_migrator, and auto_update."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

import capstone

PROJECT_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = PROJECT_DIR / "scripts"
for _p in (str(PROJECT_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from auto_update import _version_tuple, find_best_reference_snapshot
from dump_parser import is_obfuscated_ident, parse_dump_cs
from profile_migrator import (
    analyze_this_location,
    encode_mov_reg_mem,
    encode_mov_reg_reg,
    encode_xor_reg32_self,
)
from recipe_builder import load_reference_recipe
from symbol_migrator import ClassMatcher, match_field, match_method


_SYNTH_REF_DUMP = """\
// Namespace: Core.Engine.Compositor
public class GameCompositor // TypeDefIndex: 10
{
\t// Fields
\tprivate readonly fnb cimj; // 0x50
\t// Methods
\t// RVA: 0x1000 Offset: 0x400 VA: 0x180001000 Slot: 4
\tpublic virtual void Update() { }
}

// Namespace: Core.Services.UI.Common
public class Layer // TypeDefIndex: 11
{
\t// Fields
\tpublic int chii; // 0x10
\tpublic string chij; // 0x18
}

// Namespace:
public interface fnb // TypeDefIndex: 12
{
\t// Methods
\t// RVA: -1 Offset: -1 Slot: 0
\tpublic abstract void abcd();
}

// Namespace:
public class gms : fnb // TypeDefIndex: 13
{
\t// Fields
\tpublic static Layer chhu; // 0x0
\tpublic static List<Layer> chif; // 0x50
\t[DependsOnService]
\tprivate readonly fnb chhl; // 0x18
\tprivate const string ktag = "ActionBar1";
\t// Methods
\t// RVA: 0x2000 Offset: 0x1400 VA: 0x180002000
\tpublic void bgcm(Layer layer) { }
\t// RVA: 0x2100 Offset: 0x1500 VA: 0x180002100 Slot: 4
\tpublic virtual void abcd() { }
}

// Namespace:
public class gpd<a> // TypeDefIndex: 14
{
\t// Fields
\tprotected readonly fnb chrv; // 0x0
\tprivate const string c1 = "SpellBar";
\t// Methods
\t// RVA: -1 Offset: -1
\tpublic void bgor(a id) { }
\t/* GenericInstMethod :
\t|
\t|-RVA: 0x3000 Offset: 0x2400 VA: 0x180003000
\t|-gpd<__Il2CppFullySharedGenericType>.bgor
\t*/
}
"""

_SYNTH_TGT_DUMP = """\
// Namespace: Core.Engine.Compositor
public class GameCompositor // TypeDefIndex: 10
{
\t// Fields
\tprivate readonly xqz mnbv; // 0x50
\t// Methods
\t// RVA: 0x1050 Offset: 0x450 VA: 0x180001050 Slot: 4
\tpublic virtual void Update() { }
}

// Namespace: Core.Services.UI.Common
public class Layer // TypeDefIndex: 11
{
\t// Fields
\tpublic int zord; // 0x10
\tpublic string znam; // 0x18
}

// Namespace:
public interface xqz // TypeDefIndex: 12
{
\t// Methods
\t// RVA: -1 Offset: -1 Slot: 0
\tpublic abstract void pqrs();
}

// Namespace:
public class yyy : xqz // TypeDefIndex: 13
{
\t// Fields
\tpublic static Layer l000; // 0x0
\tpublic static List<Layer> lall; // 0x50
\t[DependsOnService]
\tprivate readonly xqz zbus; // 0x18
\tprivate const string qtag = "ActionBar1";
\t// Methods
\t// RVA: 0x2200 Offset: 0x1600 VA: 0x180002200
\tpublic void zadd(Layer layer) { }
\t// RVA: 0x2300 Offset: 0x1700 VA: 0x180002300 Slot: 4
\tpublic virtual void pqrs() { }
\t// RVA: 0x2400 Offset: 0x1800 VA: 0x180002400
\tpublic int extraMethod(int x) { }
}

// Namespace:
public class zzz<a> // TypeDefIndex: 14
{
\t// Fields
\tprotected readonly xqz hbus; // 0x0
\tprivate const string d1 = "SpellBar";
\t// Methods
\t// RVA: -1 Offset: -1
\tpublic void zload(a id) { }
\t/* GenericInstMethod :
\t|
\t|-RVA: 0x3500 Offset: 0x2900 VA: 0x180003500
\t|-zzz<__Il2CppFullySharedGenericType>.zload
\t*/
}
"""


class DumpParserTests(unittest.TestCase):
    def test_parses_interfaces_consts_and_generic_insts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "dump.cs"
            p.write_text(_SYNTH_REF_DUMP, encoding="utf-8")
            idx = parse_dump_cs(p)

        fnb = idx.find_class("", "fnb")
        self.assertIsNotNone(fnb)
        self.assertEqual(len(fnb.methods), 1)
        self.assertEqual(fnb.methods[0].name, "abcd")
        self.assertEqual(fnb.methods[0].slot, 0)

        gms = idx.find_class("", "gms")
        self.assertIsNotNone(gms)
        const_f = [f for f in gms.fields if f.is_const]
        self.assertEqual(len(const_f), 1)
        self.assertEqual(const_f[0].const_value, '"ActionBar1"')

        # Generic instantiation RVA lookup
        gen = idx.methods_starting_at_rva(0x3000)
        self.assertEqual(len(gen), 1)
        self.assertEqual(gen[0][2], "gpd<__Il2CppFullySharedGenericType>.bgor")

    def test_is_obfuscated_ident(self) -> None:
        self.assertTrue(is_obfuscated_ident("gms"))
        self.assertTrue(is_obfuscated_ident("<choz>k__BackingField"))
        self.assertTrue(is_obfuscated_ident("evk.eve"))
        self.assertFalse(is_obfuscated_ident("Layer"))
        self.assertFalse(is_obfuscated_ident("GameCompositor"))


class SymbolMigratorTests(unittest.TestCase):
    def test_migrates_renamed_classes_fields_and_methods(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rp = Path(tmp) / "ref.cs"
            tp = Path(tmp) / "tgt.cs"
            rp.write_text(_SYNTH_REF_DUMP, encoding="utf-8")
            tp.write_text(_SYNTH_TGT_DUMP, encoding="utf-8")
            ref_dump = parse_dump_cs(rp)
            tgt_dump = parse_dump_cs(tp)

        matcher = ClassMatcher(ref_dump, tgt_dump)
        req = {("", "fnb"), ("", "gms"), ("", "gpd<a>")}
        matches = matcher.solve(req)

        self.assertEqual(matches[("", "fnb")].tgt_key, ("", "xqz"))
        self.assertEqual(matches[("", "gms")].tgt_key, ("", "yyy"))
        self.assertEqual(matches[("", "gpd<a>")].tgt_key, ("", "zzz<a>"))

        ref_gms = ref_dump.find_class("", "gms")
        tgt_yyy = tgt_dump.find_class("", "yyy")
        assert ref_gms is not None and tgt_yyy is not None
        ref_bus = next(f for f in ref_gms.fields if f.name == "chhl")
        self.assertEqual(match_field(ref_gms, ref_bus, tgt_yyy, matcher).name, "zbus")

        ref_m = next(m for m in ref_gms.methods if m.name == "bgcm")
        self.assertEqual(match_method(ref_gms, ref_m, tgt_yyy, matcher).name, "zadd")


class ProfileMigratorX64Tests(unittest.TestCase):
    def test_x64_encoders_match_known_profile_bytes(self) -> None:
        # Matches verified 3.8.4.9 profile owner_hex / bus_hex encodings exactly.
        self.assertEqual(encode_mov_reg_reg(8, 3).hex(), "4c8bc3")   # mov r8, rbx
        self.assertEqual(encode_mov_reg_reg(8, 14).hex(), "4d8bc6")  # mov r8, r14
        self.assertEqual(encode_mov_reg_mem(8, 3, 0x18).hex(), "4c8b4318")  # mov r8, [rbx+0x18]
        self.assertEqual(encode_mov_reg_mem(8, 4, 0xD0).hex(), "4c8b8424d0000000")  # mov r8, [rsp+0xd0]
        self.assertEqual(encode_mov_reg_mem(11, 13, 0x18).hex(), "4d8b5d18")  # mov r11, [r13+0x18]
        self.assertEqual(encode_mov_reg_mem(11, 4, 0x38).hex(), "4c8b5c2438")  # mov r11, [rsp+0x38]
        self.assertEqual(encode_xor_reg32_self(12).hex(), "4533e4")  # xor r12d, r12d
        self.assertEqual(encode_xor_reg32_self(13).hex(), "4533ed")  # xor r13d, r13d

    def test_analyze_this_location_tracks_register_and_stack_spills(self) -> None:
        # mov [rsp+8], rcx; push rbx; sub rsp, 0x20; mov r14, rcx
        code = bytes.fromhex("48 89 4c 24 08 53 48 83 ec 20 4c 8b f1")
        cs = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
        cs.detail = True
        insns = list(cs.disasm(code, 0x1000))
        loc = analyze_this_location(insns)
        self.assertIn(14, loc.regs)
        # Saved at [rsp+8] before push(+8) and sub(+0x20) -> final [rsp+0x30]
        self.assertIn(0x30, loc.stack_offsets)


class AutoUpdateTests(unittest.TestCase):
    def test_find_best_reference_snapshot_selects_highest_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            refs = Path(tmp)
            for ver in ("3.8.4.9", "3.8.10.1", "3.7.13.17"):
                d = refs / ver
                d.mkdir()
                for fname in ("GameAssembly.dll", "dump.cs", f"profile-{ver}.json", f"symbols-{ver}.json"):
                    (d / fname).write_bytes(b"ok")
            # Incomplete newer version must be ignored.
            (refs / "3.9.0.0").mkdir()
            (refs / "3.9.0.0/dump.cs").write_bytes(b"partial")

            best = find_best_reference_snapshot(refs)
            self.assertEqual(best[0], "3.8.10.1")
            self.assertGreater(_version_tuple("3.8.10.1"), _version_tuple("3.8.4.9"))

    def test_reference_recipe_loads_cleanly(self) -> None:
        recipe_path = PROJECT_DIR / "core/recipes/reference-recipe.json.gz"
        self.assertTrue(recipe_path.is_file(), "core/recipes/reference-recipe.json.gz must exist")
        ref_profile, ref_symbols, ref_dump, ref_pe = load_reference_recipe(recipe_path)
        self.assertGreaterEqual(len(ref_profile["scoped"]), 100)
        self.assertGreaterEqual(len(ref_profile["interface"]), 200)
        self.assertGreaterEqual(len(ref_symbols["symbols"]), 150)
        self.assertGreater(len(ref_dump.classes), 500)
        self.assertGreater(len(ref_pe._funcs), 100)


if __name__ == "__main__":
    unittest.main()
