"""Autonomous binary profile migrator for Shared-Engine `profile-<version>.json`.

Migrates all 395 patch sites (Compositor.Update, scoped calls, CachedDataService options,
interface prologues, mid-function hooks, and x64 `.pdata`/`.xdata` unwind_prologues) from
a reference `(profile.json, symbols.json, dump.cs, GameAssembly.dll)` onto any target
Dofus 3 build using structural class/method matching + Capstone x64 analysis, and gates the
result through `patch_profiles.assemble_standalone_patch`.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path
import struct
import sys

import capstone
from capstone import x86 as cs_x86

from dump_parser import ClassDef, DumpIndex, MethodDef, is_obfuscated_ident, parse_dump_cs
from pe_utils import PeImage
from symbol_migrator import (
    ClassMatcher,
    _PRIV_IMPL_PREFIX,
    _counter_dice,
    canonicalize_type,
    match_field,
    match_method,
    migrate_symbols,
    sha256_file,
    strip_generic_args,
)


# Capstone register ID -> architectural x86-64 register index (0..15).
_CS_REG_TO_IDX: dict[int, int] = {
    cs_x86.X86_REG_RAX: 0, cs_x86.X86_REG_EAX: 0,
    cs_x86.X86_REG_RCX: 1, cs_x86.X86_REG_ECX: 1,
    cs_x86.X86_REG_RDX: 2, cs_x86.X86_REG_EDX: 2,
    cs_x86.X86_REG_RBX: 3, cs_x86.X86_REG_EBX: 3,
    cs_x86.X86_REG_RSP: 4, cs_x86.X86_REG_ESP: 4,
    cs_x86.X86_REG_RBP: 5, cs_x86.X86_REG_EBP: 5,
    cs_x86.X86_REG_RSI: 6, cs_x86.X86_REG_ESI: 6,
    cs_x86.X86_REG_RDI: 7, cs_x86.X86_REG_EDI: 7,
    cs_x86.X86_REG_R8: 8,  cs_x86.X86_REG_R8D: 8,
    cs_x86.X86_REG_R9: 9,  cs_x86.X86_REG_R9D: 9,
    cs_x86.X86_REG_R10: 10, cs_x86.X86_REG_R10D: 10,
    cs_x86.X86_REG_R11: 11, cs_x86.X86_REG_R11D: 11,
    cs_x86.X86_REG_R12: 12, cs_x86.X86_REG_R12D: 12,
    cs_x86.X86_REG_R13: 13, cs_x86.X86_REG_R13D: 13,
    cs_x86.X86_REG_R14: 14, cs_x86.X86_REG_R14D: 14,
    cs_x86.X86_REG_R15: 15, cs_x86.X86_REG_R15D: 15,
}
_NONVOLATILE_REGS = frozenset({3, 5, 6, 7, 12, 13, 14, 15})  # rbx, rbp, rsi, rdi, r12..r15


def encode_mov_reg_reg(dst: int, src: int) -> bytes:
    """Encode `mov dst64, src64` using opcode 0x8B (dst = reg field, src = rm field)."""
    rex = 0x48 | ((dst >> 3) << 2) | (src >> 3)
    modrm = 0xC0 | ((dst & 7) << 3) | (src & 7)
    return bytes((rex, 0x8B, modrm))


def encode_mov_reg_mem(dst: int, base: int, disp: int) -> bytes:
    """Encode `mov dst64, qword ptr [base64 + disp]`."""
    rex = 0x48 | ((dst >> 3) << 2) | (base >> 3)
    reg_f = (dst & 7) << 3
    rm_f = base & 7
    needs_sib = rm_f == 4  # rsp / r12

    if disp == 0 and rm_f != 5:  # rbp/r13 require disp8=0
        modrm = reg_f | rm_f
        out = bytearray((rex, 0x8B, modrm))
        if needs_sib:
            out.append(0x24)
        return bytes(out)
    if -128 <= disp <= 127:
        modrm = 0x40 | reg_f | rm_f
        out = bytearray((rex, 0x8B, modrm))
        if needs_sib:
            out.append(0x24)
        out.append(disp & 0xFF)
        return bytes(out)
    modrm = 0x80 | reg_f | rm_f
    out = bytearray((rex, 0x8B, modrm))
    if needs_sib:
        out.append(0x24)
    out.extend(struct.pack("<i", disp))
    return bytes(out)


def encode_xor_reg32_self(reg: int) -> bytes:
    """Encode `xor reg32, reg32` (used for `effet_aquatique` zeroing)."""
    if reg >= 8:
        r = reg & 7
        return bytes((0x45, 0x33, 0xC0 | (r << 3) | r))
    return bytes((0x33, 0xC0 | (reg << 3) | reg))


@dataclass(frozen=True)
class ThisLocation:
    regs: tuple[int, ...]         # non-volatile registers holding `this` (rcx on entry)
    stack_offsets: tuple[int, ...] # `[rsp + off]` slots holding `this` after prologue


def analyze_this_location(insns: list[capstone.CsInsn], before_addr: int | None = None) -> ThisLocation:
    """Trace where `rcx` (entry `this` pointer) is saved in an x64 function's prologue."""
    rsp_delta = 0
    reg_holders: list[int] = []
    # Track `[rsp + pre_delta_off]` saved before `sub rsp, imm`, adjusting by final `rsp_delta`.
    raw_stack_saves: list[tuple[int, int]] = []  # (saved_off_at_time, rsp_delta_at_time)
    rcx_live = True

    limit = min(len(insns), 40)
    for i in range(limit):
        ins = insns[i]
        if before_addr is not None and ins.address >= before_addr:
            break
        mn = ins.mnemonic
        ops = ins.operands

        # Stop tracing prologue after first call or conditional/unconditional jump.
        if mn == "call" or mn.startswith("j") or mn == "ret":
            break

        if mn == "push" and len(ops) == 1:
            rsp_delta += 8
            continue
        if mn == "sub" and len(ops) == 2 and ops[0].type == cs_x86.X86_OP_REG and ops[0].reg == cs_x86.X86_REG_RSP and ops[1].type == cs_x86.X86_OP_IMM:
            rsp_delta += ops[1].imm
            continue

        if mn == "mov" and len(ops) == 2:
            # mov reg, rcx
            if rcx_live and ops[0].type == cs_x86.X86_OP_REG and ops[1].type == cs_x86.X86_OP_REG:
                src = _CS_REG_TO_IDX.get(ops[1].reg)
                dst = _CS_REG_TO_IDX.get(ops[0].reg)
                if src == 1 and dst is not None and dst != 1:
                    if dst not in reg_holders:
                        reg_holders.append(dst)
                    continue
                if dst == 1:
                    rcx_live = False
                elif dst in reg_holders and src not in reg_holders:
                    reg_holders.remove(dst)
            # mov [rsp + off], rcx (or mov [rsp + off], <reg_holder>)
            elif ops[0].type == cs_x86.X86_OP_MEM and ops[0].mem.base == cs_x86.X86_REG_RSP and ops[1].type == cs_x86.X86_OP_REG:
                src = _CS_REG_TO_IDX.get(ops[1].reg)
                if (rcx_live and src == 1) or (src in reg_holders):
                    raw_stack_saves.append((ops[0].mem.disp, rsp_delta))
            elif ops[0].type == cs_x86.X86_OP_REG:
                dst = _CS_REG_TO_IDX.get(ops[0].reg)
                if dst == 1:
                    rcx_live = False
                elif dst in reg_holders:
                    reg_holders.remove(dst)
        elif mn in ("xor", "lea", "add", "sub") and ops and ops[0].type == cs_x86.X86_OP_REG:
            dst = _CS_REG_TO_IDX.get(ops[0].reg)
            if dst == 1:
                rcx_live = False
            elif dst in reg_holders:
                reg_holders.remove(dst)

    # Convert saved stack offsets to post-prologue `[rsp + off]`.
    post_stack: list[int] = []
    for off, d_at_save in raw_stack_saves:
        post_off = off + (rsp_delta - d_at_save)
        if post_off not in post_stack:
            post_stack.append(post_off)

    # Prefer non-volatile registers first.
    nv = [r for r in reg_holders if r in _NONVOLATILE_REGS]
    others = [r for r in reg_holders if r not in _NONVOLATILE_REGS]
    return ThisLocation(tuple(nv + others), tuple(post_stack))


