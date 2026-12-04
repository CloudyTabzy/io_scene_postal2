"""Unreal Engine 2 package container: header, name/import/export tables, tagged properties."""

import struct
from dataclasses import dataclass, field
from pathlib import Path

PACKAGE_TAG = 0x9E2A83C1


class PackageError(Exception):
    pass


class Reader:
    """Little-endian cursor over a bytes object."""

    def __init__(self, data: bytes, pos: int = 0):
        self.data = data
        self.pos = pos

    def read(self, n: int) -> bytes:
        b = self.data[self.pos:self.pos + n]
        if len(b) != n:
            raise PackageError(f'unexpected end of data at offset {self.pos:#x}')
        self.pos += n
        return b

    def u8(self) -> int:
        return self.read(1)[0]

    def u16(self) -> int:
        return struct.unpack('<H', self.read(2))[0]

    def u32(self) -> int:
        return struct.unpack('<I', self.read(4))[0]

    def i32(self) -> int:
        return struct.unpack('<i', self.read(4))[0]

    def f32(self) -> float:
        return struct.unpack('<f', self.read(4))[0]

    def vec3(self) -> tuple:
        return struct.unpack('<3f', self.read(12))

    def index(self) -> int:
        """Compact index: sign bit, continue bit and 6 value bits, then 7 bits per extra byte."""
        b0 = self.u8()
        value = b0 & 0x3F
        if b0 & 0x40:
            shift = 6
            while True:
                b = self.u8()
                value |= (b & 0x7F) << shift
                shift += 7
                if not b & 0x80:
                    break
        return -value if b0 & 0x80 else value

    def fstring(self) -> str:
        n = self.index()
        if n == 0:
            return ''
        if n < 0:
            return self.read(-n * 2).decode('utf-16-le').rstrip('\0')
        return self.read(n).decode('latin-1').rstrip('\0')

    def tarray(self, read_item) -> list:
        return [read_item() for _ in range(self.index())]


@dataclass
class Import:
    class_package: str
    class_name: str
    outer: int
    name: str


@dataclass
class Export:
    index: int          # 1-based, as used by object references
    class_ref: int
    super_ref: int
    outer: int
    name: str
    flags: int
    serial_size: int
    serial_offset: int
    class_name: str = ''
    path: str = ''      # outer chain joined with '.', e.g. "Group.MeshName"

    @property
    def group(self) -> str:
        return self.path.rpartition('.')[0]


@dataclass
class Package:
    path: Path
    data: bytes
    file_version: int
    licensee_version: int
    flags: int
    names: list = field(default_factory=list)
    imports: list = field(default_factory=list)
    exports: list = field(default_factory=list)

    def object_name(self, ref: int) -> str:
        if ref < 0:
            return self.imports[-ref - 1].name
        if ref > 0:
            return self.exports[ref - 1].name
        return 'None'

    def object_path(self, ref: int) -> str:
        """Full object path without the package name ('Group.Name'); imports include their package."""
        parts = []
        while ref:
            if ref < 0:
                item = self.imports[-ref - 1]
            else:
                item = self.exports[ref - 1]
            parts.append(item.name)
            ref = item.outer
        return '.'.join(reversed(parts))

    def export(self, ref: int) -> Export:
        if ref <= 0 or ref > len(self.exports):
            raise PackageError(f'object reference {ref} is not an export')
        return self.exports[ref - 1]

    def export_reader(self, exp: Export) -> Reader:
        return Reader(self.data[exp.serial_offset:exp.serial_offset + exp.serial_size])

    def exports_of_class(self, class_name: str) -> list:
        return [e for e in self.exports if e.class_name == class_name]


def load_package(path) -> Package:
    path = Path(path)
    data = path.read_bytes()
    r = Reader(data)
    if r.u32() != PACKAGE_TAG:
        raise PackageError(f'{path.name} is not an Unreal package')
    file_version, licensee_version = r.u16(), r.u16()
    flags = r.u32()
    name_count, name_offset = r.i32(), r.i32()
    export_count, export_offset = r.i32(), r.i32()
    import_count, import_offset = r.i32(), r.i32()
    pkg = Package(path, data, file_version, licensee_version, flags)

    r.pos = name_offset
    for _ in range(name_count):
        pkg.names.append(r.fstring())
        r.u32()  # name flags

    r.pos = import_offset
    for _ in range(import_count):
        class_package, class_name = r.index(), r.index()
        outer = r.i32()
        name = r.index()
        pkg.imports.append(Import(pkg.names[class_package], pkg.names[class_name], outer, pkg.names[name]))

    r.pos = export_offset
    for i in range(export_count):
        class_ref, super_ref = r.index(), r.index()
        outer = r.i32()
        name = r.index()
        obj_flags = r.u32()
        serial_size = r.index()
        serial_offset = r.index() if serial_size > 0 else 0
        pkg.exports.append(Export(i + 1, class_ref, super_ref, outer, pkg.names[name], obj_flags,
                                  serial_size, serial_offset))

    for exp in pkg.exports:
        exp.class_name = pkg.object_name(exp.class_ref) if exp.class_ref else 'Class'
        exp.path = pkg.object_path(exp.index)
    return pkg


# --- Tagged properties -------------------------------------------------------------------

PROPERTY_TYPES = {
    1: 'Byte', 2: 'Int', 3: 'Bool', 4: 'Float', 5: 'Object', 6: 'Name', 7: 'String', 8: 'Class',
    9: 'Array', 10: 'Struct', 11: 'Vector', 12: 'Rotator', 13: 'Str', 14: 'Map', 15: 'FixedArray',
}


@dataclass
class Property:
    name: str
    type: str
    size: int
    array_index: int = 0
    struct_name: str = ''
    bool_value: bool = False
    data: bytes = b''


def read_properties(r: Reader, pkg: Package) -> list:
    """Read a tagged property list up to and including the terminating 'None'."""
    props = []
    while True:
        name = pkg.names[r.index()]
        if name == 'None':
            return props
        info = r.u8()
        prop_type = PROPERTY_TYPES.get(info & 0x0F, f'Unknown{info & 0x0F}')
        size_code = (info >> 4) & 7
        is_array = bool(info & 0x80)
        struct_name = pkg.names[r.index()] if prop_type == 'Struct' else ''
        if size_code < 5:
            size = (1, 2, 4, 12, 16)[size_code]
        else:
            size = (r.u8, r.u16, r.i32)[size_code - 5]()
        array_index = 0
        if is_array and prop_type != 'Bool':
            b = r.u8()
            if b < 0x80:
                array_index = b
            elif b & 0xC0 == 0x80:
                array_index = ((b & 0x7F) << 8) | r.u8()
            else:
                array_index = ((b & 0x3F) << 24) | (r.u8() << 16) | (r.u8() << 8) | r.u8()
        prop = Property(name, prop_type, size, array_index, struct_name)
        if prop_type == 'Bool':
            prop.bool_value = is_array
        else:
            prop.data = r.read(size)
        props.append(prop)
