"""Writes a synthetic POSTAL 2 texture package (.utx) and a static mesh package (.usx) that uses it.

Layout (like a game install): <root>/Textures/TestTex.utx and <root>/StaticMeshes/TestMeshes.usx.
The texture package holds one texture per supported format plus Shader, Combiner, FinalBlend,
TexScaler, ConstantColor, VertexColor and MaterialSwitch materials; the mesh package has one quad per
material, a texture embedded in the mesh package itself, and a reference to a package that doesn't
exist. Pixel data comes from the add-on's own encoder, so the expected images are exact.
"""

from pathlib import Path

import numpy as np

from usx_fixture import PackageWriter, _static_mesh, compact, f32, i32, to_unreal

TYPE_BYTE, TYPE_INT, TYPE_BOOL, TYPE_FLOAT, TYPE_OBJECT, TYPE_ARRAY, TYPE_STRUCT = 1, 2, 3, 4, 5, 9, 10
SIZE_CODES = {1: 0, 2: 1, 4: 2, 12: 3, 16: 4}


def prop(w: PackageWriter, name: str, type_code: int, data: bytes = b'', struct_name: str = '',
         array_index: int = 0) -> bytes:
    out = compact(w.name(name))
    if type_code == TYPE_BOOL:
        return out + bytes([TYPE_BOOL | (0x80 if data else 0)])
    code = SIZE_CODES.get(len(data), 5)
    out += bytes([type_code | (code << 4) | (0x80 if array_index else 0)])
    if type_code == TYPE_STRUCT:
        out += compact(w.name(struct_name))
    if code == 5:
        out += bytes([len(data)])
    if array_index:
        out += bytes([array_index])          # static array element (index < 128)
    return out + data


def byte_prop(w, name, value):
    return prop(w, name, TYPE_BYTE, bytes([value]))


def int_prop(w, name, value):
    return prop(w, name, TYPE_INT, i32(value))


def float_prop(w, name, value):
    return prop(w, name, TYPE_FLOAT, f32(value))


def bool_prop(w, name, value=True):
    return prop(w, name, TYPE_BOOL, b'\x01' if value else b'')


def object_prop(w, name, ref):
    return prop(w, name, TYPE_OBJECT, compact(ref))


def color_prop(w, name, r, g, b, a):
    return prop(w, name, TYPE_STRUCT, bytes((b, g, r, a)), 'Color')   # script order B, G, R, A


def none(w):
    return compact(w.name('None'))


FORMAT_CODES = {'P8': 0, 'DXT1': 3, 'RGBA8': 5, 'DXT5': 8}


def texture_export(w, fmt, mips, extra=b''):
    """Build function for a Texture export. mips: [(width, height, data)]."""
    width, height = mips[0][0], mips[0][1]

    def build(offset):
        head = (byte_prop(w, 'Format', FORMAT_CODES[fmt]) + int_prop(w, 'USize', width) + int_prop(w, 'VSize', height)
                + byte_prop(w, 'UBits', width.bit_length() - 1) + byte_prop(w, 'VBits', height.bit_length() - 1)
                + extra + none(w))
        body = compact(len(mips))
        for mw, mh, data in mips:
            count = compact(len(data))
            end = offset + len(head) + len(body) + 4 + len(count) + len(data)
            body += i32(end) + count + data + i32(mw, mh) + bytes([mw.bit_length() - 1, mh.bit_length() - 1])
        return head + body
    return build


