"""Pure-Python IL2CPP metadata & binary reader (Unity IL2CPP v29, v31, v39, v106, v107).

Reads `global-metadata.dat` and `GameAssembly.dll` directly in memory without
Il2CppDumper.exe or .NET, producing the exact same `DumpIndex` structure as `dump_parser.py`.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import struct

from dump_parser import ClassDef, DumpIndex, FieldDef, MethodDef
from pe_utils import PeImage

_PRIMITIVE_NAMES: dict[int, str] = {
    0x01: "void",
    0x02: "bool",
    0x03: "char",
    0x04: "sbyte",
    0x05: "byte",
    0x06: "short",
    0x07: "ushort",
    0x08: "int",
    0x09: "uint",
    0x0A: "long",
    0x0B: "ulong",
    0x0C: "float",
    0x0D: "double",
    0x0E: "string",
    0x16: "TypedReference",
    0x18: "IntPtr",
    0x19: "UIntPtr",
    0x1C: "object",
}

_FIELD_STATIC = 0x0010
_FIELD_INIT_ONLY = 0x0020
_FIELD_LITERAL = 0x0040
_METHOD_STATIC = 0x0010
_TYPE_INTERFACE = 0x00000020


def _idx_width(count: int) -> int:
    if count <= 0xFF:
        return 1
    if count <= 0xFFFF:
        return 2
    return 4


def _read_idx(buf: bytes, pos: int, width: int) -> tuple[int, int]:
    if width == 1:
        v = buf[pos]
        return (-1 if v == 0xFF else v, pos + 1)
    if width == 2:
        v = struct.unpack_from("<H", buf, pos)[0]
        return (-1 if v == 0xFFFF else v, pos + 2)
    v = struct.unpack_from("<I", buf, pos)[0]
    return (-1 if v == 0xFFFFFFFF else v, pos + 4)


def _read_cstr(buf: bytes, offset: int) -> str:
    end = buf.find(b"\x00", offset)
    if end == -1:
        end = len(buf)
    return buf[offset:end].decode("utf-8", errors="replace")


def _read_compressed_uint(buf: bytes, pos: int) -> tuple[int, int]:
    b0 = buf[pos]
    if b0 < 0x80:
        return (b0, pos + 1)
    if (b0 & 0xC0) == 0x80:
        return (((b0 & 0x3F) << 8) | buf[pos + 1], pos + 2)
    if (b0 & 0xE0) == 0xC0:
        return (((b0 & 0x1F) << 24) | (buf[pos + 1] << 16) | (buf[pos + 2] << 8) | buf[pos + 3], pos + 4)
    if b0 == 0xF0:
        return (struct.unpack_from("<I", buf, pos + 1)[0], pos + 5)
    if b0 == 0xFE:
        return (0xFFFFFFFE, pos + 1)
    if b0 == 0xFF:
        return (0xFFFFFFFF, pos + 1)
    return (b0, pos + 1)


def _read_compressed_int(buf: bytes, pos: int) -> tuple[int, int]:
    u, pos = _read_compressed_uint(buf, pos)
    if u == 0xFFFFFFFF:
        return (-2147483648, pos)
    if u & 1:
        return (-((u >> 1) + 1), pos)
    return (u >> 1, pos)


@dataclass
class _Section:
    offset: int
    size: int
    count: int


@dataclass
class _TypeDef:
    name_idx: int
    ns_idx: int
    byval_idx: int
    declaring_idx: int
    parent_idx: int
    gc_idx: int
    flags: int
    field_start: int
    method_start: int
    nested_start: int
    iface_start: int
    method_count: int
    field_count: int
    nested_count: int
    iface_count: int
    bitfield: int


@dataclass
class _MethodDef:
    name_idx: int
    declaring_type: int
    ret_type: int
    param_start: int
    gc_idx: int
    token: int
    flags: int
    slot: int
    param_count: int


@dataclass
class _FieldDef:
    name_idx: int
    type_idx: int
    token: int


@dataclass
class _ImageDef:
    name_idx: int
    type_start: int
    type_count: int


@dataclass
class _Il2CppType:
    data: int
    attrs: int
    type_enum: int
    byref: int


class _Metadata:
    def __init__(self, raw: bytes) -> None:
        self.raw = raw
        sanity, version = struct.unpack_from("<Ii", raw, 0)
        if sanity != 0xFAB11BAF:
            raise ValueError(f"Invalid global-metadata.dat sanity: 0x{sanity:08x}")
        self.version = version

        if version in (39, 106, 107):
            self._parse_section_v39()
        elif 27 <= version <= 31:
            self._parse_legacy_v29()
        else:
            raise NotImplementedError(f"Unsupported IL2CPP metadata version: {version}")

    def get_string(self, index: int) -> str:
        return _read_cstr(self.raw, self.strings_offset + index)

    def _parse_section_v39(self) -> None:
        pos = 8
        sec_names = [
            "stringLiterals", "stringLiteralData", "strings", "events", "properties",
            "methods", "parameterDefaultValues", "fieldDefaultValues",
            "fieldAndParameterDefaultValueData", "fieldMarshaledSizes",
            "parameters", "fields", "genericParameters", "genericParameterConstraints",
            "genericContainers", "nestedTypes", "interfaces", "vtableMethods",
            "interfaceOffsets", "typeDefinitions",
        ]
        if self.version >= 106:
            sec_names.append("typeInlineArrays")
        sec_names += [
            "images", "assemblies", "fieldRefs", "referencedAssemblies",
            "attributeData", "attributeDataRanges",
            "unresolvedIndirectCallParameterTypes", "unresolvedIndirectCallParameterRanges",
            "windowsRuntimeTypeNames", "windowsRuntimeStrings", "exportedTypeDefinitions",
        ]
        secs: dict[str, _Section] = {}
        for nm in sec_names:
            o, s, c = struct.unpack_from("<iii", self.raw, pos)
            secs[nm] = _Section(o, s, c)
            pos += 12

        self.strings_offset = secs["strings"].offset
        self.default_data_offset = secs["fieldAndParameterDefaultValueData"].offset

        gc_w = _idx_width(secs["genericContainers"].count)
        td_w = _idx_width(secs["typeDefinitions"].count)
        pm_w = _idx_width(secs["parameters"].count)
        if self.version >= 106:
            gp_w = _idx_width(secs["genericParameters"].count)
            if_w = _idx_width(secs["interfaceOffsets"].count)
            ev_w = _idx_width(secs["events"].count)
            pr_w = _idx_width(secs["properties"].count)
            nt_w = _idx_width(secs["nestedTypes"].count)
            fl_w = _idx_width(secs["fields"].count)
            dv_w = _idx_width(secs["fieldAndParameterDefaultValueData"].count)
            mt_w = _idx_width(secs["methods"].count)
        else:
            gp_w = if_w = ev_w = pr_w = nt_w = fl_w = dv_w = mt_w = 4

        # Infer typeIndex width (1, 2, or 4) from record sizes.
        ty_w = None
        for cand in (1, 2, 4):
            if (secs["fields"].count * (8 + cand) == secs["fields"].size
                    and secs["parameters"].count * (8 + cand) == secs["parameters"].size
                    and secs["interfaces"].count * cand == secs["interfaces"].size):
                ty_w = cand
                break
        if ty_w is None:
            raise ValueError("Cannot infer TypeIndex width in v39+ metadata")

        # Images
        self.images: list[_ImageDef] = []
        p = secs["images"].offset
        for _ in range(secs["images"].count):
            name_idx, _asm = struct.unpack_from("<Ii", self.raw, p)
            p += 8
            type_start, p = _read_idx(self.raw, p, td_w)
            type_count = struct.unpack_from("<I", self.raw, p)[0]
            p += 4
            _, p = _read_idx(self.raw, p, td_w)  # exportedTypeStart
            p += 4  # exportedTypeCount
            _, p = _read_idx(self.raw, p, mt_w)  # entryPointIndex
            p += 12  # token, customAttributeStart, customAttributeCount
            self.images.append(_ImageDef(name_idx, type_start, type_count))

        # TypeDefinitions
        self.type_defs: list[_TypeDef] = []
        p = secs["typeDefinitions"].offset
        for _ in range(secs["typeDefinitions"].count):
            name_idx, ns_idx = struct.unpack_from("<II", self.raw, p)
            p += 8
            byval_idx, p = _read_idx(self.raw, p, ty_w)
            decl_idx, p = _read_idx(self.raw, p, ty_w)
            parent_idx, p = _read_idx(self.raw, p, ty_w)
            gc_idx, p = _read_idx(self.raw, p, gc_w)
            flags = struct.unpack_from("<I", self.raw, p)[0]
            p += 4
            if self.version >= 106:
                field_start, p = _read_idx(self.raw, p, fl_w)
                method_start, p = _read_idx(self.raw, p, mt_w)
                _, p = _read_idx(self.raw, p, ev_w)
                _, p = _read_idx(self.raw, p, pr_w)
                nested_start, p = _read_idx(self.raw, p, nt_w)
                iface_start, p = _read_idx(self.raw, p, if_w)
                p += 4  # vtableStart
                _, p = _read_idx(self.raw, p, if_w)
            else:
                field_start, method_start, _, _, nested_start, iface_start, _, _ = struct.unpack_from("<8i", self.raw, p)
                p += 32
            mc, _pc, fc, _ec, nc, _vc, ic, _ioc, bitfield, _tok = struct.unpack_from("<8HII", self.raw, p)
            p += 24
            self.type_defs.append(_TypeDef(
                name_idx, ns_idx, byval_idx, decl_idx, parent_idx, gc_idx, flags,
                field_start, method_start, nested_start, iface_start,
                mc, fc, nc, ic, bitfield,
            ))

        # Methods
        self.method_defs: list[_MethodDef] = []
        p = secs["methods"].offset
        for _ in range(secs["methods"].count):
            name_idx = struct.unpack_from("<I", self.raw, p)[0]
            p += 4
            decl_t, p = _read_idx(self.raw, p, td_w)
            ret_t, p = _read_idx(self.raw, p, ty_w)
            p += 4  # returnParameterToken
            param_start, p = _read_idx(self.raw, p, pm_w)
            gc_idx, p = _read_idx(self.raw, p, gc_w)
            token, flags, _iflags, slot, pcount = struct.unpack_from("<I4H", self.raw, p)
            p += 12
            self.method_defs.append(_MethodDef(name_idx, decl_t, ret_t, param_start, gc_idx, token, flags, slot, pcount))

        # Parameters (only need typeIndex)
        self.param_type_indices: list[int] = []
        p = secs["parameters"].offset
        for _ in range(secs["parameters"].count):
            p += 8  # nameIndex + token
            ti, p = _read_idx(self.raw, p, ty_w)
            self.param_type_indices.append(ti)

        # Fields
        self.field_defs: list[_FieldDef] = []
        p = secs["fields"].offset
        for _ in range(secs["fields"].count):
            name_idx = struct.unpack_from("<I", self.raw, p)[0]
            p += 4
            ti, p = _read_idx(self.raw, p, ty_w)
            tok = struct.unpack_from("<I", self.raw, p)[0]
            p += 4
            self.field_defs.append(_FieldDef(name_idx, ti, tok))

        # Field default values -> map fieldIndex -> (typeIndex, dataIndex)
        self.field_defaults: dict[int, tuple[int, int]] = {}
        p = secs["fieldDefaultValues"].offset
        for _ in range(secs["fieldDefaultValues"].count):
            fi, p = _read_idx(self.raw, p, fl_w)
            ti, p = _read_idx(self.raw, p, ty_w)
            di, p = _read_idx(self.raw, p, dv_w)
            self.field_defaults[fi] = (ti, di)

        # Interfaces
        self.interface_indices: list[int] = []
        p = secs["interfaces"].offset
        for _ in range(secs["interfaces"].count):
            ti, p = _read_idx(self.raw, p, ty_w)
            self.interface_indices.append(ti)

        # Generic containers -> (type_argc, genericParameterStart)
        self.generic_containers: list[tuple[int, int]] = []
        p = secs["genericContainers"].offset
        for _ in range(secs["genericContainers"].count):
            if self.version >= 106:
                _owner, argc, _ism = struct.unpack_from("<iHB", self.raw, p)
                p += 7
                gp_start, p = _read_idx(self.raw, p, gp_w)
            else:
                _owner, argc, _ism, gp_start = struct.unpack_from("<4i", self.raw, p)
                p += 16
            self.generic_containers.append((argc, gp_start))

        # Generic parameter names
        self.generic_param_name_idx: list[int] = []
        p = secs["genericParameters"].offset
        for _ in range(secs["genericParameters"].count):
            _, p = _read_idx(self.raw, p, gc_w)
            name_idx = struct.unpack_from("<I", self.raw, p)[0]
            p += 12  # nameIndex + 4 shorts
            self.generic_param_name_idx.append(name_idx)

    def _parse_legacy_v29(self) -> None:
        # Standard v29/v31 header: offset/size int32 pairs starting at offset 8.
        vals = struct.unpack_from("<64i", self.raw, 8)
        def pair(i: int) -> tuple[int, int]:
            return (vals[i * 2], vals[i * 2 + 1])

        self.strings_offset, _ = pair(2)
        m_off, m_sz = pair(5)
        fdv_off, fdv_sz = pair(7)
        self.default_data_offset, _ = pair(8)
        pm_off, pm_sz = pair(10)
        fl_off, fl_sz = pair(11)
        gp_off, gp_sz = pair(12)
        gc_off, gc_sz = pair(14)
        if_off, if_sz = pair(16)
        td_off, td_sz = pair(19)
        im_off, im_sz = pair(20)

        self.images = []
        for p in range(im_off, im_off + im_sz, 40):
            name_idx, _asm, ts, tc = struct.unpack_from("<IiiI", self.raw, p)
            self.images.append(_ImageDef(name_idx, ts, tc))

        self.type_defs = []
        td_stride = 88
        for p in range(td_off, td_off + td_sz, td_stride):
            (name_idx, ns_idx, byval, decl, parent, elem, gc, flags,
             fs, ms, _es, _ps, ns_s, is_s, _vs, _ios,
             mc, _pc, fc, _ec, nc, _vc, ic, _ioc, bitfield, _tok) = struct.unpack_from("<IIiiiiiiI8i8HII", self.raw, p)
            self.type_defs.append(_TypeDef(
                name_idx, ns_idx, byval, decl, parent, gc, flags,
                fs, ms, ns_s, is_s, mc, fc, nc, ic, bitfield,
            ))

        self.method_defs = []
        m_stride = 36 if self.version >= 31 else 32
        for p in range(m_off, m_off + m_sz, m_stride):
            if self.version >= 31:
                name_idx, decl_t, ret_t, _rpt, ps, gc, tok, flags, _iflags, slot, pc = struct.unpack_from("<IiiiiiI4H", self.raw, p)
            else:
                name_idx, decl_t, ret_t, ps, gc, tok, flags, _iflags, slot, pc = struct.unpack_from("<IiiiiI4H", self.raw, p)
            self.method_defs.append(_MethodDef(name_idx, decl_t, ret_t, ps, gc, tok, flags, slot, pc))

        self.param_type_indices = [
            struct.unpack_from("<i", self.raw, p + 8)[0]
            for p in range(pm_off, pm_off + pm_sz, 12)
        ]
        self.field_defs = [
            _FieldDef(*struct.unpack_from("<IiI", self.raw, p))
            for p in range(fl_off, fl_off + fl_sz, 12)
        ]
        self.field_defaults = {}
        for p in range(fdv_off, fdv_off + fdv_sz, 12):
            fi, ti, di = struct.unpack_from("<iii", self.raw, p)
            self.field_defaults[fi] = (ti, di)
        self.interface_indices = list(struct.unpack_from(f"<{if_sz // 4}i", self.raw, if_off))
        self.generic_containers = [
            (struct.unpack_from("<i", self.raw, p + 4)[0], struct.unpack_from("<i", self.raw, p + 12)[0])
            for p in range(gc_off, gc_off + gc_sz, 16)
        ]
        self.generic_param_name_idx = [
            struct.unpack_from("<I", self.raw, p + 4)[0]
            for p in range(gp_off, gp_off + gp_sz, 16)
        ]


def _va_to_off(pe: PeImage, va: int) -> int | None:
    if va < pe.image_base:
        return None
    return pe.rva_to_offset(va - pe.image_base)


def _find_qword_refs(raw: bytes, data_secs: list[tuple[int, int, int]], target_va: int) -> list[int]:
    needle = struct.pack("<Q", target_va)
    out: list[int] = []
    for raw_start, raw_end, va_start in data_secs:
        pos = raw_start
        while True:
            hit = raw.find(needle, pos, raw_end)
            if hit == -1:
                break
            if (hit - raw_start) % 8 == 0:
                out.append(va_start + (hit - raw_start))
            pos = hit + 1
    return out


def _find_registrations(pe: PeImage, meta: _Metadata) -> tuple[int, int]:
    """Locate `(code_registration_va, metadata_registration_va)` in `GameAssembly.dll`."""
    raw = pe._raw
    ib = pe.image_base
    # Partition sections into data (.rdata/.data) and exec (.text/il2cpp) by name/layout.
    data_secs: list[tuple[int, int, int]] = []  # (raw_start, raw_end, va_start)
    data_va_ranges: list[tuple[int, int]] = []
    for vstart, vend, raw_ptr, raw_size, name in pe.sections:
        if raw_size == 0:
            continue
        if name in (".rdata", ".data", ".bss", "_RDATA") or (not name.startswith(".text") and name != "il2cpp" and name != ".pdata" and name != ".rsrc" and name != ".reloc"):
            data_secs.append((raw_ptr, min(raw_ptr + raw_size, len(raw)), ib + vstart))
            data_va_ranges.append((ib + vstart, ib + vend))

    # 1. Find CodeRegistration via `mscorlib.dll\0` -> CodeGenModule -> codeGenModules[] -> CodeRegistration.
    image_count = len(meta.images)
    code_reg_va = 0
    needle_str = b"mscorlib.dll\x00"
    for raw_start, raw_end, va_start in data_secs:
        pos = raw_start
        while True:
            hit = raw.find(needle_str, pos, raw_end)
            if hit == -1:
                break
            dll_va = va_start + (hit - raw_start)
            for ref1 in _find_qword_refs(raw, data_secs, dll_va):
                for ref2 in _find_qword_refs(raw, data_secs, ref1):
                    for idx in range(image_count - 1, -1, -1):
                        arr_va = ref2 - idx * 8
                        for ref3 in _find_qword_refs(raw, data_secs, arr_va):
                            cnt_off = _va_to_off(pe, ref3 - 8)
                            if cnt_off is not None and struct.unpack_from("<q", raw, cnt_off)[0] == image_count:
                                shift = 16 if meta.version >= 39 else (14 if meta.version >= 29 else 13)
                                code_reg_va = ref3 - shift * 8
                                break
                        if code_reg_va:
                            break
                    if code_reg_va:
                        break
                if code_reg_va:
                    break
            if code_reg_va:
                break
            pos = hit + 1
        if code_reg_va:
            break

    if not code_reg_va:
        raise RuntimeError("Could not locate Il2CppCodeRegistration in GameAssembly.dll")

    # 2. Find MetadataRegistration: pattern `[typeDefCount, fieldOffsetsPtr, typeDefCount, typeDefSizesPtr]`.
    td_count = len(meta.type_defs)
    td_bytes = struct.pack("<Q", td_count)
    meta_reg_va = 0
    for raw_start, raw_end, va_start in data_secs:
        pos = raw_start
        while True:
            hit = raw.find(td_bytes, pos, raw_end - 32)
            if hit == -1:
                break
            if (hit - raw_start) % 8 == 0:
                c1, p1, c2, p2 = struct.unpack_from("<QQQQ", raw, hit)
                if c1 == td_count and c2 == td_count:
                    off2 = _va_to_off(pe, p2)
                    if off2 is not None and off2 + td_count * 8 <= len(raw):
                        # Sample first 16 pointers in typeDefinitionsSizes to verify they point into data sections.
                        sample = struct.unpack_from("<16Q", raw, off2)
                        if all(any(lo <= ptr <= hi for lo, hi in data_va_ranges) for ptr in sample):
                            meta_reg_va = va_start + (hit - raw_start) - 10 * 8
                            break
            pos = hit + 8
        if meta_reg_va:
            break

    if not meta_reg_va:
        raise RuntimeError("Could not locate Il2CppMetadataRegistration in GameAssembly.dll")

    return (code_reg_va, meta_reg_va)


def read_il2cpp_dump_index(assembly_path: Path, metadata_path: Path, pe: PeImage | None = None) -> DumpIndex:
    """Build a complete `DumpIndex` directly from `GameAssembly.dll` + `global-metadata.dat`."""
    pe = pe or PeImage(assembly_path)
    meta = _Metadata(metadata_path.read_bytes())
    raw = pe._raw
    ib = pe.image_base

    code_reg_va, meta_reg_va = _find_registrations(pe, meta)

    # Read CodeRegistration fields (v29.1+ / v39 layout: 18 qwords; v29: 16 qwords).
    cr_off = _va_to_off(pe, code_reg_va)
    assert cr_off is not None
    cr_q = struct.unpack_from("<18Q", raw, cr_off)
    # reversePInvokeCount(0), reversePInvoke(1), genMethodPtrCount(2), genMethodPtrs(3),
    # genAdjustorThunks(4), invokerCount(5), invokers(6), unresolvedVirtCount(7),
    # unresolvedVirtPtrs(8), [v29.1+: unresolvedInst(9), unresolvedStatic(10)], ...
    gen_method_ptrs_count = cr_q[2]
    gen_method_ptrs_va = cr_q[3]
    if meta.version >= 39:
        cg_count, cg_va = cr_q[15], cr_q[16]
    else:
        # Handle both v29 and v29.1/v31 automatically by checking which slot equals image_count.
        if cr_q[15] == len(meta.images):
            cg_count, cg_va = cr_q[15], cr_q[16]
        else:
            cg_count, cg_va = cr_q[13], cr_q[14]

    # Read genericMethodPointers[]
    gmp_off = _va_to_off(pe, gen_method_ptrs_va)
    assert gmp_off is not None
    gen_method_ptrs = struct.unpack_from(f"<{gen_method_ptrs_count}Q", raw, gmp_off)

    # Read codeGenModules -> map image_name -> methodPointers tuple
    cg_off = _va_to_off(pe, cg_va)
    assert cg_off is not None
    cg_ptrs = struct.unpack_from(f"<{cg_count}Q", raw, cg_off)
    module_method_ptrs: dict[str, tuple[int, ...]] = {}
    for mod_va in cg_ptrs:
        moff = _va_to_off(pe, mod_va)
        if moff is None:
            continue
        name_va, mp_count, mp_va = struct.unpack_from("<QqQ", raw, moff)
        noff = _va_to_off(pe, name_va)
        if noff is None:
            continue
        mod_name = _read_cstr(raw, noff)
        if mp_count > 0 and mp_va:
            mpoff = _va_to_off(pe, mp_va)
            if mpoff is not None:
                module_method_ptrs[mod_name] = struct.unpack_from(f"<{mp_count}Q", raw, mpoff)
            else:
                module_method_ptrs[mod_name] = ()
        else:
            module_method_ptrs[mod_name] = ()

    # Read MetadataRegistration (16 qwords)
    mr_off = _va_to_off(pe, meta_reg_va)
    assert mr_off is not None
    (gc_cnt, gc_va, gi_cnt, gi_va, gmt_cnt, gmt_va,
     types_cnt, types_va, ms_cnt, ms_va, fo_cnt, fo_va) = struct.unpack_from("<qQqQqQqQqQqQ", raw, mr_off)

    # Read types[] (array of pointers to Il2CppType { uint64 data; uint32 bits; })
    tp_off = _va_to_off(pe, types_va)
    assert tp_off is not None
    type_ptrs = struct.unpack_from(f"<{types_cnt}Q", raw, tp_off)
    il2cpp_types: list[_Il2CppType] = []
    type_by_va: dict[int, _Il2CppType] = {}
    for tva in type_ptrs:
        toff = _va_to_off(pe, tva)
        assert toff is not None
        dp, bits = struct.unpack_from("<QI", raw, toff)
        t = _Il2CppType(dp, bits & 0xFFFF, (bits >> 16) & 0xFF, (bits >> 29) & 1)
        il2cpp_types.append(t)
        type_by_va[tva] = t

    # Read genericInsts[] (array of pointers to { int64 argc; uint64 argv; })
    gi_off = _va_to_off(pe, gi_va)
    assert gi_off is not None
    gi_ptrs = struct.unpack_from(f"<{gi_cnt}Q", raw, gi_off)
    generic_inst_args: list[tuple[int, ...]] = []
    for pva in gi_ptrs:
        po = _va_to_off(pe, pva)
        assert po is not None
        argc, argv_va = struct.unpack_from("<qQ", raw, po)
        if argc > 0 and argv_va:
            ao = _va_to_off(pe, argv_va)
            assert ao is not None
            generic_inst_args.append(struct.unpack_from(f"<{argc}Q", raw, ao))
        else:
            generic_inst_args.append(())

    # Read fieldOffsets[] (array of pointers to int32[] per TypeDef)
    fo_off = _va_to_off(pe, fo_va)
    assert fo_off is not None
    field_offset_ptrs = struct.unpack_from(f"<{fo_cnt}Q", raw, fo_off)

    # Read methodSpecs[] (12 bytes each: methodDefinitionIndex, classIndexIndex, methodIndexIndex)
    ms_off = _va_to_off(pe, ms_va)
    assert ms_off is not None
    method_specs = [
        struct.unpack_from("<iii", raw, ms_off + i * 12)
        for i in range(ms_cnt)
    ]

    # Read genericMethodTable[] (16 bytes each for v27.1+: genericMethodIndex, methodIndex, invokerIndex, adjustorThunk)
    gmt_off = _va_to_off(pe, gmt_va)
    assert gmt_off is not None
    method_def_to_specs: dict[int, list[tuple[int, int, int]]] = {}  # mdef_idx -> [(rva, cls_inst_idx, m_inst_idx)]
    for i in range(gmt_cnt):
        gm_idx, m_idx = struct.unpack_from("<ii", raw, gmt_off + i * 16)
        if 0 <= gm_idx < len(method_specs) and 0 <= m_idx < len(gen_method_ptrs):
            ptr = gen_method_ptrs[m_idx]
            if ptr > ib:
                mdef_i, ci_i, mi_i = method_specs[gm_idx]
                method_def_to_specs.setdefault(mdef_i, []).append((ptr - ib, ci_i, mi_i))

    # Build TypeDef -> nested full name & display name cache (matching Il2CppDumper dump.cs conventions).
    td_count = len(meta.type_defs)
    td_raw_names = [meta.get_string(td.name_idx) for td in meta.type_defs]
    td_namespaces = [meta.get_string(td.ns_idx) for td in meta.type_defs]

    def _strip_tick(n: str) -> str:
        idx = n.find("`")
        return n[:idx] if idx != -1 else n

    def _td_simple_name(td_idx: int, with_generics: bool = True) -> str:
        td = meta.type_defs[td_idx]
        name = td_raw_names[td_idx]
        # Strip generic backtick only when attaching `<...>` params (matches dump.cs).
        if with_generics and td.gc_idx >= 0:
            argc, gp_start = meta.generic_containers[td.gc_idx]
            params = [meta.get_string(meta.generic_param_name_idx[gp_start + k]) for k in range(argc)]
            base = _strip_tick(name)
            return f"{base}<{', '.join(params)}>" if params else base
        return _strip_tick(name)

    def _td_nested_name(td_idx: int, with_generics: bool = False) -> str:
        td = meta.type_defs[td_idx]
        own = _td_simple_name(td_idx, with_generics=with_generics)
        if td.declaring_idx >= 0:
            decl_t = il2cpp_types[td.declaring_idx]
            if decl_t.type_enum in (0x11, 0x12):
                parent_nm = _td_nested_name(decl_t.data, with_generics=False)
                return f"{parent_nm}.{own}"
        return own

    # Build type-name formatter matching dump.cs!
    type_name_cache: dict[int, str] = {}

    def format_il2cpp_type(t: _Il2CppType, is_param: bool = False) -> str:
        te = t.type_enum
        prefix = "ref " if (is_param and t.byref) else ""
        if te in _PRIMITIVE_NAMES:
            return prefix + _PRIMITIVE_NAMES[te]
        if te in (0x11, 0x12):  # VALUETYPE / CLASS
            td_idx = t.data
            if 0 <= td_idx < td_count:
                return prefix + _td_nested_name(td_idx, with_generics=False)
            return prefix + "object"
        if te == 0x15:  # GENERICINST
            gcoff = _va_to_off(pe, t.data)
            if gcoff is None:
                return prefix + "object"
            # Il2CppGenericClass (v27+): uint64 type_ptr, uint64 class_inst_ptr, uint64 method_inst_ptr
            gt_ptr, ci_ptr = struct.unpack_from("<QQ", raw, gcoff)
            base_t = type_by_va.get(gt_ptr)
            base_name = format_il2cpp_type(base_t) if base_t is not None else "object"
            if ci_ptr:
                cio = _va_to_off(pe, ci_ptr)
                if cio is not None:
                    argc, argv_va = struct.unpack_from("<qQ", raw, cio)
                    if argc > 0 and argv_va:
                        ao = _va_to_off(pe, argv_va)
                        if ao is not None:
                            arg_ptrs = struct.unpack_from(f"<{argc}Q", raw, ao)
                            args = [format_il2cpp_type(type_by_va[p]) if p in type_by_va else "object" for p in arg_ptrs]
                            return prefix + f"{base_name}<{', '.join(args)}>"
            return prefix + base_name
        if te == 0x1D:  # SZARRAY
            elem = type_by_va.get(t.data)
            return prefix + (format_il2cpp_type(elem) if elem else "object") + "[]"
        if te == 0x14:  # ARRAY
            aoff = _va_to_off(pe, t.data)
            if aoff is not None:
                etype_va, rank = struct.unpack_from("<QB", raw, aoff)
                elem = type_by_va.get(etype_va)
                commas = "," * max(rank - 1, 0)
                return prefix + (format_il2cpp_type(elem) if elem else "object") + f"[{commas}]"
            return prefix + "object[]"
        if te == 0x0F:  # PTR
            elem = type_by_va.get(t.data)
            return prefix + (format_il2cpp_type(elem) if elem else "void") + "*"
        if te in (0x13, 0x1E):  # VAR / MVAR
            gp_idx = t.data
            if 0 <= gp_idx < len(meta.generic_param_name_idx):
                return prefix + meta.get_string(meta.generic_param_name_idx[gp_idx])
            return prefix + "T"
        return prefix + "object"

    def format_type_index(ti: int, is_param: bool = False) -> str:
        if not is_param:
            cached = type_name_cache.get(ti)
            if cached is not None:
                return cached
        res = format_il2cpp_type(il2cpp_types[ti], is_param=is_param)
        if not is_param:
            type_name_cache[ti] = res
        return res

    def decode_const_value(field_idx: int) -> str | None:
        dv = meta.field_defaults.get(field_idx)
        if dv is None:
            return None
        ti, di = dv
        if di < 0 or ti < 0 or ti >= len(il2cpp_types):
            return None
        te = il2cpp_types[ti].type_enum
        p = meta.default_data_offset + di
        try:
            if te == 0x0E:  # string
                slen, p2 = _read_compressed_int(meta.raw, p)
                if slen < 0 or p2 + slen > len(meta.raw):
                    return None
                s = meta.raw[p2:p2 + slen].decode("utf-8", errors="replace")
                escaped = s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")
                return f'"{escaped}"'
            if te == 0x02:
                return "True" if meta.raw[p] != 0 else "False"
            if te == 0x04:
                return str(struct.unpack_from("<b", meta.raw, p)[0])
            if te == 0x05:
                return str(meta.raw[p])
            if te == 0x06:
                return str(struct.unpack_from("<h", meta.raw, p)[0])
            if te == 0x07:
                return str(struct.unpack_from("<H", meta.raw, p)[0])
            if te == 0x08:
                v, _ = _read_compressed_int(meta.raw, p)
                return str(v)
            if te == 0x09:
                v, _ = _read_compressed_uint(meta.raw, p)
                return str(v)
            if te == 0x0A:
                return str(struct.unpack_from("<q", meta.raw, p)[0])
            if te == 0x0B:
                return str(struct.unpack_from("<Q", meta.raw, p)[0])
            if te == 0x0C:
                return repr(struct.unpack_from("<f", meta.raw, p)[0])
            if te == 0x0D:
                return repr(struct.unpack_from("<d", meta.raw, p)[0])
        except (IndexError, struct.error):
            return None
        return None

    # Map each TypeDefIndex to its image name so we can resolve method RVAs via codeGenModules.
    td_image_name: list[str] = [""] * td_count
    for img in meta.images:
        iname = meta.get_string(img.name_idx)
        end = min(img.type_start + img.type_count, td_count)
        for tdi in range(img.type_start, end):
            td_image_name[tdi] = iname

    # Build ClassDef list matching dump_parser.py!
    classes: list[ClassDef] = []
    for tdi, td in enumerate(meta.type_defs):
        ns = td_namespaces[tdi]
        # Match dump.cs: nested classes carry their outer class's namespace (or global "").
        if not ns and td.declaring_idx >= 0:
            cur_d = td.declaring_idx
            while cur_d >= 0:
                dt = il2cpp_types[cur_d]
                if dt.type_enum not in (0x11, 0x12) or not (0 <= dt.data < td_count):
                    break
                if td_namespaces[dt.data]:
                    ns = td_namespaces[dt.data]
                    break
                cur_d = meta.type_defs[dt.data].declaring_idx

        is_val = (td.bitfield & 0x1) != 0
        is_enum = ((td.bitfield >> 1) & 0x1) != 0
        if (td.flags & _TYPE_INTERFACE) != 0:
            kind = "interface"
        elif is_enum:
            kind = "enum"
        elif is_val:
            kind = "struct"
        else:
            kind = "class"

        cname = _td_nested_name(tdi, with_generics=True)

        # Parents + interfaces (drop `object` / `ValueType` / `Enum` to match dump.cs).
        parents: list[str] = []
        if not is_enum and not is_val and td.parent_idx >= 0:
            pname = format_type_index(td.parent_idx)
            if pname not in ("object", "ValueType", "Enum"):
                parents.append(pname)
        for k in range(td.iface_count):
            parents.append(format_type_index(meta.interface_indices[td.iface_start + k]))

        # Fields
        fields: list[FieldDef] = []
        fo_ptr = field_offset_ptrs[tdi] if tdi < len(field_offset_ptrs) else 0
        fo_raw_off = _va_to_off(pe, fo_ptr) if fo_ptr else None
        for fi_rel in range(td.field_count):
            fi = td.field_start + fi_rel
            fd = meta.field_defs[fi]
            ft = il2cpp_types[fd.type_idx]
            f_attrs = ft.attrs
            is_const = (f_attrs & _FIELD_LITERAL) != 0
            is_static = ((f_attrs & _FIELD_STATIC) != 0) or is_const
            is_readonly = (f_attrs & _FIELD_INIT_ONLY) != 0
            if is_const:
                offset = -1
                cval = decode_const_value(fi)
            else:
                cval = None
                if fo_raw_off is not None and fo_raw_off + (fi_rel + 1) * 4 <= len(raw):
                    offset = struct.unpack_from("<i", raw, fo_raw_off + fi_rel * 4)[0]
                    if offset > 0 and is_val and not is_static:
                        offset -= 16
                else:
                    offset = -1
            fields.append(FieldDef(
                name=meta.get_string(fd.name_idx),
                type_name=format_type_index(fd.type_idx),
                offset=offset,
                is_static=is_static,
                is_readonly=is_readonly,
                is_const=is_const,
                attrs=(),
                index=fi_rel,
                const_value=cval,
            ))

        # Methods
        methods: list[MethodDef] = []
        mod_ptrs = module_method_ptrs.get(td_image_name[tdi], ())
        class_key = (ns, cname)
        for mi_rel in range(td.method_count):
            mi = td.method_start + mi_rel
            md = meta.method_defs[mi]
            mname = meta.get_string(md.name_idx)
            is_static = (md.flags & _METHOD_STATIC) != 0
            slot = None if md.slot == 65535 else md.slot
            mp_idx = (md.token & 0x00FFFFFF) - 1
            if 0 <= mp_idx < len(mod_ptrs) and mod_ptrs[mp_idx] > ib:
                rva = mod_ptrs[mp_idx] - ib
            else:
                rva = -1
            ptypes = tuple(
                format_type_index(meta.param_type_indices[md.param_start + k], is_param=True)
                for k in range(md.param_count)
            )
            ginsts: list[tuple[int, str]] = []
            for grva, ci_i, mi_i in method_def_to_specs.get(mi, ()):
                cls_base = _td_nested_name(tdi, with_generics=False)
                if 0 <= ci_i < len(generic_inst_args) and generic_inst_args[ci_i]:
                    cargs = [format_il2cpp_type(type_by_va[p]) if p in type_by_va else "object" for p in generic_inst_args[ci_i]]
                    cls_str = f"{cls_base}<{', '.join(cargs)}>"
                else:
                    cls_str = cls_base
                if 0 <= mi_i < len(generic_inst_args) and generic_inst_args[mi_i]:
                    margs = [format_il2cpp_type(type_by_va[p]) if p in type_by_va else "object" for p in generic_inst_args[mi_i]]
                    m_str = f"{mname}<{', '.join(margs)}>"
                else:
                    m_str = mname
                ginsts.append((grva, f"{cls_str}.{m_str}"))

            methods.append(MethodDef(
                name=mname,
                ret_type=format_type_index(md.ret_type),
                param_types=ptypes,
                is_static=is_static,
                rva=rva,
                slot=slot,
                attrs=(),
                generic_insts=tuple(ginsts),
                index=mi_rel,
                class_key=class_key,
            ))

        classes.append(ClassDef(
            namespace=ns,
            name=cname,
            kind=kind,
            parents=tuple(parents),
            typedef_index=tdi,
            fields=fields,
            methods=methods,
        ))

    return DumpIndex(classes)
