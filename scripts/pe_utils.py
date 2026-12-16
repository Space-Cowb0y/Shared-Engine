"""Fast Windows x64 PE reader for GameAssembly.dll.

Provides O(log N) RVA-to-file-offset translation, exact function bounds via `.pdata`
(IMAGE_RUNTIME_FUNCTION_ENTRY), raw `UNWIND_INFO` extraction from `.xdata`, and
Capstone x64 disassembly without allocating a full memory-mapped image.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path
import struct

import capstone
import pefile


@dataclass(frozen=True)
class RuntimeFunction:
    begin_rva: int
    end_rva: int
    unwind_rva: int


class PeImage:
    """Lightweight read-only view over a Windows x64 PE binary."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._raw = path.read_bytes()
        pe = pefile.PE(data=self._raw, fast_load=True)
        self.image_base: int = pe.OPTIONAL_HEADER.ImageBase
        self.sections: list[tuple[int, int, int, int, str]] = []
        for s in pe.sections:
            vaddr = s.VirtualAddress
            vsize = max(s.Misc_VirtualSize, s.SizeOfRawData)
            raw_ptr = s.PointerToRawData
            raw_size = s.SizeOfRawData
            name = s.Name.rstrip(b"\x00").decode("ascii", errors="replace")
            self.sections.append((vaddr, vaddr + vsize, raw_ptr, raw_size, name))
        self.sections.sort(key=lambda t: t[0])

        # Parse PE exception directory (.pdata) -> sorted RuntimeFunction table.
        self._pdata: list[RuntimeFunction] = []
        self._pdata_begins: list[int] = []
        exc_dir = pe.OPTIONAL_HEADER.DATA_DIRECTORY[
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_EXCEPTION"]
        ]
        if exc_dir.VirtualAddress and exc_dir.Size:
            exc_bytes = self.read_rva(exc_dir.VirtualAddress, exc_dir.Size)
            count = len(exc_bytes) // 12
            for i in range(count):
                b, e, u = struct.unpack_from("<III", exc_bytes, i * 12)
                if b == 0 and e == 0:
                    continue
                self._pdata.append(RuntimeFunction(b, e, u))
            self._pdata.sort(key=lambda rf: rf.begin_rva)
            self._pdata_begins = [rf.begin_rva for rf in self._pdata]

        self._cs = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
        self._cs.detail = True

    def rva_to_offset(self, rva: int) -> int | None:
        for vstart, vend, raw_ptr, raw_size, _ in self.sections:
            if vstart <= rva < vend:
                rel = rva - vstart
                if rel < raw_size:
                    return raw_ptr + rel
                return None
        return None

    def read_rva(self, rva: int, size: int) -> bytes:
        off = self.rva_to_offset(rva)
        if off is None:
            return b""
        return self._raw[off:off + size]

    def runtime_function(self, rva: int) -> RuntimeFunction | None:
        """Return the RUNTIME_FUNCTION enclosing `rva`, or None for leaf functions."""
        idx = bisect_right(self._pdata_begins, rva) - 1
        if idx < 0:
            return None
        rf = self._pdata[idx]
        if rf.begin_rva <= rva < rf.end_rva:
            return rf
        return None

    def function_bounds(self, start_rva: int, fallback_max: int = 0x4000) -> tuple[int, int]:
        """Return `(begin_rva, end_rva)` for a function starting at `start_rva`, following chained `.pdata` chunks."""
        idx = bisect_right(self._pdata_begins, start_rva) - 1
        if idx >= 0 and self._pdata[idx].begin_rva == start_rva:
            end = self._pdata[idx].end_rva
            # Follow contiguous shrink-wrapped UNW_FLAG_CHAININFO (flags & 0x4) chunks.
            j = idx + 1
            while j < len(self._pdata) and self._pdata[j].begin_rva == end:
                hdr = self.read_rva(self._pdata[j].unwind_rva, 1)
                if not hdr or ((hdr[0] >> 3) & 0x4) == 0:
                    break
                end = self._pdata[j].end_rva
                j += 1
            return (start_rva, end)
        # Leaf function not in .pdata: stop before next .pdata entry or fallback_max.
        nxt = bisect_right(self._pdata_begins, start_rva)
        end = start_rva + fallback_max
        if nxt < len(self._pdata_begins):
            end = min(end, self._pdata_begins[nxt])
        return (start_rva, end)

    def unwind_info_bytes(self, rva: int, prologue_len: int | None = None) -> bytes | None:
        """Extract raw x64 UNWIND_INFO bytes for `rva` from `.pdata`/`.xdata`.

        For leaf functions absent from `.pdata`, returns the synthetic empty UNWIND_INFO
        `bytes([0x01, prologue_len, 0x00, 0x00])` when `prologue_len` is given.
        """
        rf = self.runtime_function(rva)
        if rf is None:
            if prologue_len is not None:
                return bytes([0x01, prologue_len & 0xFF, 0x00, 0x00])
            return None
        hdr = self.read_rva(rf.unwind_rva, 4)
        if len(hdr) < 4:
            return None
        _, _, count_codes, _ = hdr
        aligned_codes = (count_codes + 1) & ~1
        total_len = 4 + aligned_codes * 2
        raw = self.read_rva(rf.unwind_rva, total_len)
        if len(raw) < total_len:
            return None
        return raw

    def extract_prologue(self, start_rva: int, min_bytes: int = 5) -> tuple[bytes, int | None]:
        """Disassemble the minimal whole-instruction prefix >= `min_bytes` at `start_rva`.

        Returns `(prologue_bytes, rip_offset)` where `rip_offset` is the byte offset of a
        32-bit RIP-relative displacement inside `prologue_bytes` (or `None` if none exists).
        """
        code = self.read_rva(start_rva, 32)
        insns = list(self._cs.disasm(code, start_rva))
        total = 0
        rip_offset: int | None = None
        for ins in insns:
            # Check if this instruction has a RIP-relative memory operand or relative branch.
            for op in ins.operands:
                if op.type == capstone.x86.X86_OP_MEM and op.mem.base == capstone.x86.X86_REG_RIP:
                    disp_off = ins.disp_offset
                    if disp_off > 0:
                        rip_offset = total + disp_off
            if ins.id in (capstone.x86.X86_INS_CALL, capstone.x86.X86_INS_JMP) and ins.operands:
                if ins.operands[0].type == capstone.x86.X86_OP_IMM and ins.imm_offset > 0:
                    rip_offset = total + ins.imm_offset
            total += ins.size
            if total >= min_bytes:
                break
        if total < min_bytes:
            raise RuntimeError(f"Failed to disassemble >= {min_bytes} bytes at 0x{start_rva:x}")
        return (code[:total], rip_offset)

    def disasm_range(self, start_rva: int, size: int) -> list[capstone.CsInsn]:
        code = self.read_rva(start_rva, size)
        if not code:
            return []
        return list(self._cs.disasm(code, start_rva))

    def disasm_function(self, start_rva: int, max_bytes: int = 0x40000) -> list[capstone.CsInsn]:
        begin, end = self.function_bounds(start_rva)
        size = min(end - begin, max_bytes)
        if size <= 0:
            return []
        return self.disasm_range(begin, size)
