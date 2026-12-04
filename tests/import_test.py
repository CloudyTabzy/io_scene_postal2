"""Importer test: synthetic .usx fixture (always) and real packages (optional).

Run:
    blender -b --factory-startup --python-exit-code 1 --python tests/import_test.py
    blender -b --factory-startup --python-exit-code 1 --python tests/import_test.py -- --packages DIR

--packages (or the POSTAL2_PACKAGES environment variable) points at a folder of the game's
.usx files on your own machine. Game files never belong in this repository.
"""

import argparse
import importlib
import math
import os
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector
from mathutils.kdtree import KDTree

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import usx_fixture  # noqa: E402

PACKAGE = REPO.name
FAILURES = []


def check(condition, message):
    if not condition:
        FAILURES.append(message)
        print(f'  [FAIL] {message}')


def reset():
    for datablocks in (bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.images,
                       bpy.data.collections):
        for datablock in list(datablocks):
            datablocks.remove(datablock)
    bpy.context.view_layer.update()


def do_import(paths, **options):
    paths = [Path(p) for p in paths]
    result = bpy.ops.postal2.usx_import(
        directory=str(paths[0].parent), files=[{'name': p.name} for p in paths], **options)
    check('FINISHED' in result, f'import returned {result} for {options}')
    return {o.name: o for o in bpy.data.objects}


