#!python3
"""Havok 2015/2016/2020 tagfile reader (pure Python) - TagTools-derived.

The EDF5 desert MAD payload = TAG0/SDKV20150100/DATA + TYPE + INDX scopes.
The EDF6 MAD payload = TAG0/SDKV20200100 with the modern hkReflect type
bodies (optbits scheme, hkTagfileReadFormat.cpp::readType).

Object values are read at native memory offsets (byteOffset per member,
byteSize per type, walking the parent chain via allMembers).
Pointers/arrays = item index u32 (0 = null/empty). Item offsets are
DATA-section-relative; add self.dataStart for the absolute payload offset.

EDF6 type body (optbits) format, per hkTagfileReadFormat.cpp::readType:
    typeId VLE, parentTypeId VLE, optbits VLE        (s_optMapping[9], write:379)
    bit0 FORMAT         -> format VLE (hkReflect Format, KIND_MASK=0x1f)
    bit1 SUBTYPE        -> subtypeId VLE (a TYPE ID)
    bit2 VERSION        -> VLE (64-bit capable)
    bit3 SIZE_ALIGN     -> size VLE, align VLE
    bit4 FLAGS          -> VLE (u16)
    bit5 DECLS          -> encoded VLE = numFields | numProperties<<16
                           per field: nameId VLE(u16), flags VLE(u16),
                                      if flags & 0x80 (alignFlag=_DECL_MAX<<1):
                                         alignReq VLE (64-bit),
                                      offset VLE(u16), fieldId VLE
    bit6 INTERFACES     -> count VLE, per: typeId VLE, offset VLE
    bit7 ATTRIBUTE_STRING -> stringId VLE
    bit8 MUTABLE        -> (flag only)
"""
import struct
import sys

from tagvle2015 import read_packed as read_packed_old
from hkvle import vle_read as read_packed_new

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# TagSubType (EDF5 / TagTools)
T_VOID = 0x0
T_INVALID = 0x1
T_BOOL = 0x2
T_STRING = 0x3
T_INT = 0x4
T_FLOAT = 0x5
T_POINTER = 0x6
T_CLASS = 0x7
T_ARRAY = 0x8
T_TUPLE = 0x28
TYPEMASK = 0xFF
IS_SIGNED = 0x200
F32 = 0x1746
I8 = 0x2000
I16 = 0x4000
I32 = 0x8000
I64 = 0x10000

# TagFlag (EDF5)
F_SUBTYPE = 0x1
F_POINTER = 0x2
F_VERSION = 0x4
F_BYTESIZE = 0x8
F_ABSTRACT = 0x10
F_MEMBERS = 0x20
F_INTERFACES = 0x40
F_UNKNOWN = 0x80

# hkReflect Kind (EDF6), hkReflectDefs.h:659
KIND_VOID = 0
KIND_OPAQUE = 1
KIND_BOOL = 2
KIND_STRING = 3
KIND_INT = 4
KIND_FLOAT = 5
KIND_POINTER = 6
KIND_RECORD = 7
KIND_ARRAY = 8
KIND_MASK = 0x1F
FMT_BIG_ENDIAN = 1 << 8
FMT_SIGNED = 1 << 9
FMT_HIDDEN = 1 << 10
FMT_INT_BITS_SHIFT = 10
# EDF6 TBDY optbits (s_optMapping order)
OPT_FORMAT = 0x01
OPT_SUBTYPE = 0x02
OPT_VERSION = 0x04
OPT_SIZE_ALIGN = 0x08
OPT_FLAGS = 0x10
OPT_DECLS = 0x20
OPT_INTERFACES = 0x40
OPT_ATTRIBUTE_STRING = 0x80
OPT_MUTABLE = 0x100
# DECL align flag = _DECL_MAX << 1 = DECL_CUSTOM_SETTER(0x40) << 1
DECL_ALIGN_FLAG = 0x80

INT_FMT = {
    0x2000: "B", 0x4000: "<H", 0x8000: "<I", 0x10000: "<q",
}


def get_format(flags, signed=False):
    for m, f in INT_FMT.items():
        if flags & m:
            return f.lower() if (flags & IS_SIGNED) or signed else f
    return "<I"


class TagMember:
    def __init__(self):
        self.name = ""
        self.flags = 0
        self.byteOffset = 0
        self.typ = None
        self.alignReq = 0


class TagTemplate:
    def __init__(self, name="v", value=0):
        self.name = name
        self.value = value

    @property
    def isInt(self):
        return self.name[0] == "v"

    @property
    def isType(self):
        return self.name[0] == "t"


