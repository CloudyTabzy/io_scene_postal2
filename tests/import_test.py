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
    for datablocks in (bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.collections):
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
            node = nodes.setdefault(line.split('"')[1], {'verts': [], 'faces': [], 'tverts': [], 'tfaces': []})
            channel = 0
        elif line.startswith('*MESH_MAPPINGCHANNEL'):
            channel += 1
        elif line.startswith('*MESH_VERTEX '):
            node['verts'].append(tuple(float(x) for x in line.split()[2:5]))
        elif line.startswith('*MESH_FACE '):
            m = re.search(r'A: (\d+) B: (\d+) C: (\d+).*\*MESH_SMOOTHING (\S*) \*MESH_MTLID (\d+)', line)
            groups = [int(g) for g in m.group(4).split(',') if g]
            mask = 0
            for g in groups:
                mask |= 1 << ((g - 1) & 31)
            node['faces'].append(((int(m.group(1)), int(m.group(2)), int(m.group(3))), mask, int(m.group(5))))
        elif line.startswith('*MESH_TVERT ') and channel == 0:
            node['tverts'].append(tuple(float(x) for x in line.split()[2:4]))
        elif line.startswith('*MESH_TFACE ') and channel == 0:
            node['tfaces'].append(tuple(int(x) for x in line.split()[2:5]))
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


def smoothing_mismatches(faces_a, masks_a, masks_b):
    """Edges whose 'smoothed together' state differs between two mask lists (same faces)."""
    edge_faces = {}
    for i, face in enumerate(faces_a):
        for k in range(3):
            edge_faces.setdefault(frozenset((face[k], face[(k + 1) % 3])), []).append(i)
    bad = 0
    for faces in edge_faces.values():
        for i, a in enumerate(faces):
            for b in faces[i + 1:]:
                if (masks_a[a] & masks_a[b] != 0) != (masks_b[a] & masks_b[b] != 0):
                    bad += 1
    return bad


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
    faces = [f for f, _, _ in render['faces']]
    bad = smoothing_mismatches(faces, expected['cube_masks'], [m for _, m, _ in render['faces']])
    check(bad == 0, f'round-trip smoothing: {bad} edges changed')
    for name in ('MCDCX_SM_TestBox_01', 'MCDCX_SM_TestBox_02'):
        check(name in nodes and len(nodes[name]['faces']) == expected['hull_faces'], f'collision node {name}')


# --- Real packages (optional) --------------------------------------------------------------

def test_real_packages(folder: Path):
    sys.path.insert(0, str(REPO.parent))
    reader = importlib.import_module(f'{PACKAGE}.formats.ue2.package')
    staticmesh = importlib.import_module(f'{PACKAGE}.formats.ue2.staticmesh')
    packages = sorted(folder.glob('*.usx'))
    print(f'[TEST] real packages: {len(packages)} in {folder}')
    meshes = hull_count = agree = total = 0
    smoothing_bad = smoothing_edges_meshes = 0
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
            for other in bpy.context.view_layer.objects:
                other.select_set(other == obj)
            with tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / 'rt.ase'
                if 'FINISHED' not in bpy.ops.postal2.ase_export(filepath=str(out)):
                    check(False, f'{exp.path}: export failed')
                    continue
                node = parse_ase(out)['io_scene_postal2']
            original = list({p for t in mesh.raw_triangles for p in t.positions})
            ok, worst = positions_match(node['verts'], original)
            check(ok, f'{exp.path}: round-trip positions (worst {worst:.2e})')
            kept = [t for t in mesh.raw_triangles if len(set(t.positions)) == 3]
            if len(kept) == len(node['faces']):
                bad = smoothing_mismatches([f for f, _, _ in node['faces']], [t.smoothing_mask for t in kept],
                                           [m for _, m, _ in node['faces']])
                smoothing_bad += bad
                smoothing_edges_meshes += bad > 0
    ratio = agree / total if total else 1.0
    check(ratio > 0.99, f'winding agreement {agree}/{total}')
    print(f'  {meshes} meshes, {hull_count} collision hulls, winding agreement {100 * ratio:.2f}%')
    print(f'  [INFO] exporter smoothing round trip: {smoothing_bad} edges changed in '
          f'{smoothing_edges_meshes} sampled meshes (exporter backlog #1, not an importer failure)')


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