def _pattern(width, height, seed, alpha='opaque'):
    """Deterministic RGBA test image (uint8, top row first)."""
    y, x = np.mgrid[0:height, 0:width]
    r = (x * 255 // max(1, width - 1))
    g = (y * 255 // max(1, height - 1))
    b = ((x * 37 + y * 91 + seed * 53) % 256)
    if alpha == 'opaque':
        a = np.full_like(r, 255)
    elif alpha == 'smooth':
        a = (x + y) * 255 // max(1, width + height - 2)
    else:
        a = np.where((x + y) % 3 == 0, 0, 255)
    return np.dstack((r, g, b, a)).astype(np.uint8)


def write_fixture(root, bcn) -> dict:
    """Write both packages under `root`; returns expected values (decoded pixels per texture path...)."""
    root = Path(root)
    (root / 'Textures').mkdir(parents=True, exist_ok=True)
    (root / 'StaticMeshes').mkdir(parents=True, exist_ok=True)
    expected = {'pixels': {}}

    # --- Textures/TestTex.utx --------------------------------------------------------------------
    w = PackageWriter()
    engine = w.add_import('Core', 'Package', 0, 'Engine')
    core = w.add_import('Core', 'Package', 0, 'Core')
    cls = {name: w.add_import('Core', 'Class', engine if name != 'Package' else core, name)
           for name in ('Texture', 'Palette', 'Shader', 'Combiner', 'FinalBlend', 'TexScaler', 'ConstantColor',
                        'VertexColor', 'MaterialSwitch', 'Cubemap', 'WetTexture', 'TexCoordSource', 'Package')}
    walls = w.add_export(cls['Package'], 0, 'Walls', lambda off: none(w))

    # Brick: DXT1, 8x8 with its mip chain.
    brick_src = _pattern(8, 8, 1)
    brick_mips = [(8, 8, bcn.encode_dxt(brick_src, 'DXT1')), (4, 4, bcn.encode_dxt(brick_src[::2, ::2], 'DXT1')),
                  (2, 2, bcn.encode_dxt(brick_src[::4, ::4], 'DXT1')), (1, 1, bcn.encode_dxt(brick_src[:1, :1], 'DXT1'))]
    brick = w.add_export(cls['Texture'], walls, 'Brick', texture_export(w, 'DXT1', brick_mips))
    expected['pixels']['TestTex.Walls.Brick'] = bcn.decode_dxt(brick_mips[0][2], 8, 8, 'DXT1')

    # Glass: DXT5 with smooth alpha, bAlphaTexture.
    glass_data = bcn.encode_dxt(_pattern(4, 4, 2, 'smooth'), 'DXT5')
    glass = w.add_export(cls['Texture'], walls, 'Glass',
                         texture_export(w, 'DXT5', [(4, 4, glass_data)], bool_prop(w, 'bAlphaTexture')))
    expected['pixels']['TestTex.Walls.Glass'] = bcn.decode_dxt(glass_data, 4, 4, 'DXT5')

    # Grate: P8 masked (palette index 0 transparent).
    palette = [(i, 255 - i, i // 2, 255) for i in range(256)]
    pal = w.add_export(cls['Palette'], 0, 'GratePal', lambda off: (
        none(w) + compact(256) + b''.join(bytes(c) for c in palette)))
    indices = bytes([0, 10, 20, 30, 40, 0, 60, 70, 80, 90, 0, 110, 120, 130, 140, 0])
    grate = w.add_export(cls['Texture'], 0, 'Grate', texture_export(
        w, 'P8', [(4, 4, indices)], object_prop(w, 'Palette', pal) + bool_prop(w, 'bMasked')))
    grate_px = np.array([palette[i] for i in indices], dtype=np.uint8).reshape(4, 4, 4)
    grate_px[..., 3] = np.where(np.frombuffer(indices, dtype=np.uint8).reshape(4, 4) == 0, 0, 255)
    expected['pixels']['TestTex.Grate'] = grate_px

    # Skin: RGBA8 (stored B, G, R, A), clamped in U.
    skin_src = _pattern(4, 4, 3)
    skin = w.add_export(cls['Texture'], 0, 'Skin', texture_export(
        w, 'RGBA8', [(4, 4, skin_src[..., [2, 1, 0, 3]].tobytes())], byte_prop(w, 'UClampMode', 1)))
    expected['pixels']['TestTex.Skin'] = skin_src

    shaders = w.add_export(cls['Package'], 0, 'Shaders', lambda off: none(w))
    vc = w.add_export(cls['VertexColor'], shaders, 'VC', lambda off: none(w))
    w.add_export(cls['Shader'], shaders, 'ShaderMat', lambda off: (
        object_prop(w, 'Diffuse', brick) + object_prop(w, 'Opacity', glass) + object_prop(w, 'SelfIllumination', skin)
        + byte_prop(w, 'OutputBlending', 3) + bool_prop(w, 'TwoSided') + none(w)))
    w.add_export(cls['Combiner'], shaders, 'CombMat', lambda off: (
        object_prop(w, 'Material1', skin) + object_prop(w, 'Material2', vc) + byte_prop(w, 'CombineOperation', 2)
        + byte_prop(w, 'AlphaOperation', 3) + none(w)))
    w.add_export(cls['FinalBlend'], shaders, 'BlendMat', lambda off: (
        object_prop(w, 'Material', grate) + bool_prop(w, 'AlphaTest') + byte_prop(w, 'AlphaRef', 100)
        + bool_prop(w, 'TwoSided') + none(w)))
    w.add_export(cls['TexScaler'], shaders, 'ScaledMat', lambda off: (
        object_prop(w, 'Material', brick) + float_prop(w, 'UScale', 2.0) + float_prop(w, 'VScale', 4.0)
        + float_prop(w, 'UOffset', 0.25) + float_prop(w, 'VOffset', 0.5) + none(w)))
    w.add_export(cls['ConstantColor'], shaders, 'ConstMat', lambda off: (
        color_prop(w, 'Color', 255, 128, 0, 255) + none(w)))
    switch_array = compact(2) + compact(brick) + compact(skin)
    w.add_export(cls['MaterialSwitch'], shaders, 'SwitchMat', lambda off: (
        prop(w, 'Materials', TYPE_ARRAY, switch_array) + int_prop(w, 'Current', 1) + none(w)))
    # Cubemap: pixels in Faces[6] (a static array), none of its own.
    w.add_export(cls['Cubemap'], shaders, 'CubeMat', lambda off: (
        b''.join(prop(w, 'Faces', TYPE_OBJECT, compact(brick), array_index=i) for i in range(6))
        + byte_prop(w, 'Format', 3) + int_prop(w, 'USize', 8) + int_prop(w, 'VSize', 8) + none(w) + compact(0)))
    # Procedural texture (Fire.WetTexture): an empty mip, drawn at run time from SourceTexture.
    w.add_export(cls['WetTexture'], shaders, 'WetMat', texture_export(
        w, 'P8', [(4, 4, b'')], object_prop(w, 'SourceTexture', skin) + object_prop(w, 'Palette', pal)))
    w.add_export(cls['TexCoordSource'], shaders, 'UV2Mat', lambda off: (
        object_prop(w, 'Material', brick) + int_prop(w, 'SourceChannel', 1) + none(w)))
    w.add_export(cls['FinalBlend'], shaders, 'GlowMat', lambda off: (
        object_prop(w, 'Material', skin) + byte_prop(w, 'FrameBufferBlending', 4) + none(w)))
    w.write(root / 'Textures' / 'TestTex.utx')

    # --- StaticMeshes/TestMeshes.usx -----------------------------------------------------------
    m = PackageWriter()
    engine = m.add_import('Core', 'Package', 0, 'Engine')
    core = m.add_import('Core', 'Package', 0, 'Core')
    mcls = {name: m.add_import('Core', 'Class', engine if name != 'Package' else core, name)
            for name in ('StaticMesh', 'Texture', 'Package')}
    tex_pkg = m.add_import('Core', 'Package', 0, 'TestTex')
    m_walls = m.add_import('Core', 'Package', tex_pkg, 'Walls')
    m_shaders = m.add_import('Core', 'Package', tex_pkg, 'Shaders')
    refs = {
        'SM_Brick': m.add_import('Engine', 'Texture', m_walls, 'Brick'),
        'SM_Shader': m.add_import('Engine', 'Shader', m_shaders, 'ShaderMat'),
        'SM_Comb': m.add_import('Engine', 'Combiner', m_shaders, 'CombMat'),
        'SM_Blend': m.add_import('Engine', 'FinalBlend', m_shaders, 'BlendMat'),
        'SM_Scaled': m.add_import('Engine', 'TexScaler', m_shaders, 'ScaledMat'),
        'SM_Const': m.add_import('Engine', 'ConstantColor', m_shaders, 'ConstMat'),
        'SM_Switch': m.add_import('Engine', 'MaterialSwitch', m_shaders, 'SwitchMat'),
        'SM_Cube': m.add_import('Engine', 'Cubemap', m_shaders, 'CubeMat'),
        'SM_UV2': m.add_import('Engine', 'TexCoordSource', m_shaders, 'UV2Mat'),
        'SM_Glow': m.add_import('Engine', 'FinalBlend', m_shaders, 'GlowMat'),
        'SM_Wet': m.add_import('Fire', 'WetTexture', m_shaders, 'WetMat'),
        'SM_Missing': m.add_import('Engine', 'Texture', m.add_import('Core', 'Package', 0, 'MissingPkg'), 'Nothing'),
    }
    misc = m.add_export(mcls['Package'], 0, 'Misc', lambda off: none(m))
    local_src = _pattern(4, 4, 4)
    refs['SM_Local'] = m.add_export(mcls['Texture'], misc, 'LocalTex', texture_export(
        m, 'RGBA8', [(4, 4, local_src[..., [2, 1, 0, 3]].tobytes())]))
    expected['pixels']['TestMeshes.Misc.LocalTex'] = local_src

    quad = [(-5.0, -5.0, 0.0), (5.0, -5.0, 0.0), (5.0, 5.0, 0.0), (-5.0, 5.0, 0.0)]
    raw = [([to_unreal(quad[i]) for i in corners], [[(quad[i][0] / 10, quad[i][1] / 10) for i in corners]],
            [(255, 255, 255, 255)] * 3, 0, 1) for corners in ((0, 1, 2), (0, 2, 3))]
    render = ([to_unreal(p) for p in quad], [(0.0, 0.0, 1.0)] * 4, [(255, 255, 255, 255)] * 4,
              [[(p[0] / 10, p[1] / 10) for p in quad]], [0, 1, 2, 0, 2, 3], [(0, 0, 3, 2, 2)])
    for name, ref in refs.items():
        m.add_export(mcls['StaticMesh'], 0, name,
                     lambda off, ref=ref: _static_mesh(m, off, [ref], [], raw, render, 0))
    m.write(root / 'StaticMeshes' / 'TestMeshes.usx')
    expected['meshes'] = list(refs)
    return expected