def _canonicalize_generic_label(
    label: str,
    matcher: ClassMatcher,
    *,
    is_target: bool,
) -> str:
    """Canonicalize a DumpIndex generic instantiation label like `gpd<__Il2CppFullySharedGenericType>.bgor`."""
    # Split off `.methodName` suffix
    dot = label.rfind(".")
    if dot == -1:
        return label
    cls_part = label[:dot]
    meth_part = label[dot + 1:]
    base_map = matcher.mapped_tgt_bases if is_target else matcher.base_map
    kind_map = matcher.tgt_kinds if is_target else matcher.ref_kinds
    canon_cls = canonicalize_type(
        cls_part,
        self_base="",
        base_to_mapped=base_map,
        kind_map=kind_map,
        is_target=is_target,
    )
    canon_meth = "OBF" if is_obfuscated_ident(meth_part) else meth_part
    return f"{canon_cls}.{canon_meth}"


def _window_features(
    insns: list[capstone.CsInsn],
    idx: int,
    dump: DumpIndex,
    matcher: ClassMatcher,
    *,
    is_target: bool,
    radius: int = 12,
) -> Counter:
    """Normalized x64 instruction context bag around `insns[idx]`."""
    fp: Counter = Counter()
    lo = max(0, idx - radius)
    hi = min(len(insns), idx + radius + 1)
    base_map = matcher.mapped_tgt_bases if is_target else matcher.base_map

    for j in range(lo, hi):
        ins = insns[j]
        delta = j - idx
        mn = ins.mnemonic
        fp[("mn_bag", mn)] += 1
        if -5 <= delta <= 5:
            fp[("mn_pos", delta, mn)] += 2

        for op in ins.operands:
            if op.type == cs_x86.X86_OP_MEM:
                if op.mem.base != cs_x86.X86_REG_RIP and 0x8 <= op.mem.disp <= 0x800:
                    fp[("disp_bag", mn, op.mem.disp)] += 2
                    if -4 <= delta <= 4:
                        fp[("disp_pos", delta, mn, op.mem.disp)] += 3
            elif op.type == cs_x86.X86_OP_IMM and mn not in ("call", "jmp", "je", "jne", "jg", "jl", "jge", "jle", "ja", "jb", "jae", "jbe"):
                if -256 <= op.imm <= 4096:
                    fp[("imm_bag", mn, op.imm)] += 1
                    if -3 <= delta <= 3:
                        fp[("imm_pos", delta, mn, op.imm)] += 2

        if mn == "call" and ins.operands and ins.operands[0].type == cs_x86.X86_OP_IMM:
            callee_rva = ins.operands[0].imm
            entries = dump.methods_starting_at_rva(callee_rva)
            if entries:
                _, cm, _ = entries[0]
                c_ns, c_name = cm.class_key
                if c_ns and not c_ns.startswith(_PRIV_IMPL_PREFIX):
                    cm_name = cm.name if not is_obfuscated_ident(cm.name) else "OBF"
                    fp[("call", c_ns, c_name, cm_name)] += 4
                    if -4 <= delta <= 4:
                        fp[("call_pos", delta, c_ns, c_name, cm_name)] += 4
                elif c_ns == "":
                    cb = strip_generic_args(c_name)
                    mapped = cb if (is_target and cb in base_map) else (base_map.get(cb) if not is_target else None)
                    if mapped is not None:
                        fp[("call_m", mapped)] += 3
    return fp


def _assign_1to1_by_context(
    ref_insns: list[capstone.CsInsn],
    ref_indices: list[int],
    tgt_insns: list[capstone.CsInsn],
    tgt_indices: list[int],
    ref_dump: DumpIndex,
    tgt_dump: DumpIndex,
    matcher: ClassMatcher,
) -> dict[int, int]:
    """Match each index in `ref_indices` to a unique index in `tgt_indices` using context windows."""
    if len(ref_indices) == 1 and len(tgt_indices) == 1:
        return {ref_indices[0]: tgt_indices[0]}

    ref_fps = {ri: _window_features(ref_insns, ri, ref_dump, matcher, is_target=False) for ri in ref_indices}
    tgt_fps = {ti: _window_features(tgt_insns, ti, tgt_dump, matcher, is_target=True) for ti in tgt_indices}

    n_ref = max(len(ref_insns), 1)
    n_tgt = max(len(tgt_insns), 1)

    pairs: list[tuple[float, int, int]] = []
    for r_ord, ri in enumerate(ref_indices):
        r_pos = ri / n_ref
        r_rel_ord = r_ord / max(len(ref_indices), 1)
        for t_ord, ti in enumerate(tgt_indices):
            dice, _ = _counter_dice(ref_fps[ri], tgt_fps[ti])
            pos_sim = 1.0 - abs(r_pos - (ti / n_tgt))
            ord_sim = 1.0 - abs(r_rel_ord - (t_ord / max(len(tgt_indices), 1)))
            score = dice * 0.85 + ord_sim * 0.10 + pos_sim * 0.05
            pairs.append((score, ri, ti))

    pairs.sort(key=lambda x: x[0], reverse=True)
    assigned: dict[int, int] = {}
    used_tgt: set[int] = set()
    for _, ri, ti in pairs:
        if ri in assigned or ti in used_tgt:
            continue
        assigned[ri] = ti
        used_tgt.add(ti)
        if len(assigned) == len(ref_indices):
            break
    return assigned