class TagType:
    def __init__(self, name=""):
        self.name = name
        self.templates = []
        self.parent = None
        self.flags = 1
        self.subTypeFlags = 0
        self.pointer = None
        self.version = 0
        self.byteSize = 0
        self.alignment = 0
        # EDF6 SIZE_ALIGN encodes requested-alignment metadata in the high
        # bits of the second wire value. ``alignment`` is the physical byte
        # alignment; ``requestedAlignEncoded`` preserves that extra metadata.
        self.requestedAlignEncoded = 0
        self.abstractValue = 0
        self.members = []
        self.interfaces = []
        self.hsh = 0
        # EDF6 (hkReflect) fields
        self.isEd6 = False
        self.optbits = 0
        self.format = 0
        self.kind = None      # hkReflect Kind (set when isEd6)
        self.subtype = None   # SUBTYPE opt -> a TagType
        self.attributeId = 0
        self.numProperties = 0

    @property
    def superType(self):
        if self.isEd6:
            # The type itself carries the format/kind; parent types are
            # separate records (their fields are merged via allMembers).
            return self
        if not self.flags & F_SUBTYPE:
            return self.parent.superType
        return self

    @property
    def subType(self):
        return self.subTypeFlags & TYPEMASK

    @property
    def allMembers(self):
        if self.isEd6:
            # parent chain: parent record fields come first (lower offsets)
            p = self.parent
            seen = set()
            chain = []
            while p is not None:
                if id(p) in seen:
                    break
                seen.add(id(p))
                chain.append(p)
                p = p.parent
            for pt in reversed(chain):
                for m in pt.members:
                    yield m
            for m in self.members:
                yield m
            return
        if self.parent:
            for m in self.parent.allMembers:
                yield m
        for m in self.members:
            yield m

    @property
    def tupleSize(self):
        return self.subTypeFlags >> 8


class TagItem:
    def __init__(self):
        self.typ = None
        self.offset = 0
        self.count = 0
        self.isPtr = False
        self.value = None


