"""Autonomous structural migrator for Shared-Engine `symbols-<version>.json`.

Migrates every obfuscated class, field, method, array, zoneRenderer, and staticIsolation
entry from a reference `(symbols.json, dump.cs[, GameAssembly.dll])` to any target Dofus 3
`dump.cs` (and optional `GameAssembly.dll`), using iterative relational fixed-point
matching without hardcoded obfuscated identifiers.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import sys

from dump_parser import ClassDef, DumpIndex, FieldDef, MethodDef, is_obfuscated_ident, parse_dump_cs
from pe_utils import PeImage

_IDENT_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*(?:`\d+)?")
_GENERIC_ARITY_RE = re.compile(r"<([^<>]+)>")
_PRIV_IMPL_PREFIX = "<PrivateImplementationDetails>{"

# Unobfuscated trivial method names that add little discrimination.
_TRIVIAL_METHODS = frozenset({
    ".ctor", ".cctor", "ToString", "Equals", "GetHashCode", "Finalize", "Dispose",
})


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def class_generic_arity(name: str) -> int:
    """Count top-level generic type parameters in a dump.cs class name like `gpd<a>`."""
    idx = name.find("<")
    if idx == -1 or not name.endswith(">"):
        return 0
    inner = name[idx + 1:-1]
    depth = 0
    count = 1
    for ch in inner:
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth -= 1
        elif ch == "," and depth == 0:
            count += 1
    return count


def strip_generic_args(name: str) -> str:
    idx = name.find("<")
    return name[:idx] if idx != -1 else name


def split_nested(name: str) -> tuple[str | None, str]:
    """Split `outer.inner` (respecting generic suffix on inner) into `(outer, inner)`."""
    base = strip_generic_args(name)
    if "." not in base:
        return (None, name)
    outer, inner_base = base.rsplit(".", 1)
    suffix = name[len(base):]
    return (outer, inner_base + suffix)


def is_obfuscated_class(cls: ClassDef) -> bool:
    if cls.namespace.startswith(_PRIV_IMPL_PREFIX):
        return False
    if cls.namespace != "":
        return False
    outer, inner = split_nested(cls.name)
    inner_base = strip_generic_args(inner)
    if is_obfuscated_ident(inner_base):
        return True
    if outer is not None and is_obfuscated_ident(outer):
        return True
    return False


def is_backing_field(name: str) -> bool:
    return name.startswith("<") and name.endswith(">k__BackingField")


def class_bucket_key(cls: ClassDef) -> tuple[str, int, bool, str]:
    """Hard structural bucket key that must match between reference and target classes."""
    outer, inner = split_nested(cls.name)
    inner_base = strip_generic_args(inner)
    unobf_inner = "" if is_obfuscated_ident(inner_base) else inner_base
    return (cls.kind, class_generic_arity(cls.name), outer is not None, unobf_inner)


def _lookup_kind_map(dump: DumpIndex) -> dict[str, str]:
    """Map global-namespace obfuscated base class names -> their ClassDef.kind."""
    out: dict[str, str] = {}
    for cls in dump.classes:
        if cls.namespace == "":
            base = strip_generic_args(cls.name)
            if base not in out:
                out[base] = cls.kind
    return out


def canonicalize_type(
    type_str: str,
    *,
    self_base: str,
    base_to_mapped: dict[str, str],
    kind_map: dict[str, str],
    is_target: bool = False,
) -> str:
    """Canonicalize a C# type expression into a version-invariant signature string.

    - Self references -> `SELF`
    - Known mapped obfuscated classes -> `M:<target_base_name>`
    - Unmapped obfuscated classes -> `OBF:<kind>` (preserving any unobfuscated nested suffix)
    - Unobfuscated types -> kept verbatim
    """
    def repl(match: re.Match[str]) -> str:
        tok = match.group(0)
        if tok in ("ref", "out", "in", "void", "bool", "byte", "sbyte", "short", "ushort",
                   "int", "uint", "long", "ulong", "float", "double", "decimal", "char",
                   "string", "object", "nint", "nuint"):
            return tok
        if tok == self_base:
            return "SELF"
        if is_target:
            if tok in base_to_mapped:
                return f"M:{tok}"
        else:
            mapped = base_to_mapped.get(tok)
            if mapped is not None:
                return f"M:{mapped}"

        # Handle dotted nested types like `fpu.AuthUis` or `evk.eve`.
        if "." in tok:
            parts = tok.split(".")
            # Check full dotted name first (e.g., mapped nested class).
            if not is_obfuscated_ident(parts[0]):
                return tok
            out_parts: list[str] = []
            for idx, p in enumerate(parts):
                prefix = ".".join(parts[:idx + 1])
                if prefix == self_base:
                    out_parts = ["SELF"]
                elif is_target and prefix in base_to_mapped:
                    out_parts = [f"M:{prefix}"]
                elif (not is_target) and prefix in base_to_mapped:
                    out_parts = [f"M:{base_to_mapped[prefix]}"]
                elif is_obfuscated_ident(p):
                    k = kind_map.get(prefix, "type")
                    out_parts.append(f"OBF:{k}")
                else:
                    out_parts.append(p)
            return ".".join(out_parts)

        if is_obfuscated_ident(tok):
            # Single-letter generic parameter inside generic class (a, b, c) vs top-level type.
            if len(tok) == 1 and tok not in kind_map:
                return f"TP:{tok}"
            return f"OBF:{kind_map.get(tok, 'type')}"
        return tok

    return _IDENT_TOKEN_RE.sub(repl, type_str)


@dataclass
class ClassMatch:
    ref_key: tuple[str, str]
    tgt_key: tuple[str, str]
    score: float
    margin: float
    method: str


@dataclass
class _ClassFeatures:
    parents: Counter[str]
    consts: Counter[tuple[str, str]]
    fields: Counter[tuple[bool, bool, bool, str]]
    field_offsets: Counter[tuple[bool, int, str]]
    methods: Counter[tuple[bool, str, str, tuple[str, ...]]]
    unobf_methods: Counter[str]
    nested: Counter[tuple[str, str, int]]
    incoming: Counter[tuple[str, str, int]]
    n_fields: int
    n_methods: int
    rel_tdi: float


def _counter_dice(a: Counter, b: Counter) -> tuple[float, float]:
    """Return `(weighted_dice, raw_overlap)` between two Counters."""
    if not a and not b:
        return (1.0, 0.0)
    if not a or not b:
        return (0.0, 0.0)
    inter = 0
    for k, va in a.items():
        vb = b.get(k)
        if vb:
            inter += va if va < vb else vb
    total = sum(a.values()) + sum(b.values())
    return (2.0 * inter / total, float(inter))


def _weighted_counter_dice(a: Counter, b: Counter, specific_fn) -> tuple[float, float]:
    """Dice similarity giving higher weight (3x) to specific (mapped/unobfuscated) items."""
    if not a and not b:
        return (1.0, 0.0)
    if not a or not b:
        return (0.0, 0.0)
    inter = 0.0
    total_a = 0.0
    total_b = 0.0
    for k, va in a.items():
        w = 3.0 if specific_fn(k) else 1.0
        total_a += va * w
        vb = b.get(k)
        if vb:
            inter += (va if va < vb else vb) * w
    for k, vb in b.items():
        w = 3.0 if specific_fn(k) else 1.0
        total_b += vb * w
    return (2.0 * inter / (total_a + total_b), inter)


def _has_specific_type(sig_text: str) -> bool:
    """True when a canonicalized type contains a mapped or unobfuscated domain type."""
    if "M:" in sig_text:
        return True
    for tok in _IDENT_TOKEN_RE.findall(sig_text):
        if tok in ("OBF", "type", "class", "interface", "struct", "enum", "SELF", "TP",
                   "void", "bool", "int", "long", "uint", "ulong", "float", "double",
                   "byte", "sbyte", "short", "ushort", "string", "object", "ref", "out", "in",
                   "List", "Dictionary", "HashSet", "Queue", "Stack", "Action", "Func",
                   "IEnumerable", "IList", "IDictionary", "Task", "UniTask", "CancellationToken"):
            continue
        if len(tok) > 1:
            return True
    return False


def _extract_referenced_obf_bases(type_str: str, kind_map: dict[str, str]) -> set[str]:
    out: set[str] = set()
    for tok in _IDENT_TOKEN_RE.findall(type_str):
        if tok in kind_map and is_obfuscated_ident(tok.split(".")[0]):
            out.add(tok)
        elif "." in tok:
            head = tok.split(".")[0]
            if head in kind_map and is_obfuscated_ident(head):
                out.add(head)
    return out


class ClassMatcher:
    """Iterative relational fixed-point matcher between two IL2CPP DumpIndex instances."""

    def __init__(self, ref_dump: DumpIndex, tgt_dump: DumpIndex) -> None:
        self.ref_dump = ref_dump
        self.tgt_dump = tgt_dump
        self.ref_kinds = _lookup_kind_map(ref_dump)
        self.tgt_kinds = _lookup_kind_map(tgt_dump)
        self.ref_max_tdi = max((c.typedef_index for c in ref_dump.classes), default=1) or 1
        self.tgt_max_tdi = max((c.typedef_index for c in tgt_dump.classes), default=1) or 1

        # Nested children map: outer_base -> list[ClassDef]
        self.ref_nested = self._build_nested_map(ref_dump)
        self.tgt_nested = self._build_nested_map(tgt_dump)

        # Incoming references map: referenced_obf_base -> list[(owner_key, kind, offset)]
        self.ref_incoming = self._build_incoming_map(ref_dump, self.ref_kinds)
        self.tgt_incoming = self._build_incoming_map(tgt_dump, self.tgt_kinds)

        # Bucket target obfuscated classes by structural bucket key.
        self.tgt_buckets: dict[tuple[str, int, bool, str], list[ClassDef]] = {}
        self.tgt_by_base: dict[str, ClassDef] = {}
        # Inverted index: (bucket_key, rare_token) -> list[ClassDef] for zero-cutoff recall.
        self.tgt_inv_index: dict[tuple[tuple[str, int, bool, str], str], list[ClassDef]] = {}
        for cls in tgt_dump.classes:
            if cls.namespace == "":
                self.tgt_by_base.setdefault(strip_generic_args(cls.name), cls)
            if is_obfuscated_class(cls):
                bk = class_bucket_key(cls)
                self.tgt_buckets.setdefault(bk, []).append(cls)
                for tok in self._extract_anchor_tokens(cls):
                    self.tgt_inv_index.setdefault((bk, tok), []).append(cls)

        self.ref_by_base: dict[str, ClassDef] = {}
        for cls in ref_dump.classes:
            if cls.namespace == "":
                self.ref_by_base.setdefault(strip_generic_args(cls.name), cls)

        # Mappings:
        # class_map: ref (ns, name) -> tgt (ns, name)
        # base_map: ref_base (global ns) -> tgt_base (global ns)
        # mapped_tgt_bases: set of tgt_base already mapped
        self.class_map: dict[tuple[str, str], tuple[str, str]] = {}
        self.base_map: dict[str, str] = {}
        self.mapped_tgt_keys: set[tuple[str, str]] = set()
        self.mapped_tgt_bases: set[str] = set()
        self.matches: dict[tuple[str, str], ClassMatch] = {}

        # Pre-seed all unobfuscated classes that exist verbatim in target.
        for cls in ref_dump.classes:
            if cls.namespace.startswith(_PRIV_IMPL_PREFIX):
                continue
            if not is_obfuscated_class(cls):
                tgt = tgt_dump.find_class(cls.namespace, cls.name)
                if tgt is not None:
                    self.class_map[cls.key] = tgt.key
                    self.mapped_tgt_keys.add(tgt.key)
                    self.matches[cls.key] = ClassMatch(cls.key, tgt.key, 1.0, 1.0, "exact_unobf")

        # Pre-seed core obfuscated types directly anchored by unique fields of unobfuscated classes
        # (e.g. GameCompositor.bus -> fnb, Compositor.registry -> Dictionary<Type, gox>).
        self._seed_from_unobfuscated_anchors()

        # Feature cache invalidated whenever base_map grows.
        self._feat_gen = 0
        self._tgt_feat_cache: dict[tuple[tuple[str, str], int], _ClassFeatures] = {}

    @staticmethod
    def _extract_anchor_tokens(cls: ClassDef) -> set[str]:
        """Extract unobfuscated domain tokens (field types, parent types, consts, unobf methods) for inverted lookup."""
        toks: set[str] = set()
        _COMMON = {
            "void", "bool", "byte", "sbyte", "short", "ushort", "int", "uint", "long", "ulong",
            "float", "double", "decimal", "char", "string", "object", "ref", "out", "in",
            "List", "Dictionary", "HashSet", "Queue", "Stack", "Action", "Func", "Tuple",
            "IEnumerable", "IList", "IDictionary", "ICollection", "IDisposable", "IEquatable",
            "Task", "UniTask", "CancellationToken", "CancellationTokenSource", "Type", "Object",
        }
        for p in cls.parents:
            for t in _IDENT_TOKEN_RE.findall(p):
                if t not in _COMMON and not is_obfuscated_ident(t.split(".")[0]):
                    toks.add("P:" + t)
        for f in cls.fields:
            if f.is_const and f.const_value is not None:
                toks.add("C:" + f.const_value)
            else:
                for t in _IDENT_TOKEN_RE.findall(f.type_name):
                    if t not in _COMMON and not is_obfuscated_ident(t.split(".")[0]):
                        toks.add("F:" + t)
        for m in cls.methods:
            if not is_obfuscated_ident(m.name) and m.name not in _TRIVIAL_METHODS:
                toks.add("M:" + m.name)
            for t in _IDENT_TOKEN_RE.findall(m.ret_type):
                if t not in _COMMON and not is_obfuscated_ident(t.split(".")[0]):
                    toks.add("R:" + t)
        return toks

    def _seed_from_unobfuscated_anchors(self) -> None:
        """Seed high-certainty obfuscated types referenced uniquely by unobfuscated classes."""
        votes: dict[tuple[str, str], Counter[tuple[str, str]]] = {}
        for ref_key, tgt_key in list(self.class_map.items()):
            ref_cls = self.ref_dump.find_class(ref_key[0], ref_key[1])
            tgt_cls = self.tgt_dump.find_class(tgt_key[0], tgt_key[1])
            if ref_cls is None or tgt_cls is None:
                continue
            # Match unobfuscated-class fields that share an exact non-static/static offset and single obf type token.
            ref_by_off = {(f.is_static, f.offset): f for f in ref_cls.fields if not f.is_const}
            tgt_by_off = {(f.is_static, f.offset): f for f in tgt_cls.fields if not f.is_const}
            for k, rf in ref_by_off.items():
                tf = tgt_by_off.get(k)
                if tf is None:
                    continue
                r_obf = _extract_referenced_obf_bases(rf.type_name, self.ref_kinds)
                t_obf = _extract_referenced_obf_bases(tf.type_name, self.tgt_kinds)
                if len(r_obf) == 1 and len(t_obf) == 1:
                    rb = next(iter(r_obf))
                    tb = next(iter(t_obf))
                    rc = self.ref_by_base.get(rb)
                    tc = self.tgt_by_base.get(tb)
                    if rc is not None and tc is not None and class_bucket_key(rc) == class_bucket_key(tc):
                        # Verify surrounding type wrapper matches (e.g. `Dictionary<Type, X>` vs `Dictionary<Type, Y>`).
                        if rf.type_name.replace(rb, "@") == tf.type_name.replace(tb, "@"):
                            votes.setdefault(rc.key, Counter())[tc.key] += 1

        # Accept anchor pairs backed by >= 2 independent unobfuscated classes with unanimous or >80% agreement.
        ranked = sorted(
            ((sum(cnt.values()), rk, cnt.most_common(2)) for rk, cnt in votes.items()),
            key=lambda x: x[0],
            reverse=True,
        )
        for total, rk, top in ranked:
            if total < 2 or rk in self.class_map:
                continue
            best_tk, best_n = top[0]
            second_n = top[1][1] if len(top) > 1 else 0
            if best_n >= 2 and best_n >= 3 * max(second_n, 1) and best_tk not in self.mapped_tgt_keys:
                rc = self.ref_dump.find_class(rk[0], rk[1])
                tc = self.tgt_dump.find_class(best_tk[0], best_tk[1])
                if rc is not None and tc is not None:
                    self._record_match(rc, tc, 0.99, 0.5, "unobf_anchor")

    @staticmethod
    def _build_nested_map(dump: DumpIndex) -> dict[str, list[ClassDef]]:
        out: dict[str, list[ClassDef]] = {}
        for cls in dump.classes:
            if cls.namespace == "":
                outer, _ = split_nested(cls.name)
                if outer is not None:
                    out.setdefault(outer, []).append(cls)
        return out

    @staticmethod
    def _build_incoming_map(
        dump: DumpIndex, kind_map: dict[str, str],
    ) -> dict[str, list[tuple[tuple[str, str], str, int]]]:
        out: dict[str, list[tuple[tuple[str, str], str, int]]] = {}
        for cls in dump.classes:
            if cls.namespace.startswith(_PRIV_IMPL_PREFIX):
                continue
            self_base = strip_generic_args(cls.name) if cls.namespace == "" else ""
            for p in cls.parents:
                for ref_b in _extract_referenced_obf_bases(p, kind_map):
                    if ref_b != self_base:
                        out.setdefault(ref_b, []).append((cls.key, "parent", -1))
            for f in cls.fields:
                if f.is_const:
                    continue
                for ref_b in _extract_referenced_obf_bases(f.type_name, kind_map):
                    if ref_b != self_base:
                        out.setdefault(ref_b, []).append((cls.key, "sfield" if f.is_static else "field", f.offset))
        return out

    def _record_match(self, ref_cls: ClassDef, tgt_cls: ClassDef, score: float, margin: float, method: str) -> None:
        self.class_map[ref_cls.key] = tgt_cls.key
        self.mapped_tgt_keys.add(tgt_cls.key)
        if ref_cls.namespace == "" and tgt_cls.namespace == "":
            rb = strip_generic_args(ref_cls.name)
            tb = strip_generic_args(tgt_cls.name)
            self.base_map[rb] = tb
            self.mapped_tgt_bases.add(tb)
        self.matches[ref_cls.key] = ClassMatch(ref_cls.key, tgt_cls.key, score, margin, method)

    def _features(self, cls: ClassDef, *, is_target: bool) -> _ClassFeatures:
        if is_target:
            ck = (cls.key, self._feat_gen)
            cached = self._tgt_feat_cache.get(ck)
            if cached is not None:
                return cached

        self_base = strip_generic_args(cls.name) if cls.namespace == "" else cls.name
        kind_map = self.tgt_kinds if is_target else self.ref_kinds
        base_map = self.mapped_tgt_bases if is_target else self.base_map

        def ct(t: str) -> str:
            return canonicalize_type(
                t,
                self_base=self_base,
                base_to_mapped=base_map,
                kind_map=kind_map,
                is_target=is_target,
            )

        parents: Counter[str] = Counter(ct(p) for p in cls.parents)
        consts: Counter[tuple[str, str]] = Counter()
        fields: Counter[tuple[bool, bool, bool, str]] = Counter()
        field_offsets: Counter[tuple[bool, int, str]] = Counter()
        for f in cls.fields:
            if f.is_const and f.const_value is not None:
                consts[(f.type_name, f.const_value)] += 1
            else:
                ft = ct(f.type_name)
                fields[(f.is_static, f.is_readonly, is_backing_field(f.name), ft)] += 1
                field_offsets[(f.is_static, f.offset, ft)] += 1

        methods: Counter[tuple[bool, str, str, tuple[str, ...]]] = Counter()
        unobf_methods: Counter[str] = Counter()
        for m in cls.methods:
            mname = "OBF" if is_obfuscated_ident(m.name) else m.name
            rt = ct(m.ret_type)
            pt = tuple(ct(p) for p in m.param_types)
            methods[(m.is_static, mname, rt, pt)] += 1
            if mname != "OBF" and mname not in _TRIVIAL_METHODS:
                unobf_methods[mname] += 1

        nested_map = self.tgt_nested if is_target else self.ref_nested
        nested: Counter[tuple[str, str, int]] = Counter()
        for nc in nested_map.get(self_base, ()):
            _, inner = split_nested(nc.name)
            ib = strip_generic_args(inner)
            unobf_i = "OBF" if is_obfuscated_ident(ib) else ib
            nested[(nc.kind, unobf_i, len(nc.fields))] += 1

        inc_map = self.tgt_incoming if is_target else self.ref_incoming
        incoming: Counter[tuple[str, str, int]] = Counter()
        for owner_key, ref_kind, off in inc_map.get(self_base, ()):
            if is_target:
                if owner_key in self.mapped_tgt_keys:
                    incoming[(f"{owner_key[0]}::{owner_key[1]}", ref_kind, off)] += 1
            else:
                mapped_owner = self.class_map.get(owner_key)
                if mapped_owner is not None:
                    incoming[(f"{mapped_owner[0]}::{mapped_owner[1]}", ref_kind, off)] += 1

        max_tdi = self.tgt_max_tdi if is_target else self.ref_max_tdi
        feat = _ClassFeatures(
            parents=parents,
            consts=consts,
            fields=fields,
            field_offsets=field_offsets,
            methods=methods,
            unobf_methods=unobf_methods,
            nested=nested,
            incoming=incoming,
            n_fields=len(cls.fields),
            n_methods=len(cls.methods),
            rel_tdi=cls.typedef_index / max_tdi if cls.typedef_index >= 0 else 0.5,
        )
        if is_target:
            self._tgt_feat_cache[(cls.key, self._feat_gen)] = feat
        return feat

    def score_pair(self, ref_cls: ClassDef, ref_f: _ClassFeatures, tgt_cls: ClassDef) -> float:
        """Compute structural similarity in [0.0, 1.0+] between `ref_cls` and `tgt_cls`."""
        # Hard outer-class check for nested classes when outer is already mapped.
        r_outer, _ = split_nested(ref_cls.name)
        if r_outer is not None and r_outer in self.base_map:
            t_outer, _ = split_nested(tgt_cls.name)
            if t_outer != self.base_map[r_outer]:
                return -1.0

        tgt_f = self._features(tgt_cls, is_target=True)

        num = 0.0
        den = 0.0

        # 1. Parents (weight 3.0 if non-empty)
        if ref_f.parents or tgt_f.parents:
            d, _ = _weighted_counter_dice(ref_f.parents, tgt_f.parents, _has_specific_type)
            num += 3.0 * d
            den += 3.0

        # 2. Const literal values (weight 5.0 if present — ultra-strong anchor)
        if ref_f.consts or tgt_f.consts:
            d, _ = _counter_dice(ref_f.consts, tgt_f.consts)
            num += 5.0 * d
            den += 5.0

        # 3. Field types & static/readonly flags (weight 4.0)
        if ref_f.fields or tgt_f.fields:
            d, _ = _weighted_counter_dice(ref_f.fields, tgt_f.fields, lambda k: _has_specific_type(k[3]))
            num += 4.0 * d
            den += 4.0
            do, _ = _weighted_counter_dice(ref_f.field_offsets, tgt_f.field_offsets, lambda k: _has_specific_type(k[2]))
            num += 1.5 * do
            den += 1.5

        # 4. Method signatures (weight 4.5)
        if ref_f.methods or tgt_f.methods:
            d, _ = _weighted_counter_dice(
                ref_f.methods,
                tgt_f.methods,
                lambda k: k[1] != "OBF" or _has_specific_type(k[2]) or any(_has_specific_type(p) for p in k[3]),
            )
            num += 4.5 * d
            den += 4.5

        # 5. Unobfuscated method names (weight 2.5 if present)
        if ref_f.unobf_methods or tgt_f.unobf_methods:
            d, _ = _counter_dice(ref_f.unobf_methods, tgt_f.unobf_methods)
            num += 2.5 * d
            den += 2.5

        # 6. Incoming references from already-mapped / unobfuscated classes (weight 4.0 if present)
        if ref_f.incoming:
            d, _ = _counter_dice(ref_f.incoming, tgt_f.incoming)
            num += 4.0 * d
            den += 4.0
        elif tgt_f.incoming:
            # Soft penalty if ref has no known incoming refs yet but tgt has many.
            den += 0.5

        # 7. Nested children (weight 1.5 if present)
        if ref_f.nested or tgt_f.nested:
            d, _ = _counter_dice(ref_f.nested, tgt_f.nested)
            num += 1.5 * d
            den += 1.5

        # 8. Size closeness (weight 1.0)
        f_sim = 1.0 - abs(ref_f.n_fields - tgt_f.n_fields) / max(ref_f.n_fields, tgt_f.n_fields, 1)
        m_sim = 1.0 - abs(ref_f.n_methods - tgt_f.n_methods) / max(ref_f.n_methods, tgt_f.n_methods, 1)
        num += 0.5 * f_sim + 0.5 * m_sim
        den += 1.0

        base_score = num / den if den > 0 else 0.0
        # Tiny tie-breaker (max 0.008) for relative TypeDefIndex order.
        tdi_bonus = 0.008 * max(0.0, 1.0 - abs(ref_f.rel_tdi - tgt_f.rel_tdi) * 4.0)
        return base_score + tdi_bonus

    def _expand_closure(self, seed_keys: set[tuple[str, str]]) -> list[ClassDef]:
        """Expand requested obfuscated classes by 1 hop of relational neighbors for fixed-point propagation."""
        closure: set[tuple[str, str]] = set()
        queue: list[tuple[str, str]] = []

        def add_key(k: tuple[str, str]) -> None:
            if k in closure:
                return
            c = self.ref_dump.find_class(k[0], k[1])
            if c is not None and is_obfuscated_class(c):
                closure.add(k)
                queue.append(k)

        for k in seed_keys:
            add_key(k)

        # Expand 1 hop from seeds: parents, field types, outer classes, and direct referrers.
        initial = list(queue)
        for k in initial:
            cls = self.ref_dump.find_class(k[0], k[1])
            if cls is None:
                continue
            outer, _ = split_nested(cls.name)
            if outer is not None and outer in self.ref_by_base:
                add_key(self.ref_by_base[outer].key)
            for p in cls.parents:
                for b in _extract_referenced_obf_bases(p, self.ref_kinds):
                    if b in self.ref_by_base:
                        add_key(self.ref_by_base[b].key)
            for f in cls.fields:
                if f.is_const:
                    continue
                for b in _extract_referenced_obf_bases(f.type_name, self.ref_kinds):
                    if b in self.ref_by_base:
                        add_key(self.ref_by_base[b].key)

        return [self.ref_dump.find_class(k[0], k[1]) for k in sorted(closure) if self.ref_dump.find_class(k[0], k[1])]

    def _select_candidates(self, ref_cls: ClassDef, ref_f: _ClassFeatures) -> list[ClassDef]:
        """Fast candidate shortlist combining inverted-index domain recall + size compatibility."""
        bk = class_bucket_key(ref_cls)
        bucket = self.tgt_buckets.get(bk, [])
        r_outer, _ = split_nested(ref_cls.name)
        req_outer = self.base_map.get(r_outer) if r_outer is not None else None
        cands = [
            c for c in bucket
            if c.key not in self.mapped_tgt_keys
            and (req_outer is None or split_nested(c.name)[0] == req_outer)
        ]
        if len(cands) <= 300:
            return cands

        # 1. Union of inverted-index matches on rare unobfuscated tokens (immune to method/field count drift!).
        seen: dict[tuple[str, str], ClassDef] = {}
        for tok in self._extract_anchor_tokens(ref_cls):
            hits = self.tgt_inv_index.get((bk, tok))
            if hits and len(hits) <= 150:
                for c in hits:
                    if c.key not in self.mapped_tgt_keys and (req_outer is None or split_nested(c.name)[0] == req_outer):
                        seen[c.key] = c

        # 2. Bounded closest-size candidates (keeps recall for token-poor classes without scoring 4000+ unrelated classes).
        nf, nm = ref_f.n_fields, ref_f.n_methods
        ref_has_statics = any(f.is_static and not f.is_const for f in ref_cls.fields)
        max_extra = 120 if seen else 300
        if len(seen) < max_extra:
            scored_size = sorted(
                (
                    (
                        0 if (not ref_has_statics or any(f.is_static and not f.is_const for f in c.fields)) else 50,
                        abs(len(c.fields) - nf) * 3 + abs(len(c.methods) - nm),
                        idx,
                        c,
                    )
                    for idx, c in enumerate(cands)
                    if c.key not in seen
                ),
                key=lambda t: (t[0], t[1]),
            )
            for _, _, _, c in scored_size[:max_extra]:
                seen[c.key] = c

        return list(seen.values()) if seen else cands

    def solve(self, requested_keys: set[tuple[str, str]], verbose: bool = False) -> dict[tuple[str, str], ClassMatch]:
        """Run iterative fixed-point matching for `requested_keys` (and their relational neighborhood)."""
        work_classes = self._expand_closure(requested_keys)

        # Staged acceptance schedules: strict high-confidence rounds first, then relax.
        stages = [
            (0.92, 0.08, "fixed_point_strict"),
            (0.84, 0.05, "fixed_point_high"),
            (0.74, 0.03, "fixed_point_med"),
            (0.60, 0.01, "fixed_point_relaxed"),
        ]

        for min_score, min_margin, tag in stages:
            for round_idx in range(6):
                proposals: list[tuple[float, float, ClassDef, ClassDef]] = []
                for ref_cls in work_classes:
                    if ref_cls.key in self.class_map:
                        continue
                    ref_f = self._features(ref_cls, is_target=False)
                    cands = self._select_candidates(ref_cls, ref_f)
                    if not cands:
                        continue
                    best_s = -1.0
                    second_s = -1.0
                    best_c: ClassDef | None = None
                    for tc in cands:
                        s = self.score_pair(ref_cls, ref_f, tc)
                        if s > best_s:
                            second_s = best_s
                            best_s = s
                            best_c = tc
                        elif s > second_s:
                            second_s = s
                    if best_c is None:
                        continue
                    margin = best_s - max(second_s, 0.0)
                    if best_s >= min_score and (len(cands) == 1 or margin >= min_margin):
                        proposals.append((margin, best_s, ref_cls, best_c))

                if not proposals:
                    break

                # Greedy 1-to-1 conflict resolution: highest margin + score wins.
                proposals.sort(key=lambda t: (t[0] * 0.5 + t[1], t[1]), reverse=True)
                accepted = 0
                for margin, score, ref_cls, tgt_cls in proposals:
                    if ref_cls.key in self.class_map or tgt_cls.key in self.mapped_tgt_keys:
                        continue
                    self._record_match(ref_cls, tgt_cls, score, margin, tag)
                    accepted += 1

                if accepted == 0:
                    break
                self._feat_gen += 1
                self._tgt_feat_cache.clear()
                if verbose:
                    req_done = sum(1 for k in requested_keys if k in self.class_map)
                    print(f"  [{tag} r{round_idx}] +{accepted} matched (requested {req_done}/{len(requested_keys)})")

        # Final best-effort assignment for any still-unmatched requested classes.
        remaining = [
            self.ref_dump.find_class(k[0], k[1])
            for k in sorted(requested_keys)
            if k not in self.class_map and self.ref_dump.find_class(k[0], k[1]) is not None
        ]
        if remaining:
            proposals = []
            for ref_cls in remaining:
                ref_f = self._features(ref_cls, is_target=False)
                cands = self._select_candidates(ref_cls, ref_f)
                scored = [(self.score_pair(ref_cls, ref_f, tc), tc) for tc in cands]
                scored.sort(key=lambda t: t[0], reverse=True)
                if scored and scored[0][0] > 0.0:
                    best_s, best_c = scored[0]
                    second_s = scored[1][0] if len(scored) > 1 else 0.0
                    proposals.append((best_s - max(second_s, 0.0), best_s, ref_cls, best_c))
            proposals.sort(key=lambda t: (t[1], t[0]), reverse=True)
            for margin, score, ref_cls, tgt_cls in proposals:
                if ref_cls.key in self.class_map or tgt_cls.key in self.mapped_tgt_keys:
                    continue
                self._record_match(ref_cls, tgt_cls, score, margin, "fallback_best")

        return {k: self.matches[k] for k in requested_keys if k in self.matches}


def _code_fingerprint(pe: PeImage, rva: int, dump: DumpIndex, base_map: dict[str, str], is_target: bool) -> Counter:
    """Normalized x64 instruction + small-offset + resolved-callee fingerprint for a method."""
    insns = pe.disasm_function(rva, max_bytes=0x8000)
    fp: Counter = Counter()
    prev_mn = ""
    for ins in insns:
        mn = ins.mnemonic
        fp[("mn", mn)] += 1
        if prev_mn:
            fp[("bg", prev_mn, mn)] += 1
        prev_mn = mn

        # Record small struct field offsets (non-RIP memory displacements in [0x10..0x400]).
        for op in ins.operands:
            if op.type == 3:  # X86_OP_MEM
                if op.mem.base != 41 and 0x10 <= op.mem.disp <= 0x400:  # not RIP
                    fp[("off", mn, op.mem.disp)] += 1
        # Record direct call targets when they resolve to an unobfuscated or mapped class.
        if mn == "call" and ins.operands and ins.operands[0].type == 2:  # X86_OP_IMM
            target_rva = ins.operands[0].imm
            entries = dump.methods_starting_at_rva(target_rva)
            if entries:
                _, callee_m, _ = entries[0]
                c_ns, c_name = callee_m.class_key
                if c_ns and not c_ns.startswith(_PRIV_IMPL_PREFIX):
                    mname = callee_m.name if not is_obfuscated_ident(callee_m.name) else "OBF"
                    fp[("call", c_ns, c_name, mname)] += 3
                elif c_ns == "":
                    cb = strip_generic_args(c_name)
                    if is_target and cb in base_map:
                        fp[("call_m", cb)] += 2
                    elif (not is_target) and cb in base_map:
                        fp[("call_m", base_map[cb])] += 2
    return fp


def match_field(
    ref_cls: ClassDef,
    ref_field: FieldDef,
    tgt_cls: ClassDef,
    matcher: ClassMatcher,
) -> FieldDef:
    """Match a single field inside an already-matched `(ref_cls, tgt_cls)` pair."""
    if not is_obfuscated_ident(ref_field.name):
        for tf in tgt_cls.fields:
            if tf.name == ref_field.name:
                return tf

    r_self = strip_generic_args(ref_cls.name) if ref_cls.namespace == "" else ref_cls.name
    t_self = strip_generic_args(tgt_cls.name) if tgt_cls.namespace == "" else tgt_cls.name

    def r_ct(t: str) -> str:
        return canonicalize_type(t, self_base=r_self, base_to_mapped=matcher.base_map, kind_map=matcher.ref_kinds, is_target=False)

    def t_ct(t: str) -> str:
        return canonicalize_type(t, self_base=t_self, base_to_mapped=matcher.mapped_tgt_bases, kind_map=matcher.tgt_kinds, is_target=True)

    ref_sig = (ref_field.is_static, ref_field.is_const, r_ct(ref_field.type_name))
    ref_backing = is_backing_field(ref_field.name)

    # Compute ref ordinal among fields sharing the same canonical signature.
    ref_same = [f for f in ref_cls.fields if (f.is_static, f.is_const, r_ct(f.type_name)) == ref_sig]
    ref_ord = ref_same.index(ref_field)

    tgt_same = [f for f in tgt_cls.fields if (f.is_static, f.is_const, t_ct(f.type_name)) == ref_sig]
    if not tgt_same:
        # Relax: match static/const only, pick closest offset.
        tgt_same = [f for f in tgt_cls.fields if f.is_static == ref_field.is_static and f.is_const == ref_field.is_const]
    if not tgt_same:
        raise RuntimeError(f"No candidate field in {tgt_cls.full_name} for {ref_cls.full_name}.{ref_field.name}")
    if len(tgt_same) == 1:
        return tgt_same[0]

    def field_score(idx_and_f: tuple[int, FieldDef]) -> tuple[float, ...]:
        ord_i, tf = idx_and_f
        backing_eq = 1.0 if is_backing_field(tf.name) == ref_backing else 0.0
        ro_eq = 1.0 if tf.is_readonly == ref_field.is_readonly else 0.0
        attrs_eq = 1.0 if tf.attrs == ref_field.attrs else 0.0
        exact_off = 1.0 if tf.offset == ref_field.offset else 0.0
        ord_eq = 1.0 if ord_i == ref_ord else 0.0
        off_dist = -abs(tf.offset - ref_field.offset)
        ord_dist = -abs(ord_i - ref_ord)
        return (backing_eq, exact_off + ord_eq, ro_eq + attrs_eq, ord_dist, off_dist)

    return max(enumerate(tgt_same), key=field_score)[1]


def _find_concrete_impl_rva(
    iface_cls: ClassDef,
    iface_method: MethodDef,
    dump: DumpIndex,
) -> int | None:
    """For an interface method (rva == -1), find a concrete class implementing it to get an RVA."""
    iface_base = strip_generic_args(iface_cls.name)
    for cls in dump.classes:
        if cls.kind != "class":
            continue
        if any(strip_generic_args(p) == iface_base for p in cls.parents):
            for m in cls.methods:
                if (m.name == iface_method.name
                        and m.is_static == iface_method.is_static
                        and m.arity == iface_method.arity
                        and m.rva > 0):
                    return m.rva
    return None


def match_method(
    ref_cls: ClassDef,
    ref_method: MethodDef,
    tgt_cls: ClassDef,
    matcher: ClassMatcher,
    *,
    ref_pe: PeImage | None = None,
    tgt_pe: PeImage | None = None,
) -> MethodDef:
    """Match a single method inside an already-matched `(ref_cls, tgt_cls)` pair."""
    r_self = strip_generic_args(ref_cls.name) if ref_cls.namespace == "" else ref_cls.name
    t_self = strip_generic_args(tgt_cls.name) if tgt_cls.namespace == "" else tgt_cls.name

    def r_ct(t: str) -> str:
        return canonicalize_type(t, self_base=r_self, base_to_mapped=matcher.base_map, kind_map=matcher.ref_kinds, is_target=False)

    def t_ct(t: str) -> str:
        return canonicalize_type(t, self_base=t_self, base_to_mapped=matcher.mapped_tgt_bases, kind_map=matcher.tgt_kinds, is_target=True)

    ref_unobf = not is_obfuscated_ident(ref_method.name)
    ref_sig = (ref_method.is_static, r_ct(ref_method.ret_type), tuple(r_ct(p) for p in ref_method.param_types))

    def tgt_sig(m: MethodDef) -> tuple[bool, str, tuple[str, ...]]:
        return (m.is_static, t_ct(m.ret_type), tuple(t_ct(p) for p in m.param_types))

    if ref_unobf:
        cands = [m for m in tgt_cls.methods if m.name == ref_method.name and m.arity == ref_method.arity and m.is_static == ref_method.is_static]
        exact_sig = [m for m in cands if tgt_sig(m) == ref_sig]
        if exact_sig:
            cands = exact_sig
    else:
        cands = [m for m in tgt_cls.methods if tgt_sig(m) == ref_sig and is_obfuscated_ident(m.name)]
        if not cands:
            cands = [m for m in tgt_cls.methods if tgt_sig(m) == ref_sig]
        if not cands:
            cands = [m for m in tgt_cls.methods if m.is_static == ref_method.is_static and m.arity == ref_method.arity]

    if not cands:
        raise RuntimeError(f"No candidate method in {tgt_cls.full_name} for {ref_cls.full_name}.{ref_method.name}")
    if len(cands) == 1:
        return cands[0]

    # Disambiguate multiple same-signature methods.
    ref_same = [
        m for m in ref_cls.methods
        if (m.is_static, r_ct(m.ret_type), tuple(r_ct(p) for p in m.param_types)) == ref_sig
        and (not is_obfuscated_ident(m.name) if ref_unobf else is_obfuscated_ident(m.name))
    ]
    ref_ord = ref_same.index(ref_method) if ref_method in ref_same else 0
    ref_rel_idx = ref_method.index / max(len(ref_cls.methods), 1)

    # Optional x64 code fingerprinting when both PE binaries are provided.
    ref_fp: Counter | None = None
    if ref_pe is not None and tgt_pe is not None:
        r_rva = ref_method.rva if ref_method.rva > 0 else _find_concrete_impl_rva(ref_cls, ref_method, matcher.ref_dump)
        if r_rva is not None and r_rva > 0:
            ref_fp = _code_fingerprint(ref_pe, r_rva, matcher.ref_dump, matcher.base_map, is_target=False)

    def method_score(idx_and_m: tuple[int, MethodDef]) -> tuple[float, ...]:
        ord_i, tm = idx_and_m
        code_sim = 0.0
        if ref_fp is not None and tgt_pe is not None:
            t_rva = tm.rva if tm.rva > 0 else _find_concrete_impl_rva(tgt_cls, tm, matcher.tgt_dump)
            if t_rva is not None and t_rva > 0:
                tfp = _code_fingerprint(tgt_pe, t_rva, matcher.tgt_dump, matcher.mapped_tgt_bases, is_target=True)
                code_sim, _ = _counter_dice(ref_fp, tfp)
        slot_eq = 1.0 if (ref_method.slot is not None and tm.slot == ref_method.slot) else 0.0
        ord_sim = 1.0 - abs(ord_i - ref_ord) / max(len(cands), 1)
        rel_sim = 1.0 - abs((tm.index / max(len(tgt_cls.methods), 1)) - ref_rel_idx)
        # When code fingerprinting is active, code_sim dominates strongly!
        if ref_fp is not None:
            return (code_sim * 3.0 + slot_eq * 0.5 + ord_sim * 0.3 + rel_sim * 0.1, code_sim, slot_eq, ord_sim)
        return (slot_eq * 2.0 + ord_sim * 1.5 + rel_sim * 0.5, slot_eq, ord_sim, rel_sim)

    return max(enumerate(cands), key=method_score)[1]


def resolve_primary_ui_tag(
    tgt_dump: DumpIndex,
    tgt_pe: PeImage | None,
) -> tuple[str, str, str | None]:
    """Locate `Session_PrimaryUiTagNamespace`, `Class`, and `Method` on the target build.

    Uses the unobfuscated anchor `LoadingScreenUI.CreateFromExistingInHierarchy` calling
    `UnityEngine.GameObject.FindWithTag(PrimaryUiTag())` when `tgt_pe` is provided.
    """
    if tgt_pe is not None:
        ls_cls = tgt_dump.find_class("Core.UILogic.LoadingScreen", "LoadingScreenUI")
        go_cls = tgt_dump.find_class("UnityEngine", "GameObject")
        if ls_cls is not None and go_cls is not None:
            create_m = next((m for m in ls_cls.methods if m.name == "CreateFromExistingInHierarchy" and m.rva > 0), None)
            fwt_m = next((m for m in go_cls.methods if m.name == "FindWithTag" and m.rva > 0), None)
            if create_m is not None and fwt_m is not None:
                insns = tgt_pe.disasm_function(create_m.rva)
                prev_call_rva: int | None = None
                for ins in insns:
                    if ins.mnemonic == "call" and ins.operands and ins.operands[0].type == 2:
                        callee = ins.operands[0].imm
                        if callee == fwt_m.rva and prev_call_rva is not None:
                            entries = tgt_dump.methods_starting_at_rva(prev_call_rva)
                            for _, mdef, _ in entries:
                                if mdef.class_key[0].startswith(_PRIV_IMPL_PREFIX):
                                    return (mdef.class_key[0], mdef.class_key[1], mdef.name)
                            if entries:
                                mdef = entries[0][1]
                                return (mdef.class_key[0], mdef.class_key[1], mdef.name)
                        prev_call_rva = callee

    # Dump-only fallback: find the `<PrivateImplementationDetails>{...}` string-table class.
    best_cls: ClassDef | None = None
    for cls in tgt_dump.classes:
        if cls.namespace.startswith(_PRIV_IMPL_PREFIX) and len(cls.methods) > 100:
            if best_cls is None or len(cls.methods) > len(best_cls.methods):
                best_cls = cls
    if best_cls is not None:
        return (best_cls.namespace, best_cls.name, None)
    raise RuntimeError("Could not locate <PrivateImplementationDetails> PrimaryUiTag class in target dump")


def _discover_ref_ownership(
    ref_symbols: dict,
    ref_dump: DumpIndex,
) -> tuple[
    dict[str, ClassDef],
    dict[str, tuple[ClassDef, FieldDef]],
    dict[str, tuple[ClassDef, MethodDef]],
    dict[str, list[tuple[ClassDef, FieldDef]]],
]:
    """Automatically infer the exact owner ClassDef for every symbol/array entry in `ref_symbols`."""
    syms: dict[str, str] = ref_symbols["symbols"]

    field_index: dict[str, list[tuple[ClassDef, FieldDef]]] = {}
    method_index: dict[str, list[tuple[ClassDef, MethodDef]]] = {}
    for cls in ref_dump.classes:
        if cls.namespace.startswith(_PRIV_IMPL_PREFIX):
            continue
        for f in cls.fields:
            field_index.setdefault(f.name, []).append((cls, f))
        for m in cls.methods:
            method_index.setdefault(m.name, []).append((cls, m))

    class_entries: dict[str, ClassDef] = {}
    field_entries: dict[str, tuple[ClassDef, FieldDef]] = {}
    method_entries: dict[str, tuple[ClassDef, MethodDef]] = {}

    # 1. Classes
    for k, v in syms.items():
        if k in ("Session_PrimaryUiTagNamespace", "Session_PrimaryUiTagClass", "Session_PrimaryUiTagMethod"):
            continue
        if k.endswith("Class"):
            c = ref_dump.find_class("", v)
            if c is None:
                cands = ref_dump.by_name.get(v, [])
                c = cands[0] if cands else None
            if c is None:
                raise RuntimeError(f"Reference class symbol {k}={v!r} not found in reference dump")
            class_entries[k] = c

    # Build prefix -> class helper to break any rare ambiguity for methods/fields.
    known_classes_by_name = {c.name: c for c in class_entries.values()}

    # 2. Fields
    for k, v in syms.items():
        if not k.endswith("Field"):
            continue
        owners = field_index.get(v, [])
        if not owners:
            raise RuntimeError(f"Reference field symbol {k}={v!r} not found in reference dump")
        if len(owners) == 1:
            field_entries[k] = owners[0]
        else:
            # Prefer a class already declared in `symbols`.
            in_known = [pair for pair in owners if pair[0].name in known_classes_by_name]
            field_entries[k] = in_known[0] if len(in_known) == 1 else owners[0]

    # 3. Methods
    # Explicit sibling-prefix hints for interface/concrete pairs (strictly derived from symbol key names, never obfuscated names).
    _METHOD_OWNER_KEY: dict[str, str] = {
        "Bus_ResumeMethod": "Bus_Class",
        "World_MapRendererApplyGlobalsMethod": "World_MapRendererClass",
        "Entities_FactoryInitMethod": "Entities_FactoryClass",
        "Entities_SolversInitMethod": "Entities_SolversClass",
        "Entities_LookCacheMethod": "Entities_LookServiceClass",
        "Entities_LookResolveMethod": "Entities_LookServiceClass",
        "Entities_PopulationMethod": "Entities_PopulationClass",
        "Entities_PlayerIdMethod": "Entities_PlayerClass",
        "Entities_PlayerLookMethod": "Entities_PlayerClass",
        "Entities_PopulationInfosMethod": "Entities_PopulationContextClass",
        "Entities_PopulationActorsMethod": "Entities_PopulationContextClass",
        "Entities_PopulationInfoByIdMethod": "Entities_PopulationInfosClass",
        "Entities_PopulationActorByIdMethod": "Entities_PopulationActorsClass",
        "Audio_ApplyVolumesMethod": "Audio_ServiceClass",
        "Audio_ApplyPlaylistMethod": "Audio_ServiceClass",
    }
    for k, v in syms.items():
        if not k.endswith("Method") or k == "Session_PrimaryUiTagMethod":
            continue
        if k in _METHOD_OWNER_KEY and _METHOD_OWNER_KEY[k] in class_entries:
            owner_cls = class_entries[_METHOD_OWNER_KEY[k]]
            m = next((m for m in owner_cls.methods if m.name == v), None)
            if m is None:
                raise RuntimeError(f"Method {v!r} not found on {owner_cls.full_name} for {k}")
            method_entries[k] = (owner_cls, m)
            continue
        owners = method_index.get(v, [])
        if not owners:
            raise RuntimeError(f"Reference method symbol {k}={v!r} not found in reference dump")
        if len(owners) == 1:
            method_entries[k] = owners[0]
        else:
            in_known = [pair for pair in owners if pair[0].name in known_classes_by_name]
            method_entries[k] = in_known[0] if len(in_known) == 1 else owners[0]

    # 4. Arrays
    array_entries: dict[str, list[tuple[ClassDef, FieldDef]]] = {}
    for ak, arr in ref_symbols["arrays"].items():
        items: list[tuple[ClassDef, FieldDef]] = []
        for v in arr:
            owners = field_index.get(v, [])
            if not owners:
                raise RuntimeError(f"Reference array field {ak}:{v!r} not found in reference dump")
            items.append(owners[0])
        array_entries[ak] = items

    return (class_entries, field_entries, method_entries, array_entries)


def verify_migrated_symbols(migrated: dict, tgt_dump: DumpIndex) -> list[str]:
    """Validate structural runtime invariants expected by Shared-Engine C++ code."""
    errors: list[str] = []
    syms = migrated["symbols"]
    arrs = migrated["arrays"]

    # Check static layer fields layout (core_il2cpp.cpp asserts offsets 0x00..0x48 + 0x50).
    layer_svc = tgt_dump.find_class("", syms["Ui_LayerServiceClass"])
    if layer_svc is None:
        errors.append(f"Ui_LayerServiceClass {syms['Ui_LayerServiceClass']!r} missing in target dump")
    else:
        bus_f = next((f for f in layer_svc.fields if f.name == syms["Ui_LayerServiceBusField"]), None)
        if bus_f is None or bus_f.offset != 0x18:
            errors.append(f"Ui_LayerServiceBusField expected offset 0x18, got {bus_f}")
        for idx, fn in enumerate(arrs["Ui_LayerStaticFields"]):
            lf = next((f for f in layer_svc.fields if f.name == fn and f.is_static), None)
            if lf is None or lf.offset != idx * 8:
                errors.append(f"Ui_LayerStaticFields[{idx}]={fn!r} expected static offset 0x{idx*8:x}, got {lf}")
        list_f = next((f for f in layer_svc.fields if f.name == syms["Ui_LayerListField"] and f.is_static), None)
        if list_f is None or list_f.offset != 0x50:
            errors.append(f"Ui_LayerListField={syms['Ui_LayerListField']!r} expected static offset 0x50, got {list_f}")

    layer_cls = tgt_dump.find_class("Core.Services.UI.Common", "Layer")
    if layer_cls is not None:
        ord_f = next((f for f in layer_cls.fields if f.name == syms["Ui_LayerOrderField"]), None)
        if ord_f is None or ord_f.offset != 0x10:
            errors.append(f"Ui_LayerOrderField expected offset 0x10, got {ord_f}")

    # Check all staticIsolation classes exist.
    for entry in migrated["staticIsolation"]:
        if tgt_dump.find_class(entry["namespace"], entry["name"]) is None:
            errors.append(f"staticIsolation class {entry['namespace']}.{entry['name']} missing in target dump")

    # Check all zoneRenderers exist with their mapField.
    for zr in migrated["zoneRenderers"]:
        c = tgt_dump.find_class("", zr["class"])
        if c is None or not any(f.name == zr["mapField"] for f in c.fields):
            errors.append(f"zoneRenderer {zr['class']}.{zr['mapField']} missing in target dump")

    return errors


def migrate_symbols(
    ref_symbols: dict,
    ref_dump: DumpIndex,
    tgt_dump: DumpIndex,
    *,
    target_version: str,
    target_metadata_sha256: str = "",
    ref_pe: PeImage | None = None,
    tgt_pe: PeImage | None = None,
    extra_class_keys: set[tuple[str, str]] | None = None,
    verbose: bool = False,
) -> tuple[dict, ClassMatcher, dict]:
    """Migrate a full `symbols-<version>.json` catalog to `tgt_dump`.

    Returns `(migrated_json, matcher, report_dict)`.
    """
    class_entries, field_entries, method_entries, array_entries = _discover_ref_ownership(ref_symbols, ref_dump)

    # Collect every class key that must be matched.
    requested_keys: set[tuple[str, str]] = set()
    for c in class_entries.values():
        requested_keys.add(c.key)
    for c, _ in field_entries.values():
        requested_keys.add(c.key)
    for c, _ in method_entries.values():
        requested_keys.add(c.key)
    for items in array_entries.values():
        for c, _ in items:
            requested_keys.add(c.key)
    for zr in ref_symbols["zoneRenderers"]:
        c = ref_dump.find_class("", zr["class"])
        if c is not None:
            requested_keys.add(c.key)
    for si in ref_symbols["staticIsolation"]:
        c = ref_dump.find_class(si["namespace"], si["name"])
        if c is not None:
            requested_keys.add(c.key)
    if extra_class_keys:
        requested_keys.update(extra_class_keys)

    matcher = ClassMatcher(ref_dump, tgt_dump)
    matches = matcher.solve(requested_keys, verbose=verbose)

    missing_classes = sorted(k for k in requested_keys if k not in matcher.class_map)
    if missing_classes:
        raise RuntimeError(f"Unmatched reference classes ({len(missing_classes)}): {missing_classes[:10]}")

    def tgt_class(ref_cls: ClassDef) -> ClassDef:
        tk = matcher.class_map[ref_cls.key]
        tc = tgt_dump.find_class(tk[0], tk[1])
        if tc is None:
            raise RuntimeError(f"Mapped target class {tk} not found")
        return tc

    # Build migrated `symbols` preserving exact key ordering.
    new_symbols: dict[str, str] = {}
    tag_ns, tag_cls, tag_method = resolve_primary_ui_tag(tgt_dump, tgt_pe)
    for k, old_v in ref_symbols["symbols"].items():
        if k == "Session_PrimaryUiTagNamespace":
            new_symbols[k] = tag_ns
        elif k == "Session_PrimaryUiTagClass":
            new_symbols[k] = tag_cls
        elif k == "Session_PrimaryUiTagMethod":
            if tag_method is not None:
                new_symbols[k] = tag_method
            elif tgt_dump.find_class(tag_ns, tag_cls) and any(
                m.name == old_v for m in tgt_dump.find_class(tag_ns, tag_cls).methods
            ):
                new_symbols[k] = old_v
            else:
                new_symbols[k] = "__REQUIRES_GAMEASSEMBLY_DLL__"
        elif k in class_entries:
            new_symbols[k] = tgt_class(class_entries[k]).name
        elif k in field_entries:
            rc, rf = field_entries[k]
            tf = match_field(rc, rf, tgt_class(rc), matcher)
            new_symbols[k] = tf.name
        elif k in method_entries:
            rc, rm = method_entries[k]
            tm = match_method(rc, rm, tgt_class(rc), matcher, ref_pe=ref_pe, tgt_pe=tgt_pe)
            new_symbols[k] = tm.name
        else:
            new_symbols[k] = old_v

    # Build migrated `arrays`.
    new_arrays: dict[str, list[str]] = {}
    for ak, items in array_entries.items():
        new_arrays[ak] = [match_field(rc, rf, tgt_class(rc), matcher).name for rc, rf in items]

    # Build migrated `zoneRenderers`.
    new_zone_renderers: list[dict[str, str]] = []
    for zr in ref_symbols["zoneRenderers"]:
        rc = ref_dump.find_class("", zr["class"])
        assert rc is not None
        rf = next(f for f in rc.fields if f.name == zr["mapField"])
        tc = tgt_class(rc)
        tf = match_field(rc, rf, tc, matcher)
        new_zone_renderers.append({"class": tc.name, "mapField": tf.name})

    # Build migrated `staticIsolation`.
    new_static_isolation: list[dict[str, str]] = []
    for si in ref_symbols["staticIsolation"]:
        rc = ref_dump.find_class(si["namespace"], si["name"])
        if rc is None:
            new_static_isolation.append(dict(si))
            continue
        tc = tgt_class(rc)
        new_static_isolation.append({"namespace": tc.namespace, "name": tc.name, "mode": si["mode"]})

    migrated = {
        "version": target_version,
        "description": ref_symbols.get("description", ""),
        "symbols": new_symbols,
        "arrays": new_arrays,
        "zoneRenderers": new_zone_renderers,
        "staticIsolation": new_static_isolation,
        "metadata_sha256": target_metadata_sha256 or ref_symbols.get("metadata_sha256", ""),
    }

    inv_errors = verify_migrated_symbols(migrated, tgt_dump)
    low_conf = [
        (m.ref_key, m.tgt_key, round(m.score, 4), round(m.margin, 4), m.method)
        for m in matches.values()
        if m.method != "exact_unobf" and (m.score < 0.85 or m.margin < 0.03)
    ]
    low_conf.sort(key=lambda t: (t[2], t[3]))
    report = {
        "requested_classes": len(requested_keys),
        "matched_classes": len(matches),
        "invariant_errors": inv_errors,
        "low_confidence": low_conf,
        "primary_ui_tag_resolved": tag_method is not None,
    }
    return (migrated, matcher, report)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Migrate Shared-Engine symbols-<version>.json to a new Dofus dump.cs")
    parser.add_argument("--ref-symbols", required=True, type=Path)
    parser.add_argument("--ref-dump", required=True, type=Path)
    parser.add_argument("--target-dump", required=True, type=Path)
    parser.add_argument("--target-version", required=True)
    parser.add_argument("--ref-assembly", type=Path, default=None)
    parser.add_argument("--target-assembly", type=Path, default=None)
    parser.add_argument("--target-metadata", type=Path, default=None)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    ref_symbols = json.loads(args.ref_symbols.read_text(encoding="utf-8"))
    ref_dump = parse_dump_cs(args.ref_dump)
    tgt_dump = parse_dump_cs(args.target_dump)
    ref_pe = PeImage(args.ref_assembly) if args.ref_assembly else None
    tgt_pe = PeImage(args.target_assembly) if args.target_assembly else None
    meta_sha = sha256_file(args.target_metadata) if args.target_metadata else ""

    migrated, _, report = migrate_symbols(
        ref_symbols,
        ref_dump,
        tgt_dump,
        target_version=args.target_version,
        target_metadata_sha256=meta_sha,
        ref_pe=ref_pe,
        tgt_pe=tgt_pe,
        verbose=args.verbose,
    )

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(migrated, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {args.out}: classes={report['matched_classes']}/{report['requested_classes']}, "
          f"invariant_errors={len(report['invariant_errors'])}, low_confidence={len(report['low_confidence'])}")
    if report["invariant_errors"]:
        for err in report["invariant_errors"]:
            print(f"  INVARIANT ERROR: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