class MethodResolver:
    """Cached resolver mapping any reference RVA (regular method or generic instantiation) to target RVA."""

    def __init__(
        self,
        ref_dump: DumpIndex,
        tgt_dump: DumpIndex,
        ref_pe: PeImage,
        tgt_pe: PeImage,
        matcher: ClassMatcher,
    ) -> None:
        self.ref_dump = ref_dump
        self.tgt_dump = tgt_dump
        self.ref_pe = ref_pe
        self.tgt_pe = tgt_pe
        self.matcher = matcher
        self._rva_cache: dict[int, tuple[int, ClassDef, MethodDef, str]] = {}
        self._insns_ref_cache: dict[int, list[capstone.CsInsn]] = {}
        self._insns_tgt_cache: dict[int, list[capstone.CsInsn]] = {}

    def ref_insns(self, rva: int) -> list[capstone.CsInsn]:
        res = self._insns_ref_cache.get(rva)
        if res is None:
            res = self.ref_pe.disasm_function(rva)
            self._insns_ref_cache[rva] = res
        return res

    def tgt_insns(self, rva: int) -> list[capstone.CsInsn]:
        res = self._insns_tgt_cache.get(rva)
        if res is None:
            res = self.tgt_pe.disasm_function(rva)
            self._insns_tgt_cache[rva] = res
        return res

    def resolve_method_rva(self, ref_method_rva: int) -> tuple[int, ClassDef, MethodDef, str]:
        """Map a reference method/generic-inst start RVA -> `(tgt_rva, tgt_cls, tgt_mdef, tgt_label)`."""
        cached = self._rva_cache.get(ref_method_rva)
        if cached is not None:
            return cached

        entries = self.ref_dump.methods_starting_at_rva(ref_method_rva)
        if not entries:
            raise RuntimeError(f"Reference method RVA 0x{ref_method_rva:x} not found in reference dump")

        # Prefer an entry whose class is already matched, and direct non-generic over generic inst.
        def _entry_rank(e: tuple[int, MethodDef, str]) -> tuple[int, int, int]:
            in_map = 1 if e[1].class_key in self.matcher.class_map else 0
            is_direct = 1 if e[1].rva == ref_method_rva else 0
            not_compiler = 0 if "<>" in e[1].class_key[1] else 1
            return (in_map, is_direct, not_compiler)

        chosen = max(entries, key=_entry_rank)
        _, ref_mdef, ref_label = chosen
        ref_cls = self.ref_dump.find_class(*ref_mdef.class_key)
        if ref_cls is None:
            raise RuntimeError(f"Reference class {ref_mdef.class_key} missing")
        tgt_key = self.matcher.class_map.get(ref_cls.key)
        if tgt_key is None:
            raise RuntimeError(f"Class {ref_cls.full_name} was not matched in target dump")
        tgt_cls = self.tgt_dump.find_class(*tgt_key)
        if tgt_cls is None:
            raise RuntimeError(f"Target class {tgt_key} missing")

        tgt_mdef = match_method(ref_cls, ref_mdef, tgt_cls, self.matcher, ref_pe=self.ref_pe, tgt_pe=self.tgt_pe)

        if ref_mdef.rva == ref_method_rva:
            if tgt_mdef.rva <= 0:
                raise RuntimeError(f"Matched target method {tgt_cls.full_name}.{tgt_mdef.name} has no RVA")
            res = (tgt_mdef.rva, tgt_cls, tgt_mdef, f"{tgt_cls.full_name}.{tgt_mdef.name}")
        else:
            # Generic instantiation RVA: match among `tgt_mdef.generic_insts`.
            if not tgt_mdef.generic_insts:
                raise RuntimeError(f"Target generic method {tgt_cls.full_name}.{tgt_mdef.name} has no generic_insts")
            ref_canon = _canonicalize_generic_label(ref_label, self.matcher, is_target=False)
            cands = [
                (grva, glabel) for grva, glabel in tgt_mdef.generic_insts
                if _canonicalize_generic_label(glabel, self.matcher, is_target=True) == ref_canon
            ]
            if not cands:
                # Fallback: prefer `__Il2CppFullySharedGenericType` if reference had it.
                if "__Il2CppFullySharedGenericType" in ref_label:
                    cands = [(g, l) for g, l in tgt_mdef.generic_insts if "__Il2CppFullySharedGenericType" in l]
                if not cands:
                    cands = list(tgt_mdef.generic_insts)
            if len(cands) == 1:
                grva, glabel = cands[0]
            else:
                # Disambiguate by code fingerprint.
                from symbol_migrator import _code_fingerprint
                ref_fp = _code_fingerprint(self.ref_pe, ref_method_rva, self.ref_dump, self.matcher.base_map, is_target=False)
                grva, glabel = max(
                    cands,
                    key=lambda pair: _counter_dice(
                        ref_fp,
                        _code_fingerprint(self.tgt_pe, pair[0], self.tgt_dump, self.matcher.mapped_tgt_bases, is_target=True),
                    )[0],
                )
            res = (grva, tgt_cls, tgt_mdef, glabel)

        self._rva_cache[ref_method_rva] = res
        return res