class TagReader:
    def __init__(self, data: bytes):
        self.d = data
        self.f = 0  # cursor
        self.types = []
        self.items = []
        self.dataOffset = 0
        # The Sandlot wrapper is [u32 BE size]["TAG0"][u32 0x10000040]["SDKV ver\0"][u32]
        # then the HFF scopes DATA / TYPE / INDX.
        # Extract SDK version from the wrapper: "SDKV20150100" or "SDKV20200100" at 0xC
        self.sdkVersion = data[0x10:0x18].decode(errors="replace") if data[0xC:0x10] == b"SDKV" else "?"
        # EDF6 (2020) uses the modern Dlugosz VLE; EDF5 (2015) uses the TagTools VLE
        self.new_vle = self.sdkVersion.startswith("2020") or self.sdkVersion.startswith("2016") or self.sdkVersion.startswith("2021")
        self.f = 0x18
        self._read_root()

    def rp(self, content, pos):
        """Read a packed int from content, returning (value, newpos)."""
        if self.new_vle:
            v, p = read_packed_new(content, pos)
            return v, p
        v, p = read_packed_old(content, pos)
        return v, p

    # -- low-level --
    def read(self, n):
        if self.f + n > len(self.d):
            raise ValueError("EOF")
        v = self.d[self.f:self.f + n]
        self.f += n
        return v

    def readFormat(self, fmt):
        return struct.unpack(fmt, self.read(struct.calcsize(fmt)))[0]

    def readPacked(self):
        b = self.read(1)[0]
        if b & 0x80:
            if b & 0x40:
                if b & 0x20:
                    return (b << 24 | self.read(1)[0] << 16 | self.readFormat(">H")) & 0x7FFFFFF
                return (b << 16 | self.readFormat(">H")) & 0x1FFFFF
            return (b << 8 | self.read(1)[0]) & 0x3FFF
        return b

    # -- sections --
    def section(self, *sigs):
        """Return (signature, content_bytes). Advances past the section.
        Scope size INCLUDES the 8-byte header."""
        start = self.f
        packed = struct.unpack_from(">I", self.d, self.f)[0]
        size = packed & 0x3FFFFFFF
        sig = self.d[self.f + 4:self.f + 8]
        if sig not in sigs:
            raise ValueError(f"invalid signature {sig} expected {sigs}")
        content = self.d[self.f + 8:self.f + size]
        self.f += size
        return sig, content

    def _read_root(self):
        # The Sandlot wrapper is [u32 BE size][TAG0][u32][SDKV ver\0][u32] then
        # the HFF scopes: DATA / TYPE / INDX (SDKV is in the wrapper, not a scope).
        # DATA scope
        self.f = 0x18
        packed = struct.unpack_from(">I", self.d, self.f)[0]
        dsize = packed & 0x3FFFFFFF
        dsig = self.d[self.f + 4:self.f + 8]
        assert dsig == b"DATA", f"expected DATA scope, got {dsig}"
        self.dataStart = self.f + 8
        self.dataContent = self.d[self.dataStart:self.f + dsize]
        self.f += dsize
        self._read_type_section()
        self._read_index_section()

    def _read_type_section(self):
        # TYPE is a BRANCH: parse its children within its content
        sig, c = self.section(b"TYPE", b"TCRF")
        if sig == b"TCRF":
            raise ValueError("compendium not supported")
        pos = 0
        typeStrings = []
        fieldStrings = []

        def peek():
            nonlocal pos
            if pos + 8 > len(c):
                return None
            packed = struct.unpack_from(">I", c, pos)[0]
            size = packed & 0x3FFFFFFF
            s = c[pos + 4:pos + 8]
            return s, size, pos

        while True:
            hdr = peek()
            if hdr is None or hdr[0] not in (b"TPTR", b"TSTR", b"TNAM", b"TNA1", b"FSTR",
                                             b"TBOD", b"TBDY", b"THSH", b"TPAD",
                                             b"TPRO", b"TPHS", b"TST1", b"FST1", b"TBDY",
                                             b"AST1", b"TSEQ", b"TSHA"):
                break
            s, size, pos = hdr
            content = c[pos + 8:pos + size]
            pos += size
            if s == b"TPTR":
                continue
            if s == b"TSTR" or s == b"TST1":
                # NUL-terminated strings, NO leading count (SDK readStrings)
                typeStrings = [x.decode(errors="replace") for x in content.split(b"\0")]
            elif s in (b"TNAM", b"TNA1"):
                p = 0
                typeCount, p = self.rp(content, p)
                self.types = [TagType() for _ in range(typeCount)]
                self.types[0] = None
                for typ in self.types[1:]:
                    ni, p = self.rp(content, p)
                    typ.name = typeStrings[ni] if 0 <= ni < len(typeStrings) else f"<str{ni}>"
                    npar, p = self.rp(content, p)
                    for _ in range(npar or 0):
                        tni, p = self.rp(content, p)
                        tval, p = self.rp(content, p)
                        t = TagTemplate(typeStrings[tni] if 0 <= tni < len(typeStrings) else f"<str{tni}>", tval)
                        if t.isType:
                            t.value = self.types[t.value]
                        typ.templates.append(t)
            elif s == b"FSTR" or s == b"FST1":
                # NUL-terminated strings, NO leading count (SDK readStrings)
                fieldStrings = [x.decode(errors="replace") for x in content.split(b"\0")]
            elif s in (b"TBOD", b"TBDY"):
                p = 0
                if self.new_vle:
                    self._read_type_bodies_ed6(content, p, fieldStrings)
                else:
                    self._read_type_bodies_2015(content, p, fieldStrings)
            elif s == b"THSH":
                p = 0
                nh, p = self.rp(content, p)
                for _ in range(nh or 0):
                    ti, p = self.rp(content, p)
                    self.types[ti].hsh = struct.unpack_from("<I", content, p)[0]
                    p += 4

    def _read_type_bodies_2015(self, content, p, fieldStrings):
        """EDF5/2015 scheme: TagFlags enum per body (TagTools format)."""
        while p < len(content):
            typeIndex, p = self.rp(content, p)
            if typeIndex == 0:
                break
            typ = self.types[typeIndex]
            pid, p = self.rp(content, p)
            typ.parent = self.types[pid] if 0 < pid < len(self.types) else None
            typ.flags, p = self.rp(content, p)
            if typ.flags & F_SUBTYPE:
                typ.subTypeFlags, p = self.rp(content, p)
            if typ.flags & F_POINTER and typ.subTypeFlags & 0xF >= 6:
                tid, p = self.rp(content, p)
                typ.pointer = self.types[tid] if 0 < tid < len(self.types) else None
            if typ.flags & F_VERSION:
                typ.version, p = self.rp(content, p)
            if typ.flags & F_BYTESIZE:
                typ.byteSize, p = self.rp(content, p)
                typ.alignment, p = self.rp(content, p)
            if typ.flags & F_ABSTRACT:
                typ.abstractValue, p = self.rp(content, p)
            if typ.flags & F_MEMBERS:
                nm, p = self.rp(content, p)
                for _ in range(nm or 0):
                    m = TagMember()
                    mni, p = self.rp(content, p)
                    m.name = fieldStrings[mni]
                    m.flags, p = self.rp(content, p)
                    m.byteOffset, p = self.rp(content, p)
                    mti, p = self.rp(content, p)
                    m.typ = self.types[mti] if 0 < mti < len(self.types) else None
                    typ.members.append(m)
            if typ.flags & F_INTERFACES:
                ni, p = self.rp(content, p)
                for _ in range(ni or 0):
                    ti, p = self.rp(content, p)
                    off, p = self.rp(content, p)
                    typ.interfaces.append((self.types[ti] if 0 < ti < len(self.types) else None, off))
            if typ.flags & F_UNKNOWN:
                raise ValueError("flag 0x80")

    def _read_type_bodies_ed6(self, content, p, fieldStrings):
        """EDF6/2020 scheme: optbits bitmask over s_optMapping (SDK readType).
        Loop stops at 0x00 padding (handleTypeBodyImpl)."""
        while p < len(content) and content[p] != 0:
            typeIndex, p = self.rp(content, p)
            if typeIndex == 0:
                break
            typ = self.types[typeIndex]
            typ.isEd6 = True
            pid, p = self.rp(content, p)
            typ.parent = self.types[pid] if 0 < pid < len(self.types) else None
            typ.optbits, p = self.rp(content, p)
            if typ.optbits & OPT_FORMAT:
                typ.format, p = self.rp(content, p)
                typ.kind = typ.format & KIND_MASK
            if typ.optbits & OPT_SUBTYPE:
                sid, p = self.rp(content, p)
                typ.subtype = self.types[sid] if 0 < sid < len(self.types) else None
            if typ.optbits & OPT_VERSION:
                typ.version, p = self.rp(content, p)
            if typ.optbits & OPT_SIZE_ALIGN:
                typ.byteSize, p = self.rp(content, p)
                raw_align, p = self.rp(content, p)
                typ.alignment = raw_align & 0xFFF
                typ.requestedAlignEncoded = raw_align >> 12
            if typ.optbits & OPT_FLAGS:
                typ.flags, p = self.rp(content, p)
            if typ.optbits & OPT_DECLS:
                encoded, p = self.rp(content, p)
                numFields = encoded & 0xFFFF
                numProperties = encoded >> 16
                typ.numProperties = numProperties
                for _ in range(numFields):
                    m = TagMember()
                    mni, p = self.rp(content, p)
                    m.name = fieldStrings[mni]
                    m.flags, p = self.rp(content, p)
                    if m.flags & DECL_ALIGN_FLAG:
                        m.alignReq, p = self.rp(content, p)
                    m.byteOffset, p = self.rp(content, p)
                    mti, p = self.rp(content, p)
                    m.typ = self.types[mti] if 0 < mti < len(self.types) else None
                    typ.members.append(m)
                # numProperties placeholders are NOT serialized
            if typ.optbits & OPT_INTERFACES:
                ni, p = self.rp(content, p)
                for _ in range(ni or 0):
                    ti, p = self.rp(content, p)
                    off, p = self.rp(content, p)
                    typ.interfaces.append((self.types[ti] if 0 < ti < len(self.types) else None, off))
            if typ.optbits & OPT_ATTRIBUTE_STRING:
                typ.attributeId, p = self.rp(content, p)
            # OPT_MUTABLE: flag only, nothing to read

    def _read_index_section(self):
        sig, content = self.section(b"INDX")
        # children: ITEM / PTCH within content
        pos = 0
        while pos + 8 <= len(content):
            packed = struct.unpack_from(">I", content, pos)[0]
            size = packed & 0x3FFFFFFF
            s = content[pos + 4:pos + 8]
            if s not in (b"ITEM", b"PTCH"):
                break
            c = content[pos + 8:pos + size]
            pos += size
            if s == b"ITEM":
                p = 0
                while p + 12 <= len(c):
                    flag, offset, count = struct.unpack_from("<3I", c, p)
                    p += 12
                    item = TagItem()
                    if (flag & 0xFFFFFF) < len(self.types):
                        item.typ = self.types[flag & 0xFFFFFF]
                    else:
                        item.typ = None
                    item.isPtr = bool(flag & 0x10000000)
                    item.offset = offset
                    item.count = count
                    self.items.append(item)

    # -- object reading --
    def _fmt_ed6(self, format):
        kind = format & KIND_MASK
        if kind in (KIND_INT, KIND_BOOL):
            nb = format >> FMT_INT_BITS_SHIFT
            size = (nb + 7) >> 3
            signed = format & FMT_SIGNED
            fmts = {1: "<b" if signed else "<B",
                    2: "<h" if signed else "<H",
                    4: "<i" if signed else "<I",
                    8: "<q" if signed else "<Q"}
            return fmts.get(size, "<I")
        if kind == KIND_FLOAT:
            exp = (format >> 11) & 0x1F
            sig = (format >> 16) & 0xFF
            hidden = (format >> FMT_INT_BITS_SHIFT) & 1
            size = (hidden + exp + sig + 7) // 8
            return {4: "<f", 8: "<d"}.get(size, "<f")
        return None

    def readObject(self, typ, offset):
        """Read an object of type at ABSOLUTE payload offset."""
        if typ is None:
            return None
        if typ.isEd6:
            return self.readObjectEd6(typ, offset)
        t = typ.superType
        sub = t.subType
        if sub == T_BOOL:
            return self.readAt(offset, "<B") > 0
        if sub == T_STRING:
            ptr = self.readAt(offset, "<I")
            if ptr == 0:
                return ""
            item = self.items[ptr]
            if item.value is None:
                vals = []
                for x in range(item.count):
                    vals.append(chr(self.readAt(self.dataStart + item.offset + x, "<B")))
                item.value = "".join(vals)
            return item.value
        if sub == T_INT:
            fmt = get_format(t.subTypeFlags)
            return self.readAt(offset, fmt)
        if sub == T_FLOAT:
            return self.readAt(offset, "<f")
        if sub == T_POINTER:
            idx = self.readAt(offset, "<I")
            if idx == 0:
                return None
            return self.readItemValue(idx)
        if sub == T_CLASS:
            return {m.name: self.readObject(m.typ, offset + m.byteOffset)
                    for m in t.allMembers}
        if sub == T_ARRAY:
            idx = self.readAt(offset, "<I")
            if idx == 0:
                return []
            return self.readItemValue(idx)
        if sub == T_TUPLE:
            return tuple(self.readObject(t.pointer, offset + x * t.pointer.superType.byteSize)
                         for x in range(t.tupleSize))
        return None

    def readObjectEd6(self, typ, offset):
        """Read an EDF6 (hkReflect) object at ABSOLUTE payload offset."""
        k = typ.kind
        if k == KIND_VOID:
            return None
        if k == KIND_OPAQUE:
            return None
        if k == KIND_BOOL:
            fmt = self._fmt_ed6(typ.format)
            return self.readAt(offset, fmt) != 0
        if k == KIND_STRING:
            idx = self.readAt(offset, "<I")
            if idx == 0:
                return ""
            return self.readStringItem(idx)
        if k in (KIND_INT, KIND_FLOAT):
            return self.readAt(offset, self._fmt_ed6(typ.format))
        if k == KIND_POINTER:
            idx = self.readAt(offset, "<I")
            if idx == 0:
                return None
            return self.readItemValue(idx)
        if k == KIND_ARRAY:
            fixed = typ.format >> 8
            if fixed:
                # fixed-count array: elements inline
                el = typ.subtype
                return [self.readObject(el, offset + x * el.byteSize) for x in range(fixed)]
            idx = self.readAt(offset, "<I")
            if idx == 0:
                return []
            return self.readItemValue(idx)
        if k == KIND_RECORD:
            return {m.name: self.readObject(m.typ, offset + m.byteOffset)
                    for m in typ.allMembers}
        return None

    def readStringItem(self, index):
        item = self.items[index]
        if item.value is None:
            vals = []
            base = self.dataStart + item.offset
            for x in range(item.count):
                vals.append(chr(self.readAt(base + x, "<B")))
            item.value = "".join(vals)
        return item.value

    def readAt(self, offset, fmt):
        size = struct.calcsize(fmt)
        return struct.unpack_from(fmt, self.d, offset)[0]

    def readItemValue(self, index):
        item = self.items[index]
        if item.value is None:
            vals = []
            bs = 1
            if item.typ is not None:
                bs = item.typ.superType.byteSize or 1
            base = self.dataStart + item.offset
            for x in range(item.count):
                vals.append(self.readObject(item.typ, base + x * bs))
            item.value = vals
        return item.value[0] if len(item.value) == 1 else item.value

    def getObject(self, index):
        item = self.items[index + 1]
        if item.typ is None:
            return None
        return self.readItemValue(index + 1)


def load_mad_payload(mad_path):
    d = open(mad_path, "rb").read()
    hdr = struct.unpack_from("<9I", d, 0)
    tbl = 0x14 + hdr[5]
    no, addr, size, u1, u2, u3 = struct.unpack_from("<6i", d, tbl)
    return d[addr:addr + size]



# Historical hard-coded self-test removed from canonical copy.
