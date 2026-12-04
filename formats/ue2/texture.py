"""POSTAL 2 textures (UTexture) and palettes (UPalette) from a package, as plain data.

Layout (package version 118): tagged properties, then the mip array. Each mip is a lazy byte array (an
absolute end offset, a compact count, the bytes), i32 USize, i32 VSize, u8 UBits, u8 VBits. Palettes
are a colour array (bytes R, G, B, A). Pixel decoding lives in core/bcn.py.

No Blender dependency.
"""

from dataclasses import dataclass, field

from .package import Export, Package, PackageError, Reader, read_properties

# ETextureFormat values (Engine.BitmapMaterial).
TEXTURE_FORMATS = {
    0: 'P8', 1: 'RGBA7', 2: 'RGB16', 3: 'DXT1', 4: 'RGB8', 5: 'RGBA8', 6: 'NODATA',
    7: 'DXT3', 8: 'DXT5', 9: 'L8', 10: 'G16', 11: 'RRRGGGBBB',
}
SUPPORTED_FORMATS = ('P8', 'DXT1', 'DXT3', 'DXT5', 'RGBA8', 'G16', 'L8')
TEXTURE_CLASSES = ('Texture', 'WetTexture', 'WaveTexture', 'FireTexture', 'IceTexture', 'WaterTexture',
                   'FluidTexture', 'FractalTexture', 'ScriptedTexture', 'ShadowBitmapMaterial')


@dataclass
class Mip:
    width: int
    height: int
    data: bytes


@dataclass
class Texture:
    name: str
    path: str                       # 'Package.Group.Name'
    format: str
    width: int
    height: int
    mips: list = field(default_factory=list)
    palette: list | None = None     # 256 (r, g, b, a) for P8
    masked: bool = False            # bMasked: alpha test (P8: palette index 0 transparent)
    alpha_texture: bool = False     # bAlphaTexture
    two_sided: bool = False
    u_clamp: bool = False           # UClampMode == TC_Clamp
    v_clamp: bool = False

    @property
    def has_alpha(self) -> bool:
        return self.masked or self.alpha_texture


def property_values(pkg: Package, props) -> dict:
    """Decode the simple tagged properties (byte, int, bool, float, object ref, name) to Python values;
    object references stay integer refs. Structs and arrays keep their raw bytes."""
    values = {}
    for p in props:
        r = Reader(p.data)
        if p.type == 'Bool':
            value = p.bool_value
        elif p.type == 'Byte':
            value = p.data[0] if p.data else 0
        elif p.type == 'Int':
            value = r.i32()
        elif p.type == 'Float':
            value = r.f32()
        elif p.type == 'Object':
            value = r.index()
        elif p.type == 'Name':
            value = pkg.names[r.index()]
        else:
            value = p.data
        key = p.name if p.array_index == 0 else f'{p.name}[{p.array_index}]'
        values[key] = value
    return values


def read_palette(pkg: Package, exp: Export) -> list:
    r = pkg.export_reader(exp)
    read_properties(r, pkg)
    colors = []
    for _ in range(r.index()):
        colors.append((r.u8(), r.u8(), r.u8(), r.u8()))
    return colors


def read_texture(pkg: Package, exp: Export, path: str = '') -> Texture:
    r = pkg.export_reader(exp)
    values = property_values(pkg, read_properties(r, pkg))
    fmt = TEXTURE_FORMATS.get(values.get('Format', 0), f'Format{values.get("Format")}')
    mips = []
    for _ in range(r.index()):
        end = r.i32()
        count = r.index()
        data = r.read(count)
        if exp.serial_offset + r.pos != end:
            raise PackageError(f'{exp.name}: mip data ends at {exp.serial_offset + r.pos}, expected {end}')
        width, height = r.i32(), r.i32()
        r.u8(), r.u8()      # UBits, VBits
        mips.append(Mip(width, height, data))
    width = values.get('USize', mips[0].width if mips else 0)
    height = values.get('VSize', mips[0].height if mips else 0)
    palette = None
    palette_ref = values.get('Palette', 0)
    if fmt == 'P8' and palette_ref > 0:
        palette = read_palette(pkg, pkg.export(palette_ref))
    return Texture(exp.name, path or exp.name, fmt, width, height, mips, palette,
                   bool(values.get('bMasked')), bool(values.get('bAlphaTexture')), bool(values.get('bTwoSided')),
                   values.get('UClampMode', 0) == 1, values.get('VClampMode', 0) == 1)