def _adapt_owner_hex(
    ref_owner_hex: str,
    ref_caller_cls: ClassDef,
    tgt_caller_cls: ClassDef,
    ref_insns: list[capstone.CsInsn],
    ref_site_addr: int,
    tgt_insns: list[capstone.CsInsn],
    tgt_site_addr: int,
    matcher: ClassMatcher,
    pe_cs: capstone.Cs,
) -> str:
    """Adapt a `scoped` entry's `owner_hex` to target register allocation / field offsets."""
    if not ref_owner_hex or ref_owner_hex == "4533c0":
        return ref_owner_hex

    raw = bytes.fromhex(ref_owner_hex)
    dis = list(pe_cs.disasm(raw, 0))
    if len(dis) != 1 or dis[0].mnemonic != "mov" or len(dis[0].operands) != 2:
        return ref_owner_hex

    dst_op, src_op = dis[0].operands
    if dst_op.type != cs_x86.X86_OP_REG or _CS_REG_TO_IDX.get(dst_op.reg) != 8:
        return ref_owner_hex

    ref_this = analyze_this_location(ref_insns, before_addr=ref_site_addr)
    tgt_this = analyze_this_location(tgt_insns, before_addr=tgt_site_addr)

    # Case 1: `mov r8, <reg>` where `<reg>` held `this` in ref_caller.
    if src_op.type == cs_x86.X86_OP_REG:
        ref_reg = _CS_REG_TO_IDX.get(src_op.reg)
        if ref_reg is not None and ref_reg in ref_this.regs:
            if tgt_this.regs:
                return encode_mov_reg_reg(8, tgt_this.regs[0]).hex()
            if tgt_this.stack_offsets:
                return encode_mov_reg_mem(8, 4, tgt_this.stack_offsets[0]).hex()
        return ref_owner_hex

    # Case 2: `mov r8, [rsp + disp]` where `this` was spilled to stack in ref_caller.
    if src_op.type == cs_x86.X86_OP_MEM and src_op.mem.base == cs_x86.X86_REG_RSP:
        disp = src_op.mem.disp
        if disp in ref_this.stack_offsets:
            if tgt_this.regs:
                return encode_mov_reg_reg(8, tgt_this.regs[0]).hex()
            if tgt_this.stack_offsets:
                return encode_mov_reg_mem(8, 4, tgt_this.stack_offsets[0]).hex()
        return ref_owner_hex

    # Case 3: `mov r8, [<reg> + disp]` where `<reg>` held `this` in ref_caller (reading a field of `this`).
    if src_op.type == cs_x86.X86_OP_MEM:
        ref_base = _CS_REG_TO_IDX.get(src_op.mem.base)
        ref_disp = src_op.mem.disp
        if ref_base is not None and ref_base in ref_this.regs:
            # Map field offset from ref_caller_cls to tgt_caller_cls if field exists on ref_caller_cls.
            tgt_disp = ref_disp
            ref_f = next((f for f in ref_caller_cls.fields if not f.is_static and f.offset == ref_disp), None)
            if ref_f is not None:
                try:
                    tgt_f = match_field(ref_caller_cls, ref_f, tgt_caller_cls, matcher)
                    tgt_disp = tgt_f.offset
                except RuntimeError:
                    pass
            if tgt_this.regs:
                return encode_mov_reg_mem(8, tgt_this.regs[0], tgt_disp).hex()
    return ref_owner_hex


def _adapt_bus_hex_for_layer_service(
    ref_bus_hex: str,
    tgt_insns: list[capstone.CsInsn],
    tgt_site_addr: int,
    has_receveur: bool,
    bus_field_offset: int,
) -> str:
    """Compute `bus_hex` (`mov r11, [<this> + bus_offset]`) for `Ui_LayerServiceClass` sites."""
    if has_receveur:
        # `receveur` saves original RCX into `[rsp + 0x38]`, so `mov r11, [rsp+0x38]; mov r11, [r11+off]`.
        return (encode_mov_reg_mem(11, 4, 0x38) + encode_mov_reg_mem(11, 11, bus_field_offset)).hex()
    tgt_this = analyze_this_location(tgt_insns, before_addr=tgt_site_addr)
    if tgt_this.regs:
        return encode_mov_reg_mem(11, tgt_this.regs[0], bus_field_offset).hex()
    return ref_bus_hex


def _find_null_ref_throw_call(insns: list[capstone.CsInsn]) -> tuple[int, int] | None:
    """In `eya.uzu`, find the tail `call <il2cpp_codegen_raise_null_reference_exception>` targeted by >=15 `je`."""
    je_targets: Counter[int] = Counter()
    for ins in insns:
        if ins.mnemonic == "je" and ins.operands and ins.operands[0].type == cs_x86.X86_OP_IMM:
            je_targets[ins.operands[0].imm] += 1
    if not je_targets:
        return None
    top_addr, count = je_targets.most_common(1)[0]
    if count < 10:
        return None
    for i, ins in enumerate(insns):
        if ins.address == top_addr and ins.mnemonic == "call" and ins.operands and ins.operands[0].type == cs_x86.X86_OP_IMM:
            return (i, ins.operands[0].imm)
    return None


def _collect_profile_classes(ref_profile: dict, ref_dump: DumpIndex) -> set[tuple[str, str]]:
    """Collect every class key referenced by any RVA in `ref_profile` so `ClassMatcher` solves them all."""
    keys: set[tuple[str, str]] = set()
    rvas: list[int] = [int(ref_profile["update_rva"], 16)]
    for s in ref_profile["scoped"]:
        rvas.append(int(s["site"], 16))
        rvas.append(int(s["original"], 16))
    for o in ref_profile["options"]:
        rvas.append(int(o["site"], 16))
    for e in ref_profile["interface"]:
        rvas.append(int(e["site"], 16))
    for rva in rvas:
        starts = ref_dump.methods_starting_at_rva(rva)
        if starts:
            chosen = max(starts, key=lambda e: (1 if e[1].rva == rva else 0, 0 if "<>" in e[1].class_key[1] else 1))
            keys.add(chosen[1].class_key)
        else:
            m = ref_dump.method_at_rva(rva)
            if m is not None:
                keys.add(m[1].class_key)
    return keys


