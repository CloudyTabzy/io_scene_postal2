"""Texture test: pixel codecs, DDS files, texture/material import and DDS export.

Run:
    blender -b --factory-startup --python-exit-code 1 --python tests/texture_test.py
    blender -b --factory-startup --python-exit-code 1 --python tests/texture_test.py -- --packages DIR

--packages (or the POSTAL2_TEXTURES environment variable) points at a folder of the game's .utx files on
your own machine; every texture in it is then read and decoded. Game files never belong in this repository.
"""

import argparse
import importlib
import os
import struct
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

import bpy
import numpy as np

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

PACKAGE = REPO.name
FAILURES = []


def check(condition, message):
    if not condition:
        FAILURES.append(message)
        print(f'  [FAIL] {message}')
    return condition


def module(name):
    return sys.modules[f'{PACKAGE}.{name}']


def psnr(a, b):
    mse = ((a.astype(np.float64) - b.astype(np.float64)) ** 2).mean()
    return 99.0 if mse == 0 else 10 * np.log10(255 ** 2 / mse)


def reset():
    for datablocks in (bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.images, bpy.data.collections):
        for datablock in list(datablocks):
            datablocks.remove(datablock)
    bpy.context.view_layer.update()


def image_pixels(image):
    """Top-down uint8 RGBA of a Blender image."""
    w, h = image.size
    px = np.empty(w * h * 4, dtype=np.float32)
    image.pixels.foreach_get(px)
    return np.floor(px.reshape(h, w, 4)[::-1] * 255 + 0.5).astype(np.uint8)


def new_image(name, rgba, float_buffer=False):
    h, w = rgba.shape[:2]
    image = bpy.data.images.new(name, w, h, alpha=True, float_buffer=float_buffer)
    image.pixels.foreach_set((rgba[::-1].astype(np.float32) / 255).ravel())
    image.update()
    return image