def hull_stats(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    closed = all(e.is_manifold for e in bm.edges)
    volume = bm.calc_volume(signed=True)
    bm.free()
    return closed, volume


def close(a, b, eps=1e-5):
    return all(abs(x - y) <= eps for x, y in zip(a, b))


# --- ASE parsing for the round trip --------------------------------------------------------

def parse_ase(path):
    nodes, node, channel = {}, None, 0
    for line in Path(path).read_text(encoding='latin-1').splitlines():
        line = line.strip()
        if line.startswith('*NODE_NAME'):
            node = nodes.setdefault(line.split('"')[1], {'verts': [], 'faces': [], 'tverts': [], 'tfaces': [],
                                                          'cverts': [], 'cfaces': []})
            channel = 0
        elif line.startswith('*MESH_MAPPINGCHANNEL'):
            channel += 1
        elif line.startswith('*MESH_VERTEX '):
            node['verts'].append(tuple(float(x) for x in line.split()[2:5]))
        elif line.startswith('*MESH_FACE '):
            m = re.search(r'A: (\d+) B: (\d+) C: (\d+).*\*MESH_SMOOTHING ([^*]*)\*MESH_MTLID (\d+)', line)
            mask = editor_smoothing_mask(m.group(4))
            node['faces'].append(((int(m.group(1)), int(m.group(2)), int(m.group(3))), mask, int(m.group(5))))
        elif line.startswith('*MESH_TVERT ') and channel == 0:
            node['tverts'].append(tuple(float(x) for x in line.split()[2:4]))
        elif line.startswith('*MESH_TFACE ') and channel == 0:
            node['tfaces'].append(tuple(int(x) for x in line.split()[2:5]))
        elif line.startswith('*MESH_VERTCOL '):
            # What PostEd stores: floor(value * 255), clamped.
            node['cverts'].append(tuple(min(255, max(0, math.floor(float(x) * 255.0))) for x in line.split()[2:5]))
        elif line.startswith('*MESH_CFACE '):
            node['cfaces'].append(tuple(int(x) for x in line.split()[2:5]))
    return nodes


def editor_position(ase_vertex):
    """What PostEd stores for an ASE vertex: X mirrored."""
    x, y, z = ase_vertex
    return (-x, y, z)


def positions_match(exported, original, tolerance=1e-3):
    """Every exported vertex (in editor space) lies on an original position. ASE keeps 4 decimals."""
    tree = KDTree(len(original))
    for i, p in enumerate(original):
        tree.insert(p, i)
    tree.balance()
    worst = max((tree.find(editor_position(v))[2] for v in exported), default=0.0)
    return worst <= tolerance, worst


def editor_smoothing_mask(value: str) -> int:
    """Emulate PostEd reading '*MESH_SMOOTHING <value>'. A quoted value runs to the closing quote;
    an unquoted one ends at the first space, tab, CR, LF or comma. The result is split on commas:
    each piece n sets bit n-1, n > 32 is dropped, 0 or junk sets bit 31. Empty -> 0 (faceted)."""
    if value.startswith('"'):
        text = value[1:].split('"', 1)[0]
    else:
        text = re.split(r'[ \t\r\n,]', value, maxsplit=1)[0]
    mask = 0
    while text:
        piece, _, text = text.partition(',')
        n = re.match(r'\s*[-+]?\d*', piece).group().strip()
        n = int(n) if n not in ('', '-', '+') else 0
        if n <= 32:
            mask |= 1 << ((n - 1) & 31)
    return mask


GAME_SMOOTHING_TOLERANCE = 0.008   # corners within this distance (per axis) are smoothed together


def smoothing_mismatches(vertices, faces, masks_a, masks_b):
    """Pairs of triangles meeting at a corner (within the game's tolerance) whose 'smoothed
    together' state differs between two mask lists. This is how the game itself decides."""
    cell = GAME_SMOOTHING_TOLERANCE
    grid = {}
    for i, v in enumerate(vertices):
        grid.setdefault(tuple(math.floor(c / cell) for c in v), []).append(i)
    near = {}
    for i, v in enumerate(vertices):
        key = tuple(math.floor(c / cell) for c in v)
        group = []
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for j in grid.get((key[0] + dx, key[1] + dy, key[2] + dz), ()):
                        if all(abs(p - q) <= cell for p, q in zip(v, vertices[j])):
                            group.append(j)
        near[i] = group
    corner_faces = {}
    for f, face in enumerate(faces):
        for v in face:
            corner_faces.setdefault(v, []).append(f)
    lost, added = set(), set()
    for v, group in near.items():
        touching = sorted({f for u in group for f in corner_faces.get(u, ())})
        for i, a in enumerate(touching):
            for b in touching[i + 1:]:
                smooth_a, smooth_b = masks_a[a] & masks_a[b] != 0, masks_b[a] & masks_b[b] != 0
                if smooth_a and not smooth_b:
                    lost.add((a, b))
                elif smooth_b and not smooth_a:
                    added.add((a, b))
    return SmoothingDiff(len(lost), len(added))


class SmoothingDiff(tuple):
    """(lost, added): triangle pairs smoothed only in the first / only in the second mask list."""

    def __new__(cls, lost, added):
        return super().__new__(cls, (lost, added))

    lost = property(lambda self: self[0])
    added = property(lambda self: self[1])

    def __bool__(self):
        return bool(self[0] or self[1])

    def __int__(self):
        return self[0] + self[1]


# --- Fixture tests -------------------------------------------------------------------------

def test_defaults(path, expected):
    print('[TEST] defaults')
    reset()
    objects = do_import([path])
    cube, plain = objects.get('SM_TestBox'), objects.get('SM_Plain')
    check(cube is not None and plain is not None, f'mesh objects missing: {sorted(objects)}')
    if cube is None or plain is None:
        return
    me = cube.data
    tris = expected['cube_tris']
    check(len(me.vertices) == 8 and len(me.polygons) == 12, f'cube topology {len(me.vertices)}v/{len(me.polygons)}f')
    for i, poly in enumerate(me.polygons):
        corners = [tuple(me.vertices[me.loops[li].vertex_index].co) for li in poly.loop_indices]
        check(all(close(c, e) for c, e in zip(corners, tris[i][0])), f'face {i} corners/winding {corners}')
    check([m.name for m in me.materials] == ['Brick', 'None'], f'material slots {[m.name for m in me.materials]}')
    check([p.material_index for p in me.polygons] == expected['cube_materials'], 'material indices')
    check([layer.name for layer in me.uv_layers] == ['UVMap', 'UVMap2'], f'uv layers {[l.name for l in me.uv_layers]}')
    for channel, layer in enumerate(me.uv_layers):
        values = [tuple(layer.uv[li].vector) for li in range(len(me.loops))]
        wanted = [expected['cube_uv'](channel, t, k) for t in range(12) for k in range(3)]
        check(all(close(v, w) for v, w in zip(values, wanted)), f'uv channel {channel} values')
    col = me.color_attributes.get('Col')
    check(col is not None and col.domain == 'CORNER', 'cube color attribute')
    if col is not None:
        got = [tuple(round(c * 255) for c in col.data[li].color_srgb) for li in range(len(me.loops))]
        wanted = [expected['cube_color'](t, k) for t in range(12) for k in range(3)]
        check(got == wanted, 'cube vertex color bytes')
    masks = [d.value & 0xFFFFFFFF for d in me.attributes['postal2_smoothing'].data]
    check(masks == expected['cube_masks'], f'smoothing masks {masks}')
    sharp = me.attributes['sharp_edge'].data
    for edge in me.edges:
        length = (me.vertices[edge.vertices[0]].co - me.vertices[edge.vertices[1]].co).length
        is_cube_edge = abs(length - 2 * usx_fixture.SIZE) < 1e-4
        check(sharp[edge.index].value == is_cube_edge, f'edge {edge.index} sharp={sharp[edge.index].value}')
    flat = [d.value for d in me.attributes['sharp_face'].data]
    check(flat == [m == 0 for m in expected['cube_masks']], f'flat faces {flat}')
    check(cube.get('postal2_path') == 'Props.SM_TestBox' and cube.get('postal2_UseSimpleBoxCollision') is True,
          'cube custom properties')
    check(cube.users_collection[0].name == 'Props' and plain.users_collection[0].name == Path(path).stem,
          f'collections {cube.users_collection[0].name}, {plain.users_collection[0].name}')
    check(plain.data.color_attributes.get('Col') is None, 'white mesh got a color attribute (Auto)')
    check(plain.data.materials[0] == me.materials[0], 'material datablock reused across meshes')
    check(tuple(cube.location) != tuple(plain.location), 'arrange in grid')

    hulls = sorted(o for o in objects if o.startswith('MCDCX_'))
    check(hulls == ['MCDCX_SM_TestBox_01', 'MCDCX_SM_TestBox_02'], f'collision objects {hulls}')
    for name in hulls:
        hull = objects[name]
        closed, volume = hull_stats(hull)
        check(hull.parent == cube and len(hull.data.polygons) == expected['hull_faces'], f'{name} parent/faces')
        check(closed and volume > 0, f'{name} closed={closed} volume={volume:.1f}')
        check(hull.display_type == 'WIRE' and hull.hide_render, f'{name} display')
    check(len(bpy.data.meshes) == len(bpy.data.objects), 'stray mesh datablocks')


def test_options(path, expected):
    print('[TEST] options')
    reset()
    o = do_import([path], vertex_colors='ALWAYS')
    check(o['SM_Plain'].data.color_attributes.get('Col') is not None, 'ALWAYS: plain mesh colors')
    reset()
    o = do_import([path], vertex_colors='NEVER')
    check(o['SM_TestBox'].data.color_attributes.get('Col') is None, 'NEVER: cube colors')
    reset()
    o = do_import([path], material_naming='PATH')
    check(o['SM_TestBox'].data.materials[0].name == 'TestTex.Brick', 'PATH material naming')
    reset()
    o = do_import([path], use_smoothing_groups=False, store_smoothing_masks=False)
    me = o['SM_TestBox'].data
    check('postal2_smoothing' not in me.attributes, 'masks stored although disabled')
    check(not any(d.value for d in me.attributes.get('sharp_edge').data) if 'sharp_edge' in me.attributes else True,
          'sharp edges without smoothing groups')
    check(all(d.value for d in me.attributes['sharp_face'].data), 'faces not flat without smoothing groups')
    reset()
    o = do_import([path], join_quads=True)
    me = o['SM_TestBox'].data
    check(len(me.polygons) == 6 and all(len(p.vertices) == 4 for p in me.polygons), f'quads: {len(me.polygons)} faces')
    check(sorted(d.value for d in me.attributes['postal2_smoothing'].data) == [0, 1, 2, 4, 8, 16], 'quad masks')
    check(len(me.uv_layers) == 2 and me.color_attributes.get('Col') is not None, 'quads kept UVs/colors')
    reset()
    o = do_import([path], geometry_source='RENDER', import_normals=True)
    me = o['SM_TestBox'].data
    check(len(me.vertices) == 36 and len(me.polygons) == 12, f'render topology {len(me.vertices)}v/{len(me.polygons)}f')
    check('postal2_smoothing' not in me.attributes, 'render source stored masks')
    normals = [tuple(me.corner_normals[li].vector) for li in range(len(me.loops))]
    check(all(close(n, w, 1e-4) for n, w in zip(normals, expected['cube_render_normals'])), 'game normals')
    reset()
    o = do_import([path], import_collision=False)
    check(not any(n.startswith('MCDCX_') for n in o), 'collision imported although disabled')
    reset()
    o = do_import([path], split_collision_hulls=False)
    hull = o.get('MCDCX_SM_TestBox')
    check(hull is not None and len(hull.data.polygons) == 2 * expected['hull_faces'], 'unsplit collision')
    reset()
    o = do_import([path], mesh_filter='sm_plain')
    check(sorted(o) == ['SM_Plain'], f'filter by name: {sorted(o)}')
    reset()
    o = do_import([path], mesh_filter='Props.*')
    check(sorted(n for n in o if not n.startswith('MCDCX_')) == ['SM_TestBox'], f'filter by path: {sorted(o)}')
    reset()
    o = do_import([path], create_collections=False)
    check(o['SM_TestBox'].users_collection[0] == bpy.context.scene.collection, 'no collections')
    reset()
    o = do_import([path], transform_source='CUSTOM', scale=2.0, arrange_grid=False)
    xs = sorted({round(v.co.x, 4) for v in o['SM_TestBox'].data.vertices})
    check(xs == [-usx_fixture.SIZE / 2, usx_fixture.SIZE / 2], f'custom scale 2 gives {xs}')


def test_round_trip(path, expected):
    print('[TEST] round trip (import -> ASE export)')
    reset()
    objects = do_import([path], arrange_grid=False)
    for obj in bpy.context.view_layer.objects:
        obj.select_set(obj.name == 'SM_TestBox' or obj.name.startswith('MCDCX_'))
    bpy.context.view_layer.objects.active = objects['SM_TestBox']
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / 'roundtrip.ase'
        result = bpy.ops.postal2.ase_export(filepath=str(out))
        check('FINISHED' in result, f'export of imported mesh: {result}')
        nodes = parse_ase(out)
    render = nodes.get('io_scene_postal2')
    check(render is not None, f'ASE nodes {sorted(nodes)}')
    if render is None:
        return
    tris = expected['cube_tris']
    original = {usx_fixture.to_unreal(p) for corners, *_ in tris for p in corners}
    ok, worst = positions_match(render['verts'], list(original))
    check(ok and len(render['verts']) == len(original), f'round-trip positions (worst {worst:.2e})')
    stored_uvs = Counter((round(u, 4), round(v, 4)) for t in range(12) for u, v in
                         (usx_fixture.uv(0, t, k) for k in range(3)))
    exported_uvs = Counter((round(u, 4), round(1.0 - v, 4)) for face in render['tfaces']
                           for u, v in (render['tverts'][i] for i in face))
    check(exported_uvs == stored_uvs, 'round-trip UVs (after the editor V flip)')
    check([mtl for _, _, mtl in render['faces']] == expected['cube_materials'], 'round-trip material ids')
    stored_colors = Counter(usx_fixture.color(t, k)[:3] for t in range(len(tris)) for k in range(3))
    exported_colors = Counter(render['cverts'][i] for face in render['cfaces'] for i in face)
    check(len(render['cfaces']) == len(render['faces']) and exported_colors == stored_colors,
          'round-trip vertex colours byte-exact (what PostEd stores)')
    exported_masks = [m for _, m, _ in render['faces']]
    check(exported_masks == expected['cube_masks'], f'round-trip smoothing masks exact: {exported_masks}')
    for name in ('MCDCX_SM_TestBox_01', 'MCDCX_SM_TestBox_02'):
        check(name in nodes and len(nodes[name]['faces']) == expected['hull_faces'], f'collision node {name}')

    # Computed from sharp edges only: same smoothing as the game would have built from the original.
    render = export_selected(['SM_TestBox'], smoothing_source='SHARP_EDGES')['io_scene_postal2']
    faces = [f for f, _, _ in render['faces']]
    bad = smoothing_mismatches(render['verts'], faces, expected['cube_masks'], [m for _, m, _ in render['faces']])
    check(not bad, f'computed smoothing equivalent to the original: {bad} (lost, added) triangle pairs')


def export_selected(names, **options):
    for obj in bpy.context.view_layer.objects:
        obj.select_set(obj.name in names)
    bpy.context.view_layer.objects.active = bpy.data.objects[names[0]]
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / 'export.ase'
        scene_settings = bpy.context.scene.postal2.ase_export
        previous = {k: getattr(scene_settings, k) for k in options}
        for k, v in options.items():
            setattr(scene_settings, k, v)
        try:
            result = bpy.ops.postal2.ase_export(filepath=str(out))
        finally:
            for k, v in previous.items():
                setattr(scene_settings, k, v)
        check('FINISHED' in result, f'export {names} {options}: {result}')
        return parse_ase(out) if 'FINISHED' in result else {}


# --- Real packages (optional) --------------------------------------------------------------

def test_real_packages(folder: Path):
    sys.path.insert(0, str(REPO.parent))
    reader = importlib.import_module(f'{PACKAGE}.formats.ue2.package')
    staticmesh = importlib.import_module(f'{PACKAGE}.formats.ue2.staticmesh')
    packages = sorted(folder.glob('*.usx'))
    print(f'[TEST] real packages: {len(packages)} in {folder}')
    meshes = hull_count = agree = total = 0
    exact_meshes = multi_group_meshes = computed_lost = computed_meshes = 0
    for package_path in packages:
        pkg = reader.load_package(package_path)
        exports = pkg.exports_of_class('StaticMesh')
        reset()
        objects = do_import([package_path])
        imported = [o for o in objects.values() if not o.name.startswith('MCDCX_')]
        check(len(imported) == len(exports), f'{package_path.name}: {len(imported)} of {len(exports)} meshes')
        meshes += len(imported)
        for obj in objects.values():
            if obj.name.startswith('MCDCX_'):
                closed, volume = hull_stats(obj)
                check(closed and volume > 0, f'{package_path.name}: {obj.name} closed={closed} volume={volume:.1f}')
                hull_count += 1
        # Winding: game normals vs geometric normals.
        reset()
        for obj in do_import([package_path], geometry_source='RENDER', import_normals=True).values():
            me = obj.data
            if obj.name.startswith('MCDCX_'):
                continue
            for poly in me.polygons:
                n = sum((Vector(me.corner_normals[li].vector) for li in poly.loop_indices), Vector())
                if n.length > 1e-6:
                    total += 1
                    agree += poly.normal.dot(n) > 0
        # Round trip of the first meshes: positions and smoothing through the ASE exporter.
        for exp in exports[:3]:
            mesh = staticmesh.read_static_mesh(pkg, exp)
            if not mesh.raw_triangles:
                continue
            reset()
            objs = do_import([package_path], mesh_filter=exp.path, import_collision=False, arrange_grid=False)
            obj = next(iter(objs.values()))
            node = export_selected([obj.name]).get('io_scene_postal2')
            if node is None:
                continue
            original = list({p for t in mesh.raw_triangles for p in t.positions})
            ok, worst = positions_match(node['verts'], original)
            check(ok, f'{exp.path}: round-trip positions (worst {worst:.2e})')
            kept = [t for t in mesh.raw_triangles if len(set(t.positions)) == 3]
            if len(kept) != len(node['faces']):
                continue
            original_masks = [t.smoothing_mask for t in kept]
            exported = [m for _, m, _ in node['faces']]
            faces = [f for f, _, _ in node['faces']]
            # Auto: the stored masks (multi-group faces included) must come back bit for bit.
            check(exported == original_masks, f'{exp.path}: smoothing masks not reproduced exactly')
            exact_meshes += 1
            multi_group_meshes += any(m & (m - 1) for m in original_masks)
            computed = export_selected([obj.name], smoothing_source='SHARP_EDGES')['io_scene_postal2']
            diff = smoothing_mismatches(computed['verts'], [f for f, _, _ in computed['faces']], original_masks,
                                        [m for _, m, _ in computed['faces']])
            # Computing from Blender's sharp edges may lose game smoothing that Blender cannot show,
            # but must never smooth faces the original kept hard.
            check(diff.added == 0, f'{exp.path}: computed smoothing joins {diff.added} pairs kept hard originally')
            computed_lost += diff.lost
            computed_meshes += bool(diff)
    ratio = agree / total if total else 1.0
    check(ratio > 0.99, f'winding agreement {agree}/{total}')
    print(f'  {meshes} meshes, {hull_count} collision hulls, winding agreement {100 * ratio:.2f}%')
    print(f'  smoothing round trip (Auto): {exact_meshes} sampled meshes reproduced bit for bit '
          f'({multi_group_meshes} with multi-group faces)')
    print(f'  [INFO] Sharp Edges mode: no smoothing added; {computed_lost} triangle pairs lost smoothing in '
          f'{computed_meshes} meshes (contacts Blender shading cannot show: single vertices, non-manifold edges)')


def main():
    argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
    parser = argparse.ArgumentParser(prog='import_test')
    parser.add_argument('--packages', default=os.environ.get('POSTAL2_PACKAGES'))
    args = parser.parse_args(argv)

    addon = importlib.import_module(PACKAGE)
    addon.register()
    with tempfile.TemporaryDirectory() as tmp:
        fixture = Path(tmp) / 'fixture.usx'
        expected = usx_fixture.write_fixture(fixture)
        test_defaults(fixture, expected)
        test_options(fixture, expected)
        test_round_trip(fixture, expected)
    if args.packages:
        test_real_packages(Path(args.packages))
    else:
        print('[SKIP] real packages (pass -- --packages DIR or set POSTAL2_PACKAGES)')
    addon.unregister()
    if FAILURES:
        raise SystemExit(f'Import test failed: {len(FAILURES)} check(s)')
    print('Import test OK')


main()