def migrate_profile(
    ref_profile: dict,
    ref_symbols: dict,
    ref_dump: DumpIndex,
    ref_pe: PeImage,
    tgt_dump: DumpIndex,
    tgt_pe: PeImage,
    *,
    target_version: str,
    target_assembly_sha256: str,
    target_metadata_sha256: str,
    target_unity_player_sha256: str,
    verbose: bool = False,
) -> tuple[dict, dict, dict]:
    """Migrate BOTH `symbols-<version>.json` and `profile-<version>.json` onto a target build.

    Returns `(migrated_symbols, migrated_profile, report)`.
    """
    # 1. Solve all symbol + profile classes together in ONE fixed-point pass!
    extra_keys = _collect_profile_classes(ref_profile, ref_dump)
    tgt_symbols, matcher, sym_report = migrate_symbols(
        ref_symbols,
        ref_dump,
        tgt_dump,
        target_version=target_version,
        target_metadata_sha256=target_metadata_sha256,
        ref_pe=ref_pe,
        tgt_pe=tgt_pe,
        extra_class_keys=extra_keys,
        verbose=verbose,
    )
    still_missing = sorted(k for k in extra_keys if k not in matcher.class_map)
    if still_missing:
        raise RuntimeError(f"Unmatched profile classes ({len(still_missing)}): {still_missing[:10]}")

    resolver = MethodResolver(ref_dump, tgt_dump, ref_pe, tgt_pe, matcher)

    # 2. Top-level `update_rva`, adaptive prologue/unwind, & `registry_field`.
    ref_update_rva = int(ref_profile["update_rva"], 16)
    tgt_update_rva, _, _, _ = resolver.resolve_method_rva(ref_update_rva)
    update_pb, update_rip_off = tgt_pe.extract_prologue(tgt_update_rva, min_bytes=5)
    update_uw = tgt_pe.unwind_info_bytes(tgt_update_rva, prologue_len=len(update_pb))
    registry_field = tgt_symbols["symbols"]["Compositor_RegistryField"]

    # Helper to find instruction index by exact address.
    def idx_at_addr(insns: list[capstone.CsInsn], addr: int) -> int:
        for i, ins in enumerate(insns):
            if ins.address == addr:
                return i
        raise RuntimeError(f"Instruction at 0x{addr:x} not found in disassembled function")

    # 3. Migrate `options` (9 sites in CachedDataService), grouped by enclosing method.
    opt_by_method: dict[int, list[tuple[int, dict]]] = {}
    for pos, o in enumerate(ref_profile["options"]):
        site = int(o["site"], 16)
        m = ref_dump.method_at_rva(site)
        assert m is not None
        opt_by_method.setdefault(m[0], []).append((pos, o))

    new_options: list[dict | None] = [None] * len(ref_profile["options"])
    for ref_m_rva, items in opt_by_method.items():
        tgt_m_rva, _, _, _ = resolver.resolve_method_rva(ref_m_rva)
        r_insns = resolver.ref_insns(ref_m_rva)
        t_insns = resolver.tgt_insns(tgt_m_rva)

        ref_idxs = [idx_at_addr(r_insns, int(o["site"], 16)) for _, o in items]
        tgt_cands = [
            i for i, ins in enumerate(t_insns)
            if ins.mnemonic == "mov"
            and len(ins.operands) == 2
            and ins.operands[0].type == cs_x86.X86_OP_REG
            and _CS_REG_TO_IDX.get(ins.operands[0].reg) in (1, 2)  # rcx / rdx
            and ins.operands[1].type == cs_x86.X86_OP_MEM
            and _CS_REG_TO_IDX.get(ins.operands[1].mem.base) == 0  # rax
            and ins.operands[1].mem.disp == 0xB8
        ]
        mapping = _assign_1to1_by_context(r_insns, ref_idxs, t_insns, tgt_cands, ref_dump, tgt_dump, matcher)
        tgt_this = analyze_this_location(t_insns)
        for (pos, o), ri in zip(items, ref_idxs):
            ti = mapping[ri]
            t_ins = t_insns[ti]
            dst_reg = _CS_REG_TO_IDX[t_ins.operands[0].reg]
            owner_reg = tgt_this.regs[0] if tgt_this.regs else o["owner_register"]
            new_options[pos] = {
                "name": o["name"],
                "site": hex(t_ins.address),
                "owner_register": owner_reg,
                "destination_register": dst_reg,
            }

    # 4. Migrate `scoped` (140 call sites), grouped by `(ref_caller_rva, ref_callee_rva)`.
    scoped_groups: dict[tuple[int, int], list[tuple[int, dict]]] = {}
    for pos, s in enumerate(ref_profile["scoped"]):
        site = int(s["site"], 16)
        orig = int(s["original"], 16)
        m = ref_dump.method_at_rva(site)
        assert m is not None
        scoped_groups.setdefault((m[0], orig), []).append((pos, s))

    new_scoped: list[dict | None] = [None] * len(ref_profile["scoped"])
    # Remember the matched `exception_population_entite` site RVA in `eya.uzu` for `entite_absente` / `effet_aquatique`!
    tgt_null_throw_site_by_method: dict[int, int] = {}

    for (ref_caller_rva, ref_callee_rva), items in scoped_groups.items():
        tgt_caller_rva, tgt_caller_cls, _, _ = resolver.resolve_method_rva(ref_caller_rva)
        ref_caller_entry = ref_dump.methods_starting_at_rva(ref_caller_rva)[0]
        ref_caller_cls = ref_dump.find_class(*ref_caller_entry[1].class_key)
        assert ref_caller_cls is not None

        r_insns = resolver.ref_insns(ref_caller_rva)
        t_insns = resolver.tgt_insns(tgt_caller_rva)
        ref_idxs = [idx_at_addr(r_insns, int(s["site"], 16)) for _, s in items]

        # Check if `ref_callee_rva` is a managed method in `ref_dump` or an IL2CPP runtime helper.
        callee_in_dump = bool(ref_dump.methods_starting_at_rva(ref_callee_rva))
        if callee_in_dump:
            tgt_callee_rva, _, _, _ = resolver.resolve_method_rva(ref_callee_rva)
            tgt_cands = [
                i for i, ins in enumerate(t_insns)
                if ins.mnemonic == "call"
                and ins.operands
                and ins.operands[0].type == cs_x86.X86_OP_IMM
                and ins.operands[0].imm == tgt_callee_rva
            ]
        else:
            # Runtime helper (e.g. `il2cpp_codegen_raise_null_reference_exception`, InterfaceInvoke thunk).
            if len(items) == 1 and items[0][1]["name"] == "exception_population_entite":
                found_throw = _find_null_ref_throw_call(t_insns)
                if found_throw is None:
                    raise RuntimeError("Could not locate null-reference throw tail call in target eya.uzu")
                tgt_cands = [found_throw[0]]
            else:
                # Candidate set: all direct `call rel32` in `tgt_caller` whose target is NOT a managed method in `tgt_dump`.
                tgt_cands = [
                    i for i, ins in enumerate(t_insns)
                    if ins.mnemonic == "call"
                    and ins.operands
                    and ins.operands[0].type == cs_x86.X86_OP_IMM
                    and not tgt_dump.methods_starting_at_rva(ins.operands[0].imm)
                ]

        if len(tgt_cands) < len(items):
            raise RuntimeError(
                f"Scoped group {[s['name'] for _, s in items]}: found only {len(tgt_cands)} calls "
                f"in target 0x{tgt_caller_rva:x} (need {len(items)})"
            )

        mapping = _assign_1to1_by_context(r_insns, ref_idxs, t_insns, tgt_cands, ref_dump, tgt_dump, matcher)
        for (pos, s), ri in zip(items, ref_idxs):
            ti = mapping[ri]
            t_ins = t_insns[ti]
            t_orig = t_ins.operands[0].imm
            if s["name"] == "exception_population_entite":
                tgt_null_throw_site_by_method[tgt_caller_rva] = t_ins.address
            new_owner = _adapt_owner_hex(
                s["owner_hex"],
                ref_caller_cls,
                tgt_caller_cls,
                r_insns,
                r_insns[ri].address,
                t_insns,
                t_ins.address,
                matcher,
                tgt_pe._cs,
            )
            new_scoped[pos] = {
                "name": s["name"],
                "site": hex(t_ins.address),
                "original": hex(t_orig),
                "operation": s["operation"],
                "owner_hex": new_owner,
                "method_register_hex": s["method_register_hex"],
                "filter_return": s["filter_return"],
                "entity_flags": s["entity_flags"],
            }

    # 5. Migrate `interface` (245 sites) + `unwind_prologues` (172 entries).
    ref_unwind = ref_profile.get("unwind_prologues", {})
    new_interface: list[dict | None] = [None] * len(ref_profile["interface"])
    new_unwind: dict[str, str] = {}

    # Compute Ui_LayerServiceBusField offset and Ui_ViewHubBusField offset on target.
    layer_svc_cls = tgt_dump.find_class("", tgt_symbols["symbols"]["Ui_LayerServiceClass"])
    layer_bus_off = 0x18
    if layer_svc_cls is not None:
        bf = next((f for f in layer_svc_cls.fields if f.name == tgt_symbols["symbols"]["Ui_LayerServiceBusField"]), None)
        if bf is not None:
            layer_bus_off = bf.offset

    # Identify which target methods have a `receveur` hook (e.g. `gms.bgco`).
    ref_receveur_methods: set[int] = set()
    for e in ref_profile["interface"]:
        if e["kind"] == "receveur":
            m = ref_dump.method_at_rva(int(e["site"], 16))
            if m is not None:
                ref_receveur_methods.add(m[0])

    # Partition interface entries into:
    # (a) prologues (`site == method_rva`), and
    # (b) mid-function sites grouped by `(ref_method_rva, group_tag)`.
    mid_groups: dict[tuple[int, str], list[tuple[int, dict]]] = {}
    for pos, e in enumerate(ref_profile["interface"]):
        site = int(e["site"], 16)
        m = ref_dump.method_at_rva(site)
        assert m is not None
        if m[0] == site:
            # Prologue entry!
            tgt_rva, _, _, _ = resolver.resolve_method_rva(site)
            min_len = 5
            pb, rip_off = tgt_pe.extract_prologue(tgt_rva, min_bytes=min_len)
            bus_hex = e["bus_hex"]
            if e["kind"] == "ajout" and bus_hex:
                bus_hex = encode_mov_reg_mem(11, 1, layer_bus_off).hex()  # mov r11, [rcx + bus_off]
            new_interface[pos] = {
                "name": e["name"],
                "site": hex(tgt_rva),
                "original_hex": pb.hex(),
                "kind": e["kind"],
                "bus_hex": bus_hex,
                "rip_offset": rip_off,
                "target": None,
            }
            if e["name"] in ref_unwind:
                uw = tgt_pe.unwind_info_bytes(tgt_rva, prologue_len=len(pb))
                if uw is None:
                    raise RuntimeError(f"Failed to extract UNWIND_INFO for {e['name']} @ 0x{tgt_rva:x}")
                new_unwind[e["name"]] = uw.hex()
        else:
            # Group `entite_absente` and `effet_aquatique` together in the same method so 1-to-1 matching avoids collisions!
            gtag = "null_je" if e["kind"] in ("entite_absente", "effet_aquatique") else e["kind"]
            mid_groups.setdefault((m[0], gtag), []).append((pos, e))

    for (ref_m_rva, gtag), items in mid_groups.items():
        tgt_m_rva, _, _, _ = resolver.resolve_method_rva(ref_m_rva)
        r_insns = resolver.ref_insns(ref_m_rva)
        t_insns = resolver.tgt_insns(tgt_m_rva)
        ref_idxs = [idx_at_addr(r_insns, int(e["site"], 16)) for _, e in items]

        if gtag == "null_je":
            throw_addr = tgt_null_throw_site_by_method.get(tgt_m_rva)
            if throw_addr is None:
                ft = _find_null_ref_throw_call(t_insns)
                if ft is None:
                    raise RuntimeError(f"No null-ref throw call found in 0x{tgt_m_rva:x}")
                throw_addr = t_insns[ft[0]].address
            tgt_cands = [
                i for i, ins in enumerate(t_insns)
                if ins.mnemonic == "je"
                and ins.size == 6
                and ins.operands
                and ins.operands[0].type == cs_x86.X86_OP_IMM
                and ins.operands[0].imm == throw_addr
            ]
            mapping = _assign_1to1_by_context(r_insns, ref_idxs, t_insns, tgt_cands, ref_dump, tgt_dump, matcher)
            for (pos, e), ri in zip(items, ref_idxs):
                ti = mapping[ri]
                t_ins = t_insns[ti]
                tgt_val = hex(throw_addr) if e["kind"] == "effet_aquatique" else None
                bus_hex = e["bus_hex"]
                if e["kind"] == "effet_aquatique":
                    # Trace the first `call` after `ti` followed by `mov <nv_reg>, rax` (r13 in 3.7, r12 in 3.8).
                    for k in range(ti + 1, min(ti + 12, len(t_insns) - 1)):
                        if t_insns[k].mnemonic == "call":
                            nxt = t_insns[k + 1]
                            if (nxt.mnemonic == "mov"
                                    and len(nxt.operands) == 2
                                    and nxt.operands[0].type == cs_x86.X86_OP_REG
                                    and nxt.operands[1].type == cs_x86.X86_OP_REG
                                    and _CS_REG_TO_IDX.get(nxt.operands[1].reg) == 0):
                                res_reg = _CS_REG_TO_IDX.get(nxt.operands[0].reg)
                                if res_reg is not None and res_reg in _NONVOLATILE_REGS:
                                    bus_hex = encode_xor_reg32_self(res_reg).hex()
                            break
                new_interface[pos] = {
                    "name": e["name"],
                    "site": hex(t_ins.address),
                    "original_hex": bytes(t_ins.bytes).hex(),
                    "kind": e["kind"],
                    "bus_hex": bus_hex,
                    "rip_offset": None,
                    "target": tgt_val,
                }
        elif gtag == "statiques":
            tgt_cands = [
                i for i, ins in enumerate(t_insns)
                if ins.mnemonic == "mov"
                and len(ins.operands) == 2
                and ins.operands[0].type == cs_x86.X86_OP_REG
                and _CS_REG_TO_IDX.get(ins.operands[0].reg) in (0, 1)  # rax / rcx
                and ins.operands[1].type == cs_x86.X86_OP_MEM
                and _CS_REG_TO_IDX.get(ins.operands[1].mem.base) == 0  # rax
                and ins.operands[1].mem.disp == 0xB8
            ]
            mapping = _assign_1to1_by_context(r_insns, ref_idxs, t_insns, tgt_cands, ref_dump, tgt_dump, matcher)
            has_rec = ref_m_rva in ref_receveur_methods
            for (pos, e), ri in zip(items, ref_idxs):
                ti = mapping[ri]
                t_ins = t_insns[ti]
                bus_hex = _adapt_bus_hex_for_layer_service(e["bus_hex"], t_insns, t_ins.address, has_rec, layer_bus_off)
                new_interface[pos] = {
                    "name": e["name"],
                    "site": hex(t_ins.address),
                    "original_hex": bytes(t_ins.bytes).hex(),
                    "kind": e["kind"],
                    "bus_hex": bus_hex,
                    "rip_offset": None,
                    "target": None,
                }
        elif gtag == "receveur":
            tgt_cands = [
                i for i, ins in enumerate(t_insns[:16])
                if ins.mnemonic == "cmp"
                and ins.size == 7
                and bytes(ins.bytes[:2]) == b"\x80\x3d"
                and ins.bytes[-1] == 0
            ]
            mapping = _assign_1to1_by_context(r_insns, ref_idxs, t_insns, tgt_cands, ref_dump, tgt_dump, matcher)
            for (pos, e), ri in zip(items, ref_idxs):
                ti = mapping[ri]
                t_ins = t_insns[ti]
                new_interface[pos] = {
                    "name": e["name"],
                    "site": hex(t_ins.address),
                    "original_hex": bytes(t_ins.bytes).hex(),
                    "kind": e["kind"],
                    "bus_hex": "",
                    "rip_offset": 2,
                    "target": None,
                }
        elif gtag == "virtuel":
            # Pattern: `mov rdx, [rdx + disp32]` (7 bytes: 48 8b 92 ..) followed immediately by `call rax` (2 bytes: ff d0).
            tgt_cands = [
                i for i in range(len(t_insns) - 1)
                if t_insns[i].mnemonic == "mov"
                and t_insns[i].size == 7
                and bytes(t_insns[i].bytes[:3]) == b"\x48\x8b\x92"
                and t_insns[i + 1].mnemonic == "call"
                and bytes(t_insns[i + 1].bytes) == b"\xff\xd0"
            ]
            mapping = _assign_1to1_by_context(r_insns, ref_idxs, t_insns, tgt_cands, ref_dump, tgt_dump, matcher)
            for (pos, e), ri in zip(items, ref_idxs):
                ti = mapping[ri]
                raw_pair = bytes(t_insns[ti].bytes) + bytes(t_insns[ti + 1].bytes)
                new_interface[pos] = {
                    "name": e["name"],
                    "site": hex(t_insns[ti].address),
                    "original_hex": raw_pair.hex(),
                    "kind": e["kind"],
                    "bus_hex": "",
                    "rip_offset": None,
                    "target": None,
                }
        elif gtag == "activation":
            # Pattern: `jmp qword ptr [rax + disp32]` (7 bytes: 48 ff a0 <disp32>)
            tgt_cands = [
                i for i, ins in enumerate(t_insns)
                if ins.mnemonic == "jmp" and ins.size == 7 and bytes(ins.bytes[:3]) == b"\x48\xff\xa0"
            ]
            mapping = _assign_1to1_by_context(r_insns, ref_idxs, t_insns, tgt_cands, ref_dump, tgt_dump, matcher)
            for (pos, e), ri in zip(items, ref_idxs):
                ti = mapping[ri]
                t_ins = t_insns[ti]
                new_interface[pos] = {
                    "name": e["name"],
                    "site": hex(t_ins.address),
                    "original_hex": bytes(t_ins.bytes).hex(),
                    "kind": e["kind"],
                    "bus_hex": "",
                    "rip_offset": None,
                    "target": None,
                }
        elif gtag == "activation_appel":
            # Pattern: `call qword ptr [rax + disp32]` (6 bytes: ff 90 <disp32>)
            tgt_cands = [
                i for i, ins in enumerate(t_insns)
                if ins.mnemonic == "call" and ins.size == 6 and bytes(ins.bytes[:2]) == b"\xff\x90"
            ]
            mapping = _assign_1to1_by_context(r_insns, ref_idxs, t_insns, tgt_cands, ref_dump, tgt_dump, matcher)
            for (pos, e), ri in zip(items, ref_idxs):
                ti = mapping[ri]
                t_ins = t_insns[ti]
                new_interface[pos] = {
                    "name": e["name"],
                    "site": hex(t_ins.address),
                    "original_hex": bytes(t_ins.bytes).hex(),
                    "kind": e["kind"],
                    "bus_hex": "",
                    "rip_offset": None,
                    "target": None,
                }
        elif gtag == "chargement":
            # Pattern: 4-byte `mov rcx, [reg + disp8]` followed by 5-byte `mov edx, 1` (`ba 01 00 00 00`).
            tgt_cands = [
                i for i in range(len(t_insns) - 1)
                if t_insns[i].mnemonic == "mov"
                and t_insns[i].size == 4
                and len(t_insns[i].operands) == 2
                and t_insns[i].operands[0].type == cs_x86.X86_OP_REG
                and _CS_REG_TO_IDX.get(t_insns[i].operands[0].reg) == 1  # rcx
                and t_insns[i].operands[1].type == cs_x86.X86_OP_MEM
                and bytes(t_insns[i + 1].bytes) == b"\xba\x01\x00\x00\x00"
            ]
            mapping = _assign_1to1_by_context(r_insns, ref_idxs, t_insns, tgt_cands, ref_dump, tgt_dump, matcher)
            for (pos, e), ri in zip(items, ref_idxs):
                ti = mapping[ri]
                raw_pair = bytes(t_insns[ti].bytes) + bytes(t_insns[ti + 1].bytes)
                tgt_this = analyze_this_location(t_insns, before_addr=t_insns[ti].address)
                # Ui_ViewHubBusField offset is 0x18 (asserted in core_il2cpp.cpp).
                bus_hex = encode_mov_reg_mem(11, tgt_this.regs[0], 0x18).hex() if tgt_this.regs else e["bus_hex"]
                new_interface[pos] = {
                    "name": e["name"],
                    "site": hex(t_insns[ti].address),
                    "original_hex": raw_pair.hex(),
                    "kind": e["kind"],
                    "bus_hex": bus_hex,
                    "rip_offset": None,
                    "target": None,
                }
        else:
            raise RuntimeError(f"Unsupported mid-function interface kind: {gtag!r}")

    assert all(x is not None for x in new_options)
    assert all(x is not None for x in new_scoped)
    assert all(x is not None for x in new_interface)

    # Preserve exact `unwind_prologues` key ordering from reference.
    ordered_unwind = {k: new_unwind[k] for k in ref_unwind if k in new_unwind}
    for k, v in new_unwind.items():
        if k not in ordered_unwind:
            ordered_unwind[k] = v

    migrated_profile = {
        "version": target_version,
        "assembly_sha256": target_assembly_sha256,
        "metadata_sha256": target_metadata_sha256,
        "unity_player_sha256": target_unity_player_sha256,
        "registry_field": registry_field,
        "update_rva": hex(tgt_update_rva),
        "scoped": new_scoped,
        "options": new_options,
        "interface": new_interface,
        "unwind_prologues": ordered_unwind,
        "retired_sites": list(ref_profile.get("retired_sites", [])),
    }
    # Record adaptive Compositor.Update prologue/unwind only when it differs from the classic default
    # so existing 3.8.4.9 profiles stay 100% schema-identical while future compiler changes still work.
    if update_pb != bytes.fromhex("40574883ec20") or update_rip_off is not None:
        migrated_profile["update_prologue_hex"] = update_pb.hex()
        if update_rip_off is not None:
            migrated_profile["update_rip_offset"] = update_rip_off
        if update_uw is not None:
            migrated_profile["update_unwind_hex"] = update_uw.hex()

    report = {
        "symbols_report": sym_report,
        "scoped_count": len(new_scoped),
        "options_count": len(new_options),
        "interface_count": len(new_interface),
        "unwind_count": len(ordered_unwind),
    }
    return (tgt_symbols, migrated_profile, report)


