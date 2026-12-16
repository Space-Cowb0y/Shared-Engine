"""Fast, zero-dependency parser for Il2CppDumper dump.cs files.

Produces a structured `DumpIndex` with classes, fields, methods, generic instantiations,
and a binary-searchable RVA table for mapping any x64 RVA back to its enclosing IL2CPP method.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field
from pathlib import Path
import re


_CLASS_RE = re.compile(
    r"^(?:public|internal|private|protected)?\s*"
    r"(?:(?:sealed|abstract|static|new|readonly)\s+)*"
    r"(class|interface|struct|enum)\s+"
    r"([^\s:{]+)"
    r"(?:\s*:\s*([^\n/{]+))?"
)
_FIELD_RE = re.compile(
    r"^\t(public|private|protected|internal)\s+"
    r"((?:(?:static|readonly|const|volatile|new)\s+)*)"
    r"(.+?)\s+([^\s;=]+)(?:\s*=\s*([^;]+))?;\s*(?://\s*0x([0-9A-Fa-f]+))?"
)
_METHOD_RVA_RE = re.compile(
    r"^\t//\s*RVA:\s*(-1|0x[0-9A-Fa-f]+)\s+Offset:\s*(-1|0x[0-9A-Fa-f]+)"
    r"(?:\s+VA:\s*0x[0-9A-Fa-f]+)?(?:\s+Slot:\s*(\d+))?"
)
_METHOD_SIG_RE = re.compile(
    r"^\t(public|private|protected|internal)\s+"
    r"((?:(?:static|virtual|override|abstract|sealed|extern|unsafe|new|async)\s+)*)"
    r"(.+?)\s+([^\s(]+(?:<[^>()]+>)?)\(([^)]*)\)\s*(?:\{|;)"
)
_GENERIC_INST_RVA_RE = re.compile(r"^\t\|-RVA:\s*0x([0-9A-Fa-f]+)")
_GENERIC_INST_NAME_RE = re.compile(r"^\t\|-(.+)$")


def is_obfuscated_ident(name: str) -> bool:
    """Heuristic: Dofus obfuscator generates 1-4 lowercase ASCII identifiers (plus nested forms)."""
    if not name:
        return False
    # Handle compiler-generated backing fields like `<cimj>k__BackingField`.
    if name.startswith("<") and name.endswith(">k__BackingField"):
        inner = name[1:-16]
        return is_obfuscated_ident(inner)
    # Strip generic arity suffix (`1, `2) and array brackets.
    base = name.split("`", 1)[0].rstrip("[]&*")
    if "." in base:
        parts = base.split(".")
        return all(1 <= len(p) <= 4 and p.isascii() and p.islower() and p.isalpha() for p in parts)
    return 1 <= len(base) <= 4 and base.isascii() and base.islower() and base.isalpha()


def split_top_level(text: str, sep: str = ",") -> list[str]:
    """Split comma-separated generic arguments or parameter lists respecting <...> nesting."""
    if not text.strip():
        return []
    parts: list[str] = []
    depth = 0
    start = 0
    for i, ch in enumerate(text):
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth -= 1
        elif ch == sep and depth == 0:
            parts.append(text[start:i].strip())
            start = i + 1
    tail = text[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def parse_param_types(params_str: str) -> tuple[str, ...]:
    if not params_str.strip():
        return ()
    out: list[str] = []
    for raw in split_top_level(params_str):
        # Strip default value `= ...`
        no_def = raw.split("=", 1)[0].strip()
        # Strip leading attributes `[In]`, `[Out]`
        while no_def.startswith("["):
            end_b = no_def.find("]")
            if end_b == -1:
                break
            no_def = no_def[end_b + 1:].strip()
        # Keep ref/out/in modifier as part of the signature, drop parameter name (last token).
        tokens = no_def.rsplit(" ", 1)
        out.append(tokens[0].strip() if len(tokens) == 2 else no_def)
    return tuple(out)


@dataclass(frozen=True)
class FieldDef:
    name: str
    type_name: str
    offset: int  # -1 for compile-time const fields without runtime offset
    is_static: bool
    is_readonly: bool
    is_const: bool
    attrs: tuple[str, ...]
    index: int
    const_value: str | None = None


@dataclass(frozen=True)
class MethodDef:
    name: str
    ret_type: str
    param_types: tuple[str, ...]
    is_static: bool
    rva: int  # -1 if abstract / generic template without direct RVA
    slot: int | None
    attrs: tuple[str, ...]
    generic_insts: tuple[tuple[int, str], ...]
    index: int
    class_key: tuple[str, str]  # (namespace, class_name)

    @property
    def arity(self) -> int:
        return len(self.param_types)


@dataclass
class ClassDef:
    namespace: str
    name: str
    kind: str
    parents: tuple[str, ...]
    typedef_index: int
    fields: list[FieldDef] = field(default_factory=list)
    methods: list[MethodDef] = field(default_factory=list)

    @property
    def key(self) -> tuple[str, str]:
        return (self.namespace, self.name)

    @property
    def full_name(self) -> str:
        return f"{self.namespace}.{self.name}" if self.namespace else self.name


class DumpIndex:
    def __init__(self, classes: list[ClassDef]) -> None:
        self.classes: list[ClassDef] = classes
        self.by_key: dict[tuple[str, str], ClassDef] = {}
        self.by_name: dict[str, list[ClassDef]] = {}
        self.rva_entries: list[tuple[int, MethodDef, str]] = []

        for cls in classes:
            self.by_key[cls.key] = cls
            self.by_name.setdefault(cls.name, []).append(cls)
            for m in cls.methods:
                if m.rva > 0:
                    self.rva_entries.append((m.rva, m, f"{cls.full_name}.{m.name}"))
                for grva, gname in m.generic_insts:
                    if grva > 0:
                        self.rva_entries.append((grva, m, gname))

        self.rva_entries.sort(key=lambda e: e[0])
        self._rvas: list[int] = [e[0] for e in self.rva_entries]

    def find_class(self, namespace: str, name: str) -> ClassDef | None:
        return self.by_key.get((namespace, name))

    def method_at_rva(self, rva: int) -> tuple[int, MethodDef, str] | None:
        """Return the (method_rva, MethodDef, label) entry with highest start RVA <= rva."""
        idx = bisect_right(self._rvas, rva) - 1
        if idx < 0:
            return None
        return self.rva_entries[idx]

    def methods_starting_at_rva(self, rva: int) -> list[tuple[int, MethodDef, str]]:
        """Return all methods/generic instantiations whose start RVA equals `rva` (handles ICF)."""
        idx = bisect_right(self._rvas, rva) - 1
        if idx < 0 or self._rvas[idx] != rva:
            return []
        lo = idx
        while lo > 0 and self._rvas[lo - 1] == rva:
            lo -= 1
        return self.rva_entries[lo:idx + 1]


def parse_dump_cs(path: Path) -> DumpIndex:
    """Parse an Il2CppDumper dump.cs file into a DumpIndex."""
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()

    classes: list[ClassDef] = []
    cur_ns = ""
    cur_cls: ClassDef | None = None
    in_methods = False
    pending_attrs: list[str] = []
    pending_rva: int | None = None
    pending_slot: int | None = None
    in_generic_comment = False
    pending_gen_rva: int | None = None
    pending_gen_insts: list[tuple[int, str]] = []
    last_method_idx: int | None = None

    for line in lines:
        if line.startswith("// Namespace:"):
            cur_ns = line[13:].strip()
            cur_cls = None
            in_methods = False
            pending_attrs.clear()
            continue

        if cur_cls is None:
            if line.startswith("["):
                continue
            m = _CLASS_RE.match(line)
            if m:
                kind = m.group(1)
                cname = m.group(2)
                parents_raw = m.group(3) or ""
                parents = tuple(split_top_level(parents_raw)) if parents_raw.strip() else ()
                tdi = -1
                tdi_pos = line.find("TypeDefIndex:")
                if tdi_pos != -1:
                    try:
                        tdi = int(line[tdi_pos + 13:].strip().split()[0])
                    except ValueError:
                        pass
                cur_cls = ClassDef(
                    namespace=cur_ns,
                    name=cname,
                    kind=kind,
                    parents=parents,
                    typedef_index=tdi,
                )
                classes.append(cur_cls)
                in_methods = False
                pending_attrs.clear()
                last_method_idx = None
            continue

        if line == "}":
            cur_cls = None
            in_methods = False
            in_generic_comment = False
            pending_attrs.clear()
            last_method_idx = None
            continue

        if in_generic_comment:
            if line.startswith("\t*/"):
                in_generic_comment = False
                if last_method_idx is not None and pending_gen_insts:
                    old = cur_cls.methods[last_method_idx]
                    cur_cls.methods[last_method_idx] = MethodDef(
                        name=old.name,
                        ret_type=old.ret_type,
                        param_types=old.param_types,
                        is_static=old.is_static,
                        rva=old.rva,
                        slot=old.slot,
                        attrs=old.attrs,
                        generic_insts=tuple(pending_gen_insts),
                        index=old.index,
                        class_key=old.class_key,
                    )
                pending_gen_insts.clear()
                pending_gen_rva = None
                continue
            mg = _GENERIC_INST_RVA_RE.match(line)
            if mg:
                pending_gen_rva = int(mg.group(1), 16)
                continue
            mn = _GENERIC_INST_NAME_RE.match(line)
            if mn and pending_gen_rva is not None:
                pending_gen_insts.append((pending_gen_rva, mn.group(1).strip()))
            continue

        if line == "\t/* GenericInstMethod :":
            in_generic_comment = True
            pending_gen_rva = None
            pending_gen_insts.clear()
            continue

        if line == "\t// Methods":
            in_methods = True
            pending_attrs.clear()
            continue

        if line == "\t// Properties":
            in_methods = False
            pending_attrs.clear()
            continue

        if line.startswith("\t["):
            pending_attrs.append(line.strip())
            continue

        if not in_methods:
            mf = _FIELD_RE.match(line)
            if mf:
                mods = mf.group(2).split()
                off_hex = mf.group(6)
                is_const = "const" in mods
                if off_hex is None and not is_const:
                    pending_attrs.clear()
                    continue
                cur_cls.fields.append(FieldDef(
                    name=mf.group(4),
                    type_name=mf.group(3).strip(),
                    offset=int(off_hex, 16) if off_hex is not None else -1,
                    is_static="static" in mods or is_const,
                    is_readonly="readonly" in mods,
                    is_const=is_const,
                    attrs=tuple(pending_attrs),
                    index=len(cur_cls.fields),
                    const_value=mf.group(5).strip() if mf.group(5) is not None else None,
                ))
                pending_attrs.clear()
            elif not line.strip():
                pending_attrs.clear()
            continue

        mr = _METHOD_RVA_RE.match(line)
        if mr:
            rva_s = mr.group(1)
            pending_rva = -1 if rva_s == "-1" else int(rva_s, 16)
            pending_slot = int(mr.group(3)) if mr.group(3) is not None else None
            continue

        ms = _METHOD_SIG_RE.match(line)
        if ms and pending_rva is not None:
            mods = ms.group(2).split()
            mdef = MethodDef(
                name=ms.group(4),
                ret_type=ms.group(3).strip(),
                param_types=parse_param_types(ms.group(5)),
                is_static="static" in mods,
                rva=pending_rva,
                slot=pending_slot,
                attrs=tuple(pending_attrs),
                generic_insts=(),
                index=len(cur_cls.methods),
                class_key=cur_cls.key,
            )
            cur_cls.methods.append(mdef)
            last_method_idx = len(cur_cls.methods) - 1
            pending_rva = None
            pending_slot = None
            pending_attrs.clear()

    return DumpIndex(classes)