def pattern(width, height, seed=0, alpha='opaque'):
    y, x = np.mgrid[0:height, 0:width]
    rng = np.random.default_rng(seed)
    noise = rng.integers(0, 24, size=(height, width, 3))
    base = np.dstack((x * 255 // max(1, width - 1), y * 255 // max(1, height - 1),
                      (128 + 100 * np.sin(x / 5.0) * np.cos(y / 7.0)).astype(int)))
    rgb = np.clip(base + noise - 12, 0, 255)
    if alpha == 'opaque':
        a = np.full((height, width), 255)
    elif alpha == 'smooth':
        a = (x + y) * 255 // max(1, width + height - 2)
    else:
        a = np.where(((x // 3) + (y // 3)) % 2 == 0, 0, 255)
    return np.dstack((rgb, a)).astype(np.uint8)


# --- A model of PostEd's DDS import rules (README: DDS Textures for PostEd) -------------------

def posted_import(data: bytes):
    """(format, width, height, mips [(w, h, bytes)], unread bytes); AssertionError with PostEd's complaint."""
    assert len(data) >= 128 and data[:4] == b'DDS ', 'not a DDS file'
    flags = struct.unpack_from('<I', data, 8)[0]
    assert flags & 0x80000, 'DDSD_LINEARSIZE flag missing'
    fourcc = struct.unpack_from('<I', data, 84)[0]
    assert fourcc & 0xFF == 0x44 and fourcc & 0xFF00 == 0x5800 and fourcc & 0xFF0000 == 0x540000, 'not DXT compressed'
    kind = chr(fourcc >> 24)
    assert kind in '135', f'DXT{kind} is not accepted'
    fmt = 'DXT' + kind
    height, width, count = struct.unpack_from('<II', data, 12) + (struct.unpack_from('<I', data, 28)[0] or 1,)
    remaining, w, h, mips = len(data) - 128, width, height, []
    for _ in range(count):
        size = max(4, w) * max(4, h) // 2 if fmt == 'DXT1' else max(4, w) * max(4, h)
        assert size <= remaining, 'file shorter than its mipmaps (PostEd crashes)'
        mips.append((w, h, size))
        remaining -= size
        w, h = (w + 1) // 2, (h + 1) // 2
    assert width & (width - 1) == 0 and height & (height - 1) == 0, 'dimensions are not powers of two'
    return fmt, width, height, mips, remaining


# --- Codecs ------------------------------------------------------------------------------------

def _bc1(c0, c1, indices):
    bits = sum(int(i) << (2 * k) for k, i in enumerate(indices))
    return struct.pack('<HHI', c0, c1, bits)


def test_decoder():
    bcn = module('core.bcn')
    four = bcn.decode_dxt(_bc1(0xF800, 0x001F, [k % 4 for k in range(16)]), 4, 4, 'DXT1').reshape(16, 4)
    want = [(255, 0, 0, 255), (0, 0, 255, 255), (170, 0, 85, 255), (85, 0, 170, 255)]
    check([tuple(four[k]) for k in range(4)] == want, f'BC1 4-colour palette {four[:4].tolist()}')
    three = bcn.decode_dxt(_bc1(0x001F, 0xF800, [k % 4 for k in range(16)]), 4, 4, 'DXT1').reshape(16, 4)
    want = [(0, 0, 255, 255), (255, 0, 0, 255), (127, 0, 127, 255), (0, 0, 0, 0)]
    check([tuple(three[k]) for k in range(4)] == want, f'BC1 3-colour palette {three[:4].tolist()}')

    alpha = bytes((k * 2) | ((k * 2 + 1) << 4) for k in range(8))
    dxt3 = bcn.decode_dxt(alpha + _bc1(0x001F, 0xF800, [3] * 16), 4, 4, 'DXT3').reshape(16, 4)
    check(dxt3[:, 3].tolist() == [k * 17 for k in range(16)], f'BC2 alpha {dxt3[:, 3].tolist()}')
    check(tuple(dxt3[0, :3]) == (170, 0, 85), f'BC2 colour block uses 4 colours even if c0 <= c1: {dxt3[0]}')

    def bc3(a0, a1):
        bits = sum((k % 8) << (3 * k) for k in range(16))
        block = bytes((a0, a1)) + bits.to_bytes(6, 'little') + _bc1(0xF800, 0x001F, [0] * 16)
        return bcn.decode_dxt(block, 4, 4, 'DXT5').reshape(16, 4)[:8, 3].tolist()
    check(bc3(200, 100) == [200, 100, 186, 171, 157, 143, 129, 114], f'BC3 8-value alpha {bc3(200, 100)}')
    check(bc3(100, 200) == [100, 200, 120, 140, 160, 180, 0, 255], f'BC3 6-value alpha {bc3(100, 200)}')

    palette = [(i, 255 - i, i // 2, 7) for i in range(256)]
    p8 = bcn.decode_texture('P8', bytes([0, 1, 2, 255]), 2, 2, palette, masked=True).reshape(4, 4)
    check(p8.tolist() == [[0, 255, 0, 0], [1, 254, 0, 255], [2, 253, 1, 255], [255, 0, 127, 255]],
          f'P8 masked: palette colours, alpha 255, index 0 transparent: {p8.tolist()}')
    rgba8 = bcn.decode_texture('RGBA8', bytes([10, 20, 30, 40]), 1, 1)
    check(rgba8.ravel().tolist() == [30, 20, 10, 40], f'RGBA8 is stored B, G, R, A: {rgba8.ravel().tolist()}')
    g16 = bcn.decode_texture('G16', struct.pack('<H', 0xABCD), 1, 1)
    check(g16.ravel().tolist() == [0xAB, 0xAB, 0xAB, 255], f'G16 grey {g16.ravel().tolist()}')
    print('[PASS] decoder: BC1/BC2/BC3 blocks, P8, RGBA8, G16' if not FAILURES else '[....] decoder checked')


def _colour_blocks(data, fmt):
    stride = 8 if fmt == 'DXT1' else 16
    raw = np.frombuffer(data, dtype=np.uint8).reshape(-1, stride)[:, stride - 8:]
    c0 = raw[:, 0].astype(np.int32) | (raw[:, 1].astype(np.int32) << 8)
    c1 = raw[:, 2].astype(np.int32) | (raw[:, 3].astype(np.int32) << 8)
    bits = raw[:, 4:8].copy().view('<u4')[:, 0]
    idx = (bits[:, None] >> (np.arange(16, dtype=np.uint32) * 2)) & 3
    return c0, c1, idx


def test_encoder():
    bcn = module('core.bcn')
    failures = len(FAILURES)
    for w, h in ((1, 1), (2, 2), (4, 4), (8, 2), (6, 6), (16, 8)):
        img = pattern(w, h, 1)
        for fmt, size in (('DXT1', 8), ('DXT3', 16), ('DXT5', 16)):
            data = bcn.encode_dxt(img, fmt)
            check(len(data) == ((w + 3) // 4) * ((h + 3) // 4) * size, f'{fmt} {w}x{h}: {len(data)} bytes')

    img = pattern(64, 64, 2)
    for fmt in ('DXT3', 'DXT5'):
        c0, c1, idx = _colour_blocks(bcn.encode_dxt(img, fmt), fmt)
        bad = ~((c0 > c1) | (idx == 0).all(axis=1))
        check(not bad.any(), f'{fmt}: {int(bad.sum())} colour blocks rely on c0 <= c1 (3-colour on some GPUs)')
    dxt1 = bcn.encode_dxt(img, 'DXT1')
    check(bcn.decode_dxt(dxt1, 64, 64, 'DXT1')[..., 3].min() == 255, 'DXT1 opaque image decodes opaque')
    check(bcn.encode_dxt(img, 'DXT1') == dxt1, 'encoding is deterministic')

    rgb_psnr = psnr(img[..., :3], bcn.decode_dxt(dxt1, 64, 64, 'DXT1')[..., :3])
    # Per-pixel noise is the hardest case for 4x4 block formats; 31.9 dB when this was written.
    check(rgb_psnr > 31.0, f'DXT1 quality {rgb_psnr:.1f} dB (want > 31)')
    print(f'  [INFO] DXT1 PSNR on the noisy gradient: {rgb_psnr:.1f} dB')

    cut = pattern(32, 32, 3, 'cutout')
    out = bcn.decode_dxt(bcn.encode_dxt(cut, 'DXT1'), 32, 32, 'DXT1')
    check(np.array_equal(out[..., 3], np.where(cut[..., 3] >= 128, 255, 0)), 'DXT1 cut-out alpha is exact')
    opaque = cut[..., 3] == 255
    check(psnr(cut[..., :3][opaque], out[..., :3][opaque]) > 30.0, 'DXT1 cut-out colour quality')

    for colour in ((200, 100, 50), (0, 0, 0), (255, 255, 255), (13, 77, 201)):
        flat = np.empty((8, 8, 4), dtype=np.uint8)
        flat[...] = (*colour, 255)
        for fmt in ('DXT1', 'DXT5'):
            out = bcn.decode_dxt(bcn.encode_dxt(flat, fmt), 8, 8, fmt).astype(int)
            err = np.abs(out[..., :3] - np.array(colour)).max()
            check(err <= 2 and out[..., 3].min() == 255, f'{fmt} flat {colour}: error {err}')

    smooth = pattern(32, 32, 4, 'smooth')
    a5 = bcn.decode_dxt(bcn.encode_dxt(smooth, 'DXT5'), 32, 32, 'DXT5')[..., 3]
    check(psnr(smooth[..., 3], a5) > 40.0, f'DXT5 smooth alpha {psnr(smooth[..., 3], a5):.1f} dB')
    a3 = bcn.decode_dxt(bcn.encode_dxt(smooth, 'DXT3'), 32, 32, 'DXT3')[..., 3].astype(int)
    check(np.abs(a3 - smooth[..., 3]).max() <= 8, 'DXT3 alpha within one 4-bit step')
    mixed = smooth.copy()
    mixed[::4, ::4, 3] = 0
    mixed[2::4, 2::4, 3] = 255
    am = bcn.decode_dxt(bcn.encode_dxt(mixed, 'DXT5'), 32, 32, 'DXT5')[..., 3]
    check((am[::4, ::4] == 0).all() and (am[2::4, 2::4] == 255).all(), 'DXT5 keeps exact 0 and 255 alpha')
    if len(FAILURES) == failures:
        print('[PASS] encoder: sizes, block invariants, cut-outs, flat colours, quality, alpha modes')


def test_dds_writer():
    writer = module('formats.dds.writer')
    failures = len(FAILURES)
    for fmt in writer.FORMATS:
        for w, h in ((512, 128), (1, 1), (4, 4), (256, 256), (8, 2), (64, 32)):
            img = pattern(w, h, 5)
            for mips in (True, False):
                levels = writer.build_mips(img) if mips else [img]
                data = writer.dds_bytes(levels, fmt)
                try:
                    got_fmt, gw, gh, read, rest = posted_import(data)
                except AssertionError as e:
                    check(False, f'{fmt} {w}x{h}: PostEd would refuse it: {e}')
                    continue
                check((got_fmt, gw, gh) == (fmt, w, h), f'{fmt} {w}x{h}: PostEd reads {got_fmt} {gw}x{gh}')
                check(rest == 0, f'{fmt} {w}x{h}: {rest} bytes PostEd would not read')
                check(len(read) == (len(writer.mip_sizes(w, h)) if mips else 1), f'{fmt} {w}x{h}: mip count')
                header = writer.read_header(data)
                check(header['size'] == 124 and header['pf_size'] == 32 and header['pf_flags'] == 4
                      and header['caps'] & 0x1000 and header['linear_size'] == writer.mip_data_size(fmt, w, h),
                      f'{fmt} {w}x{h}: standard header {header}')
                check(bool(header['flags'] & 0x20000) == (len(levels) > 1), f'{fmt} {w}x{h}: MIPMAPCOUNT flag')

    check(writer.mip_sizes(8, 2) == [(8, 2), (4, 1), (2, 1), (1, 1)], 'mip chain of a non-square size')
    grey = writer.build_mips(np.array([[[0, 0, 0, 255], [255, 255, 255, 255]],
                                       [[0, 0, 0, 255], [255, 255, 255, 255]]], dtype=np.uint8))
    check(grey[1][0, 0].tolist() == [188, 188, 188, 255], f'mips average in linear light: {grey[1][0, 0].tolist()}')
    edge = writer.build_mips(np.array([[[255, 0, 0, 255], [0, 0, 255, 0]],
                                       [[0, 0, 255, 0], [0, 0, 255, 0]]], dtype=np.uint8))
    check(edge[1][0, 0].tolist() == [255, 0, 0, 64], f'transparent pixels do not tint mips: {edge[1][0, 0].tolist()}')

    check(writer.check_size(60, 64)[0] and not writer.check_size(64, 32)[0], 'power-of-two check')
    check(writer.check_size(8192, 8192)[1] and not writer.check_size(4096, 4096)[1], 'oversize warning')
    check([writer.nearest_power_of_two(n, 'NEAREST') for n in (1, 3, 5, 6, 100, 700)] == [1, 4, 4, 8, 128, 512],
          'nearest power of two')
    check(writer.nearest_power_of_two(100, 'UP') == 128 and writer.nearest_power_of_two(100, 'DOWN') == 64,
          'power of two up/down')
    kinds = [writer.alpha_kind(pattern(8, 8, 0, a)) for a in ('opaque', 'cutout', 'smooth')]
    check(kinds == ['OPAQUE', 'CUTOUT', 'SMOOTH'], f'alpha kinds {kinds}')
    check([writer.choose_format(k) for k in kinds] == ['DXT1', 'DXT1', 'DXT5'], 'Auto format choice')
    check(writer.check_texture_name('Текстура')[0] and writer.check_texture_name('a:b')[0]
          and writer.check_texture_name('rock.001')[1] and writer.check_texture_name('Rock_01') == ([], []),
          'texture name checks')
    plan = writer.plan_texture('Leaves', pattern(8, 8, 0, 'smooth'), 'DXT1')
    check(plan.warnings and plan.notes and plan.fmt == 'DXT1', 'DXT1 with smooth alpha warns and hints')
    if len(FAILURES) == failures:
        print('[PASS] DDS writer: PostEd accepts every size/format, standard header, mips, checks')


# --- Import: materials and textures ------------------------------------------------------------

def _nodes(material, kind):
    return [n for n in material.node_tree.nodes if n.type == kind]


def _source(socket):
    return socket.links[0].from_node if socket.is_linked else None


def test_material_import(root, expected):
    importer = module('formats.usx.importer')
    failures = len(FAILURES)
    reset()
    usx = root / 'StaticMeshes' / 'TestMeshes.usx'
    result = importer.import_packages(bpy.context, [usx], importer.UsxImportOptions(arrange_grid=False))
    objs = {o.name: o for o in result.objects}
    check(sorted(objs) == sorted(expected['meshes']), f'meshes {sorted(objs)}')
    mats = {name: obj.data.materials[0] for name, obj in objs.items()}

    def images(name):
        return {n.image['postal2_path']: n for n in _nodes(mats[name], 'TEX_IMAGE') if n.image}

    for path, pixels in expected['pixels'].items():
        found = [i for i in bpy.data.images if i.get('postal2_path') == path]
        check(len(found) == 1, f'{path}: {len(found)} images')
        if found:
            check(np.array_equal(image_pixels(found[0]), pixels), f'{path}: pixels differ from the package')
            check(found[0].packed_file is not None, f'{path}: image packed')

    brick = mats['SM_Brick']
    bsdf = _nodes(brick, 'BSDF_PRINCIPLED')[0]
    check(_source(bsdf.inputs['Base Color']) is not None and brick['postal2_textured'], 'texture material')
    check(images('SM_Brick')['TestTex.Walls.Brick'].extension == 'REPEAT', 'wrapping texture repeats')
    check(brick.surface_render_method == 'DITHERED' and brick.use_backface_culling, 'opaque one-sided texture')

    shader = mats['SM_Shader']
    bsdf = _nodes(shader, 'BSDF_PRINCIPLED')[0]
    imgs = images('SM_Shader')
    check(set(imgs) == {'TestTex.Walls.Brick', 'TestTex.Walls.Glass', 'TestTex.Skin'}, f'shader images {set(imgs)}')
    check(_source(bsdf.inputs['Base Color']) == imgs.get('TestTex.Walls.Brick'), 'Shader Diffuse -> Base Color')
    check(_source(bsdf.inputs['Alpha']) == imgs.get('TestTex.Walls.Glass'), 'Shader Opacity -> Alpha')
    check(_source(bsdf.inputs['Emission Color']) == imgs.get('TestTex.Skin'), 'Shader SelfIllumination -> Emission')
    check(shader.surface_render_method == 'BLENDED' and not shader.use_backface_culling,
          'translucent two-sided Shader')

    comb = mats['SM_Comb']
    mix = _nodes(comb, 'MIX')
    check(len(mix) == 1 and mix[0].blend_type == 'MULTIPLY', 'Combiner multiply -> Mix (Multiply)')
    vcol = _nodes(comb, 'VERTEX_COLOR')
    check(len(vcol) == 1 and vcol[0].layer_name == 'Col', 'VertexColor -> Color Attribute node')
    check('Col' in objs['SM_Comb'].data.color_attributes and comb['postal2_vertex_color'], 'mesh gets the Col layer')
    check(images('SM_Comb')['TestTex.Skin'].extension == 'EXTEND', 'clamped texture extends')
    check(not _nodes(comb, 'BSDF_PRINCIPLED')[0].inputs['Alpha'].is_linked, 'opaque Combiner leaves alpha alone')

    blend = mats['SM_Blend']
    math = _nodes(blend, 'MATH')
    check(len(math) == 1 and math[0].operation == 'GREATER_THAN'
          and abs(math[0].inputs[1].default_value - 100 / 255) < 1e-4, 'FinalBlend AlphaTest/AlphaRef -> clip')
    check(not blend.use_backface_culling, 'FinalBlend TwoSided')

    mapping = _nodes(mats['SM_Scaled'], 'MAPPING')
    check(len(mapping) == 1 and tuple(mapping[0].inputs['Scale'].default_value) == (2.0, 4.0, 1.0)
          and np.allclose(tuple(mapping[0].inputs['Location'].default_value), (0.25, -3.5, 0.0)),
          'TexScaler -> Mapping (V flipped for Blender)')

    const = _nodes(mats['SM_Const'], 'BSDF_PRINCIPLED')[0].inputs['Base Color'].default_value
    check(np.allclose(tuple(const), (1.0, ((128 / 255 + 0.055) / 1.055) ** 2.4, 0.0, 1.0), atol=1e-4),
          f'ConstantColor (B, G, R, A struct) -> linear base colour {tuple(const)}')
    check(set(images('SM_Switch')) == {'TestTex.Skin'}, 'MaterialSwitch follows Current')
    check(set(images('SM_Local')) == {'TestMeshes.Misc.LocalTex'}, 'texture embedded in the mesh package')
    check(set(images('SM_Cube')) == {'TestTex.Walls.Brick'}, 'Cubemap shows its first face')
    check(set(images('SM_Wet')) == {'TestTex.Skin'}, 'procedural texture shows its SourceTexture')
    uv_nodes = _nodes(mats['SM_UV2'], 'UVMAP')
    check(len(uv_nodes) == 1 and uv_nodes[0].uv_map == module('formats.usx.importer').uv_map_name(1),
          f'TexCoordSource channel 1 -> the second imported UV map ({[n.uv_map for n in uv_nodes]})')
    check(not _nodes(brick, 'UVMAP'), 'textures use the default (first) UV map without a node')
    glow = mats['SM_Glow']
    bsdf = _nodes(glow, 'BSDF_PRINCIPLED')[0]
    alpha_from = _source(bsdf.inputs['Alpha'])
    check(glow.surface_render_method == 'BLENDED' and alpha_from is not None and alpha_from.type == 'RGBTOBW'
          and _source(bsdf.inputs['Emission Color']) is not None, 'additive FinalBlend: alpha from brightness, glow')

    missing = mats['SM_Missing']
    check(not _nodes(missing, 'TEX_IMAGE') and not missing['postal2_textured'], 'missing texture: preview colour')
    check(any('MissingPkg' in w for w in result.warnings), f'missing package reported: {result.warnings}')
    check(result.textured_materials == len(expected['meshes']), f'{result.textured_materials} textured materials')

    # Re-import: materials and images are reused, nothing duplicated.
    images_before, materials_before = len(bpy.data.images), len(bpy.data.materials)
    importer.import_packages(bpy.context, [usx], importer.UsxImportOptions(arrange_grid=False))
    check((len(bpy.data.images), len(bpy.data.materials)) == (images_before, materials_before),
          'second import reuses materials and images')

    reset()
    importer.import_packages(bpy.context, [usx], importer.UsxImportOptions(import_textures=False, arrange_grid=False))
    check(not bpy.data.images and all(not m.get('postal2_textured') for m in bpy.data.materials), 'Textures off')

    # A mesh package outside the game layout finds textures only through the extra folders.
    reset()
    elsewhere = root.parent / 'elsewhere'      # no sibling Textures folder
    elsewhere.mkdir(exist_ok=True)
    moved = elsewhere / usx.name
    moved.write_bytes(usx.read_bytes())
    result = importer.import_packages(bpy.context, [moved], importer.UsxImportOptions(arrange_grid=False))
    check(len(bpy.data.images) == 1, f'outside the layout only the embedded texture loads ({len(bpy.data.images)})')
    reset()
    result = importer.import_packages(bpy.context, [moved], importer.UsxImportOptions(
        arrange_grid=False, texture_folders=(root / 'Textures',)))
    check(len(bpy.data.images) == len(expected['pixels']), 'texture folder from the preferences')
    if len(FAILURES) == failures:
        print('[PASS] material import: textures, Shader, Combiner, FinalBlend, modifiers, colours, reuse, folders')


def test_utx_import(root):
    failures = len(FAILURES)
    reset()
    result = bpy.ops.postal2.utx_import(directory=str(root / 'Textures'), files=[{'name': 'TestTex.utx'}],
                                        name_filter='Walls.*')
    paths = sorted(i.get('postal2_path') for i in bpy.data.images)
    check('FINISHED' in result and paths == ['TestTex.Walls.Brick', 'TestTex.Walls.Glass'], f'.utx import {paths}')
    reset()
    result = bpy.ops.postal2.utx_import(directory=str(root / 'Textures'), files=[{'name': 'TestTex.utx'}])
    check(len(bpy.data.images) == 4, f'.utx import of every texture ({len(bpy.data.images)})')
    result = bpy.ops.postal2.utx_import(directory=str(root / 'Textures'), files=[{'name': 'TestTex.utx'}],
                                        name_filter='nothing*')
    check('CANCELLED' in result, 'no match cancels')
    if len(FAILURES) == failures:
        print('[PASS] .utx import: filter, all textures, no match')


# --- DDS export ---------------------------------------------------------------------------------

def _export(**kwargs):
    try:
        return bpy.ops.postal2.dds_export(**kwargs)
    except RuntimeError as e:          # the operator reported an error
        return {'ERROR': str(e)}


def test_dds_export(tmp):
    bcn = module('core.bcn')
    failures = len(FAILURES)
    reset()
    cut = pattern(64, 32, 6, 'cutout')
    new_image('Tex_Cutout.png', cut)
    path = tmp / 'Tex_Cutout.dds'
    result = _export(filepath=str(path), source='IMAGE', image_name='Tex_Cutout.png')
    check('FINISHED' in result and path.exists(), f'export {result}')
    if path.exists():
        data = path.read_bytes()
        fmt, w, h, mips, rest = posted_import(data)
        check((fmt, w, h, len(mips), rest) == ('DXT1', 64, 32, 7, 0), f'Auto cut-out -> DXT1 64x32, 7 mips: '
              f'{(fmt, w, h, len(mips), rest)}')
        ours = bcn.decode_dxt(data[128:128 + mips[0][2]], 64, 32, 'DXT1')
        check(np.array_equal(ours[..., 3], np.where(cut[..., 3] >= 128, 255, 0)), 'exported cut-out alpha exact')
        opaque = cut[..., 3] == 255
        check(psnr(cut[..., :3][opaque], ours[..., :3][opaque]) > 30, 'exported colour quality')
        blender = image_pixels(bpy.data.images.load(str(path)))
        diff = np.abs(blender.astype(int) - ours.astype(int)).max()
        check(diff <= 2, f"Blender's own DDS reader agrees with ours (max difference {diff})")

    new_image('Tex_Smooth', pattern(32, 32, 7, 'smooth'))
    for requested, want in (('AUTO', 'DXT5'), ('DXT3', 'DXT3'), ('DXT1', 'DXT1')):
        out = tmp / f'smooth_{requested}.dds'
        _export(filepath=str(out), source='IMAGE', image_name='Tex_Smooth', dxt_format=requested)
        check(out.exists() and posted_import(out.read_bytes())[0] == want, f'{requested} -> {want}')
    out = tmp / 'nomips.dds'
    _export(filepath=str(out), source='IMAGE', image_name='Tex_Smooth', mipmaps=False)
    check(out.exists() and len(posted_import(out.read_bytes())[3]) == 1, 'Mipmaps off: one level')

    new_image('Odd', pattern(60, 30, 8))
    out = tmp / 'Odd.dds'
    result = _export(filepath=str(out), source='IMAGE', image_name='Odd')
    check('ERROR' in result and not out.exists(), 'non-power-of-two blocks the export')
    for mode, size in (('NEAREST', (64, 32)), ('UP', (64, 32)), ('DOWN', (32, 16))):
        _export(filepath=str(out), source='IMAGE', image_name='Odd', power_of_two=mode)
        check(out.exists() and posted_import(out.read_bytes())[1:3] == size, f'Power of Two {mode} -> {size}')

    result = _export(filepath=str(tmp / 'x.dds'), source='IMAGE', image_name='Текстура')
    check('ERROR' in result, 'unknown image is an error')
    new_image('Текстура', pattern(8, 8, 9))
    result = _export(filepath=str(tmp / 'Текстура.dds'), source='IMAGE', image_name='Текстура')
    check('ERROR' in result, 'non-Latin-1 texture name blocks the export')

    # Selected objects: every image their materials use, one file each.
    folder = tmp / 'selected'
    a, b = new_image('Wall_A.png', pattern(16, 16, 10)), new_image('Wall_B', pattern(8, 8, 11))
    objects = []
    for name, imgs in (('ObjA', [a, b]), ('ObjB', [b])):
        material = bpy.data.materials.new(name)
        material.use_nodes = True
        for img in imgs:
            material.node_tree.nodes.new('ShaderNodeTexImage').image = img
        mesh = bpy.data.meshes.new(name)
        mesh.materials.append(material)
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        objects.append(obj)
    bpy.context.view_layer.update()
    for obj in bpy.context.view_layer.objects:
        obj.select_set(obj in objects)
    result = _export(filepath=str(folder / 'ignored.dds'), source='SELECTED')
    check('FINISHED' in result and sorted(p.name for p in folder.glob('*.dds')) == ['Wall_A.dds', 'Wall_B.dds'],
          f'selected objects export {sorted(p.name for p in folder.glob("*.dds"))}')
    b.name = 'Wall_A.tga'          # now both images want Wall_A.dds
    result = _export(filepath=str(folder / 'ignored.dds'), source='SELECTED')
    check('ERROR' in result, 'two images with the same texture name block the export')

    # Float images hold linear, premultiplied pixels; the texture gets straight sRGB bytes.
    images = module('formats.dds.images')
    srgb = np.array([128, 64, 255], dtype=float) / 255
    linear = np.where(srgb <= 0.04045, srgb / 12.92, ((srgb + 0.055) / 1.055) ** 2.4)
    alpha = 128 / 255
    fl = bpy.data.images.new('Float', 2, 2, alpha=True, float_buffer=True)
    fl.pixels.foreach_set(np.tile(np.array([*(linear * alpha), alpha], dtype=np.float32), 4))
    got = images.image_rgba(fl)[0, 0].astype(int)
    check(np.abs(got - [128, 64, 255, 128]).max() <= 1, f'float image -> straight sRGB bytes {got.tolist()}')
    if len(FAILURES) == failures:
        print('[PASS] DDS export: PostEd-readable files, formats, mips, power-of-two, names, selection, float images')


# --- Real packages (optional) -----------------------------------------------------------------

def test_real_packages(folder):
    package = module('formats.ue2.package')
    texture = module('formats.ue2.texture')
    bcn = module('core.bcn')
    formats, errors, decoded, start = Counter(), [], 0, time.perf_counter()
    for path in sorted(folder.glob('*.utx')):
        try:
            pkg = package.load_package(path)
        except Exception as e:  # noqa: BLE001 - report every failure
            errors.append(f'{path.name}: {e}')
            continue
        for exp in pkg.exports:
            if exp.class_name not in texture.TEXTURE_CLASSES:
                continue
            try:
                tex = texture.read_texture(pkg, exp)
                formats[tex.format] += 1
                if tex.format not in texture.SUPPORTED_FORMATS:
                    continue
                for mip in tex.mips:
                    if mip.data:
                        out = bcn.decode_texture(tex.format, mip.data, mip.width, mip.height, tex.palette, tex.masked)
                        assert out.shape == (mip.height, mip.width, 4)
                        decoded += 1
            except Exception as e:  # noqa: BLE001
                errors.append(f'{path.name}: {exp.path}: {e}')
    check(not errors, f'{len(errors)} texture(s) failed: {errors[:5]}')
    check(sum(formats.values()) > 0, 'no textures found')
    print(f'[{"PASS" if not errors else "FAIL"}] real packages: {sum(formats.values())} textures '
          f'({dict(formats)}), {decoded} mips decoded in {time.perf_counter() - start:.0f}s')


def main():
    argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
    parser = argparse.ArgumentParser(prog='texture_test')
    parser.add_argument('--packages', default=os.environ.get('POSTAL2_TEXTURES'))
    args = parser.parse_args(argv)

    addon = importlib.import_module(PACKAGE)
    addon.register()
    import utx_fixture
    test_decoder()
    test_encoder()
    test_dds_writer()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        expected = utx_fixture.write_fixture(root / 'game', module('core.bcn'))
        test_material_import(root / 'game', expected)
        test_utx_import(root / 'game')
        (root / 'dds').mkdir()
        test_dds_export(root / 'dds')
        reset()
    if args.packages:
        test_real_packages(Path(args.packages))
    else:
        print('[SKIP] real packages (pass -- --packages DIR or set POSTAL2_TEXTURES)')
    addon.unregister()
    if FAILURES:
        raise SystemExit(f'Texture test failed: {len(FAILURES)} check(s)')
    print('Texture test OK')


main()