def verify_profile_with_assembler(profile_data: dict, assembly_path: Path) -> dict:
    """Run `patch_profiles.assemble_standalone_patch` as a strict byte-for-byte gate."""
    engine_root = Path(__file__).resolve().parent.parent
    if str(engine_root) not in sys.path:
        sys.path.insert(0, str(engine_root))
    from scripts.patch_profiles import (
        AccesInterface,
        OptionStateAccess,
        ScopedCall,
        UPDATE_PROLOGUE,
        assemble_standalone_patch,
        verify_appel_session_abi,
    )

    verify_appel_session_abi()
    scoped = tuple(ScopedCall(
        item["name"], int(item["site"], 16), int(item["original"], 16), item["operation"],
        bytes.fromhex(item["owner_hex"]), bytes.fromhex(item["method_register_hex"]),
        item["filter_return"], item["entity_flags"],
    ) for item in profile_data["scoped"])
    options = tuple(OptionStateAccess(
        item["name"], int(item["site"], 16), item["owner_register"], item["destination_register"],
    ) for item in profile_data["options"])
    interface = tuple(AccesInterface(
        item["name"], int(item["site"], 16), bytes.fromhex(item["original_hex"]), item["kind"],
        bytes.fromhex(item["bus_hex"]), item["rip_offset"],
        int(item["target"], 16) if item["target"] is not None else None,
    ) for item in profile_data["interface"])
    unwind = {name: bytes.fromhex(value) for name, value in profile_data["unwind_prologues"].items()}

    source = assembly_path.read_bytes()
    return assemble_standalone_patch(
        source,
        int(profile_data["update_rva"], 16),
        UPDATE_PROLOGUE,
        scoped,
        options,
        interface,
        cycle_visuel=True,
        deroulement_prologues=unwind,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Migrate Shared-Engine symbols + profile JSON to a new Dofus 3 build")
    parser.add_argument("--ref-profile", required=True, type=Path)
    parser.add_argument("--ref-symbols", required=True, type=Path)
    parser.add_argument("--ref-dump", required=True, type=Path)
    parser.add_argument("--ref-assembly", required=True, type=Path)
    parser.add_argument("--target-dump", required=True, type=Path)
    parser.add_argument("--target-assembly", required=True, type=Path)
    parser.add_argument("--target-metadata", required=True, type=Path)
    parser.add_argument("--target-unity-player", required=True, type=Path)
    parser.add_argument("--target-version", required=True)
    parser.add_argument("--out-symbols", required=True, type=Path)
    parser.add_argument("--out-profile", required=True, type=Path)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    ref_profile = json.loads(args.ref_profile.read_text(encoding="utf-8"))
    ref_symbols = json.loads(args.ref_symbols.read_text(encoding="utf-8"))
    ref_dump = parse_dump_cs(args.ref_dump)
    tgt_dump = parse_dump_cs(args.target_dump)
    ref_pe = PeImage(args.ref_assembly)
    tgt_pe = PeImage(args.target_assembly)

    tgt_symbols, tgt_profile, report = migrate_profile(
        ref_profile,
        ref_symbols,
        ref_dump,
        ref_pe,
        tgt_dump,
        tgt_pe,
        target_version=args.target_version,
        target_assembly_sha256=sha256_file(args.target_assembly),
        target_metadata_sha256=sha256_file(args.target_metadata),
        target_unity_player_sha256=sha256_file(args.target_unity_player),
        verbose=args.verbose,
    )

    # Strict byte-for-byte verification through patch_profiles.assemble_standalone_patch!
    assembled = verify_profile_with_assembler(tgt_profile, args.target_assembly)

    args.out_symbols.parent.mkdir(parents=True, exist_ok=True)
    args.out_profile.parent.mkdir(parents=True, exist_ok=True)
    args.out_symbols.write_text(json.dumps(tgt_symbols, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    args.out_profile.write_text(json.dumps(tgt_profile, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(
        f"Verified & wrote symbols + profile for {args.target_version}: "
        f"sites={len(assembled['sites'])}, fixups={len(assembled['fixups'])}, unwind={len(assembled['unwinds'])}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
