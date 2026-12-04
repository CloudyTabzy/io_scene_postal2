"""Skeletal mesh test: .ukx readers, skeleton maths and the skeletal mesh importer.

Run:
    blender -b --factory-startup --python-exit-code 1 --python tests/skeletal_test.py
    blender -b --factory-startup --python-exit-code 1 --python tests/skeletal_test.py -- --packages DIR

--packages (or the POSTAL2_ANIMATIONS environment variable) points at a folder of the game's .ukx files on
your own machine: every skeletal mesh in it is imported, and every animation set is played on a mesh and
compared with an independent skinning of the same keys. Game files never belong in this repository.
"""

import argparse
import importlib
import math
import os
import sys
import tempfile
import time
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
    return importlib.import_module(f'{PACKAGE}.{name}')


def reset():
    for datablocks in (bpy.data.objects, bpy.data.meshes, bpy.data.armatures, bpy.data.materials,
                       bpy.data.images, bpy.data.actions, bpy.data.collections):
        for datablock in list(datablocks):
            datablocks.remove(datablock)
    bpy.context.view_layer.update()


def do_import(root, **options):
    before = set(bpy.data.objects)
    result = bpy.ops.postal2.ukx_import(directory=str(root / 'Animations'), files=[{'name': 'TestChars.ukx'}],
                                        **options)
    check('FINISHED' in result, f'import returned {result} for {options}')
    return {o.name: o for o in bpy.data.objects if o not in before}


def run_importer(root, **options):
    """Call the importer directly, for its result object (warnings, repaired keys)."""
    importer = module('formats.ukx.importer')
    transform = module('core.transform')
    opts = importer.UkxImportOptions(matrix=transform.get_unreal_to_blender_matrix(1.0, 'X', 'Z'), **options)
    return importer.import_packages(bpy.context, [root / 'Animations' / 'TestChars.ukx'], opts)


def vertices(obj, evaluated=False):
    if evaluated:
        e = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        me = e.to_mesh()
        co = np.empty(len(me.vertices) * 3)
        me.vertices.foreach_get('co', co)
        mw = np.array(e.matrix_world)
        e.to_mesh_clear()
    else:
        co = np.empty(len(obj.data.vertices) * 3)
        obj.data.vertices.foreach_get('co', co)
        mw = np.array(obj.matrix_world)
    co = co.reshape(-1, 3)
    return co @ mw[:3, :3].T + mw[:3, 3]


# --- Independent reference: forward kinematics and skinning in mirrored (right-handed) space ----

MIRROR3 = np.array([1.0, -1.0, 1.0])


def _quat_matrix(x, y, z, w):
    n = math.sqrt(x * x + y * y + z * z + w * w)
    x, y, z, w = x / n, y / n, z / n, w / n
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def _local(rotation, position, is_root):
    """A bone's transform relative to its parent: Unreal values mirrored (Y and W of the quaternion
    negated), children use the conjugate rotation."""
    x, y, z, w = rotation
    x, y, z, w = x, -y, z, -w
    if not is_root:
        x, y, z = -x, -y, -z
    m = np.eye(4)
    m[:3, :3] = _quat_matrix(x, y, z, w)
    m[:3, 3] = np.asarray(position, np.float64) * MIRROR3
    return m


def used_points(mesh):
    """Indices of the points the importer keeps: those used by non-degenerate triangles."""
    tri = mesh.wedges['point'][mesh.triangles['wedges']].astype(np.int64)
    keep = (tri[:, 0] != tri[:, 1]) & (tri[:, 1] != tri[:, 2]) & (tri[:, 0] != tri[:, 2])
    return np.unique(tri[keep])


def reference_skinning(mesh, anim=None, seq=None, t=0.0):
    """Posed points of `mesh` (mirrored space) for sequence time t, with normalised weights. Damaged
    keys get the importer's documented repair (previous good key), so both play the same data."""
    animation = module('formats.ue2.animation')
    sk = module('formats.ukx.skeleton')
    bind, pose = [], []
    names = {}
    for j, b in enumerate(anim.bones if anim else ()):
        names.setdefault(b.name.lower(), j)                     # first track wins for repeated names
    for i, b in enumerate(mesh.bones):
        rest = _local(b.rotation, b.position, i == 0)
        bind.append(rest if i == 0 else bind[b.parent] @ rest)
        j = names.get(b.name.lower())
        if seq is not None and j is not None:
            track = seq.tracks[j]
            track = animation.Track(sk.clean_rotations(track.rotations, b.rotation)[0],
                                    sk.clean_positions(track.positions, b.position)[0], track.times)
            q, p = animation.sample_track(track, t, seq.num_frames, rest_position=b.position)
            local = _local(q, p, i == 0)
        else:
            local = rest
        pose.append(local if i == 0 else pose[b.parent] @ local)
    points = mesh.points.astype(np.float64) * MIRROR3
    hom = np.c_[points, np.ones(len(points))]
    out = np.zeros((len(points), 3))
    total = np.zeros(len(points))
    for weight, point, bone in zip(mesh.influences['weight'], mesh.influences['point'], mesh.influences['bone']):
        out[point] += weight * (pose[bone] @ np.linalg.inv(bind[bone]) @ hom[point])[:3]
        total[point] += weight
    used = used_points(mesh)
    return (out / np.maximum(total, 1e-12)[:, None])[used], points[used]


def fit_affine(src, dst):
    """4x4 affine mapping src points onto dst (least squares)."""
    a = np.c_[src, np.ones(len(src))]
    m, *_ = np.linalg.lstsq(a, dst, rcond=None)
    out = np.eye(4)
    out[:3, :] = m.T
    return out


def deform_error(obj_mesh, arm, mesh, anim, seq, frame):
    """Largest distance between Blender's deformed mesh and the reference at a frame (1 = time 0)."""
    arm.animation_data.action = bpy.data.actions[f'{mesh.name}.{seq.name}']
    arm.animation_data.action_slot = arm.animation_data.action.slots[0]
    bpy.context.scene.frame_set(int(frame), subframe=frame - int(frame))
    got = vertices(obj_mesh, evaluated=True)
    posed, rest = reference_skinning(mesh, anim, seq, frame - 1.0)
    arm.animation_data.action = None
    bpy.context.scene.frame_set(1)
    placement = fit_affine(rest, vertices(obj_mesh))
    expected = posed @ placement[:3, :3].T + placement[:3, 3]
    return float(np.abs(got - expected).max())


# --- Tests -----------------------------------------------------------------------------------

def test_readers(root, expected):
    package = module('formats.ue2.package')
    skm = module('formats.ue2.skeletalmesh')
    animation = module('formats.ue2.animation')
    pkg = package.load_package(root / 'Animations' / 'TestChars.ukx')
    by_name = {e.name: e for e in pkg.exports}
    body = skm.read_skeletal_mesh(pkg, by_name['Abc_Body'])
    check([b.name for b in body.bones] == ['Root', 'Spine', 'Body Head'], f'bone names {[b.name for b in body.bones]}')
    check([b.parent for b in body.bones] == [0, 0, 1], 'bone parents')
    check(np.allclose(body.points, expected['points']), 'points')
    check(len(body.wedges) == len(expected['wedges']) and len(body.triangles) == len(expected['triangles']),
          'wedge / triangle counts')
    check([int(s) for s in body.triangles['smoothing']] == [t[2] for t in expected['triangles']], 'smoothing groups')
    check(len(body.influences) == len(expected['influences']), 'influence count')
    check(body.rot_origin == (0, -16384, 0) and body.mesh_origin == (0.0, 0.0, 45.0), 'RotOrigin / MeshOrigin')
    check([m.path for m in body.materials] == ['Skin', 'Plain'],     # exports: path inside the package
          f'materials {[m.path for m in body.materials]}')
    check(pkg.object_name(body.animation_ref) == 'animAbc', 'default animation set')
    check(body.source == 'base', 'base mesh source')

    stripped = skm.read_skeletal_mesh(pkg, by_name['Abc_Stripped'])
    check(stripped.source == 'lod', 'mesh without a base mesh is rebuilt from its LOD model')

    def corners(m):
        w = m.wedges[m.triangles['wedges'].ravel()]
        return sorted((tuple(np.round(m.points[x['point']], 4)), round(float(x['u']), 4), round(float(x['v']), 4))
                      for x in w)

    def weights(m):
        out = {}
        for wt, p, b in zip(m.influences['weight'], m.influences['point'], m.influences['bone']):
            out.setdefault(tuple(np.round(m.points[p], 4)), []).append((round(float(wt), 3), int(b)))
        return {k: sorted(v) for k, v in out.items()}
    check(corners(stripped) == corners(body), 'rebuilt LOD mesh has the same corners as the base mesh')
    check(weights(stripped) == weights(body), 'rebuilt LOD mesh has the same weights as the base mesh')
    check(sorted(stripped.triangles['material'].tolist()) == sorted(body.triangles['material'].tolist()),
          'rebuilt LOD mesh keeps the section materials')

    stream = np.array([0x00FFF006], np.uint32)                       # one influence, then nothing
    for bad, label in ((stream, 'truncated'), (np.array([0xF0000006, 0, 0, 0xFFFFFFFF], np.uint32), 'bad slot')):
        try:
            skm.decode_skinning_stream(bad, 1)
            check(False, f'{label} skinning stream accepted')
        except package.PackageError:
            pass

    head = skm.read_skeletal_mesh(pkg, by_name['HeadA'])
    check([m.path for m in head.materials] == ['OtherTex.Faces.Skin'], 'head material from another package')

    anim = animation.read_mesh_animation(pkg, by_name['animAbc'])
    check([s.name for s in anim.sequences] == ['idle', 'wave'], 'sequence names')
    idle, wave = anim.sequences
    check((idle.num_frames, idle.rate) == (10, 30.0), 'frames / rate')
    check(np.allclose(idle.tracks[0].times, [0.0, 9.0]), f'key times scaled by frames / track time: {idle.tracks[0].times}')
    check(len(wave.tracks) == 3, 'extra tracks beyond the bone list are dropped')
    q, p = animation.sample_track(idle.tracks[1], 2.0, idle.num_frames, rest_position=(0, 0, 0))
    half = (math.sin(0.15), 0.0, 0.0, math.cos(0.15))                # halfway between identity and X 0.6 rad
    check(np.allclose(q, half, atol=1e-6) and np.allclose(p, (0, 3, 40)), f'sampled key {q} {p}')
    q, p = animation.sample_track(idle.tracks[2], 3.0, idle.num_frames, rest_position=(1, 2, 3))
    check(np.allclose(p, (1, 2, 3)), 'tracks without position keys keep the rest position')
    print('[PASS] readers' if not FAILURES else '[....] readers')


def test_skeleton_math():
    sk = module('formats.ukx.skeleton')
    check(np.allclose(sk.rotator_matrix(0, 16384, 0)[:, 0], (0, 1, 0), atol=1e-9), 'yaw +16384 turns X to Y')
    q, repaired = sk.clean_rotations([(0, 0, 0, 1), (0, 0, 0, 0), (0, 0, 0, 2)], (0, 0, 0, 1))
    check(repaired == 2 and np.allclose(q, [(0, 0, 0, 1)] * 3), f'zero-length keys repaired: {q}, {repaired}')

    class Head:
        rot_origin, mesh_scale, mesh_origin = (0, -16384, 0), (1.0, 1.0, 1.0), (0.0, 0.0, 0.0)
    m = sk.head_attachment(Head())
    # The stock characters' heads were verified to sit like this (bone X up the neck, head facing -Y).
    check(np.allclose(m[:3, :3], [[0, 0, 1], [0, -1, 0], [1, 0, 0]], atol=1e-9), f'head rotation {m[:3, :3]}')
    check(np.allclose(m[:3, 3], (-0.8, 0, 0)), 'head offset')
    quats, locs = sk.pose_basis_keys((0.1, 0.2, 0.3, 0.927), (1, 2, 3), False, [(0.1, 0.2, 0.3, 0.927)], [(1, 2, 3)])
    check(np.allclose(quats, [(1, 0, 0, 0)], atol=1e-3) and np.allclose(locs, 0, atol=1e-9),
          f'the rest pose keys to an identity basis: {quats} {locs}')
    print('[PASS] skeleton maths' if not FAILURES else '[....] skeleton maths')


def test_import(root, expected):
    package = module('formats.ue2.package')
    skm = module('formats.ue2.skeletalmesh')
    animation = module('formats.ue2.animation')
    pkg = package.load_package(root / 'Animations' / 'TestChars.ukx')
    by_name = {e.name: e for e in pkg.exports}
    body = skm.read_skeletal_mesh(pkg, by_name['Abc_Body'])
    anim = animation.read_mesh_animation(pkg, by_name['animAbc'])

    reset()
    objs = do_import(root, mesh_filter='Abc_Body', head_mesh='TestChars.HeadA')
    arm, mesh_obj = objs.get('Abc_Body'), objs.get('Abc_Body_Mesh')
    head_arm, head_obj = objs.get('HeadA'), objs.get('HeadA_Mesh')
    if not check(all((arm, mesh_obj, head_arm, head_obj)), f'imported objects {sorted(objs)}'):
        return
    check(arm.type == 'ARMATURE' and mesh_obj.parent == arm, 'mesh is parented to its armature')
    check(any(m.type == 'ARMATURE' and m.object == arm for m in mesh_obj.modifiers), 'armature modifier')
    check([b.name for b in arm.data.bones] == ['Root', 'Spine', 'Body Head'], 'armature bones')
    verts = vertices(mesh_obj)
    for vi, bone in ((expected['spine_joint'], 'Spine'), (expected['head_joint'], 'Body Head')):
        joint = np.array(arm.matrix_world @ arm.data.bones[bone].head_local)
        check(np.allclose(verts[vi], joint, atol=1e-4), f'mesh vertex on the {bone} joint: {verts[vi]} vs {joint}')
    box = verts[:8].mean(axis=0)
    nose = verts[expected['nose']]
    check(nose[1] < box[1] - 5 and abs(nose[0] - box[0]) < 1e-3,
          f'Front View facing: the nose points to -Y ({nose} vs body {box})')

    me = mesh_obj.data
    outward = 0
    polygons = [poly for poly in me.polygons
                if not {expected['spine_joint'], expected['head_joint']} & set(poly.vertices)]   # not the sliver
    for poly in polygons:
        part = range(8) if poly.material_index == 0 else range(8, 12)
        centre = verts[list(part)].mean(axis=0)
        outward += np.dot(np.array(poly.normal), np.array(poly.center) - centre) > 0
    check(outward == len(polygons), f'{len(polygons) - outward} faces point inwards')
    check(all(p.use_smooth for p in me.polygons), 'smooth shading')
    check(len(me.uv_layers) == 1 and me.uv_layers[0].name == 'UVMap', 'UV map')
    groups = {g.index: g.name for g in mesh_obj.vertex_groups}
    w0 = {groups[g.group]: round(g.weight, 4) for g in me.vertices[0].groups}
    check(w0 == {'Root': 0.5, 'Spine': 0.5}, f'vertex weights {w0}')

    mats = [m.name for m in me.materials]
    head_mats = [m.name for m in head_obj.data.materials]
    check(mats == ['Skin', 'Plain'], f'body materials {mats}')
    check(len(head_mats) == 1 and head_mats[0] != 'Skin' and
          head_obj.data.materials[0].get('postal2_path') == 'OtherTex.Faces.Skin',
          f'same-named material from another package gets its own Blender material: {head_mats}')
    check(all(m.get('postal2_textured') for m in [*me.materials, *head_obj.data.materials]), 'materials textured')

    check(head_arm.parent == arm and head_arm.parent_type == 'BONE' and head_arm.parent_bone == 'Body Head',
          'head parented to the head bone')
    hv = vertices(head_obj)
    head_dir = hv[expected['head_nose']] - hv[:8].mean(axis=0)
    body_dir = nose - box
    check(np.dot(head_dir[:2], body_dir[:2]) / np.linalg.norm(head_dir[:2]) / np.linalg.norm(body_dir[:2]) > 0.99,
          f'the head faces the same way as the body: {head_dir} vs {body_dir}')
    check(hv[:, 2].mean() > verts[expected['head_joint']][2] - 5, 'the head sits at the head bone')

    names = sorted(a.name for a in bpy.data.actions)
    check(names == ['Abc_Body.idle', 'Abc_Body.wave'], f'actions {names}')
    idle = bpy.data.actions.get('Abc_Body.idle')
    if idle:
        check(tuple(idle.frame_range) == (1.0, 10.0), f'idle frame range {tuple(idle.frame_range)}')
        check(idle.use_fake_user and idle.get('postal2_rate') == 30.0, 'action fake user and rate')
        curves = [fc for layer in idle.layers for strip in layer.strips for bag in strip.channelbags for fc in bag.fcurves]
        check(len(curves) == 21, f'{len(curves)} curves (3 bones x 7)')
        root_loc = next((fc for fc in curves if fc.data_path == 'pose.bones["Root"].location' and fc.array_index == 1), None)
        check(root_loc is not None and [k.co[0] for k in root_loc.keyframe_points] == [1.0, 10.0],
              'key frames = 1 + scaled key times')
        check(all(k.interpolation == 'LINEAR' for fc in curves for k in fc.keyframe_points), 'linear keys')
    check(arm.animation_data is None or arm.animation_data.action is None, 'armature left in its rest pose')

    arm.animation_data_create()
    for seq in anim.sequences[:1]:
        for frame, tolerance in ((1.0, 1e-3), (10.0, 1e-3), (5.0, 0.1), (3.5, 0.1)):
            err = deform_error(mesh_obj, arm, body, anim, seq, frame)
            check(err < tolerance, f'{seq.name} frame {frame}: deformed mesh off by {err:.5f}')
    print('[PASS] import' if not FAILURES else '[....] import')


def test_options(root, expected):
    reset()
    result = run_importer(root, mesh_filter='Abc_Body', animation_filter='wave')
    check(result.repaired_keys == 1, f'repaired keys {result.repaired_keys}')
    check(any('damaged animation keys' in w for w in result.warnings), 'repaired keys are reported')

    reset()
    objs = do_import(root, mesh_filter='Abc_Body', facing='GAME', import_animations=False)
    verts = vertices(objs['Abc_Body_Mesh'])
    nose, box = verts[expected['nose']], verts[:8].mean(axis=0)
    check(nose[0] > box[0] + 5 and abs(nose[1] - box[1]) < 1e-3, f'As in Game facing: the nose points to +X {nose}')
    check(not bpy.data.actions, 'no actions when animations are off')
    low = verts[:, 2].min()

    reset()
    verts = vertices(do_import(root, mesh_filter='Abc_Body', facing='GAME', use_mesh_origin=True,
                               import_animations=False)['Abc_Body_Mesh'])
    check(math.isclose(verts[:, 2].min(), low - 45.0, abs_tol=1e-4), 'Game Origin offsets by MeshOrigin')

    reset()
    objs = do_import(root, mesh_filter='Abc_Body', transform_source='CUSTOM', scale=2.0, animation_filter='idle')
    verts = vertices(objs['Abc_Body_Mesh'])
    check(math.isclose(np.ptp(verts[:, 2]), 25.0, rel_tol=1e-5), f'scale 2 halves the mesh: height {np.ptp(verts[:, 2])}')
    package = module('formats.ue2.package')
    skm = module('formats.ue2.skeletalmesh')
    animation = module('formats.ue2.animation')
    pkg = package.load_package(root / 'Animations' / 'TestChars.ukx')
    by_name = {e.name: e for e in pkg.exports}
    body = skm.read_skeletal_mesh(pkg, by_name['Abc_Body'])
    anim = animation.read_mesh_animation(pkg, by_name['animAbc'])
    objs['Abc_Body'].animation_data_create()
    err = deform_error(objs['Abc_Body_Mesh'], objs['Abc_Body'], body, anim, anim.sequences[0], 10.0)
    check(err < 1e-3, f'animation at scale 2 off by {err:.5f}')

    reset()
    objs = do_import(root, mesh_filter='Abc_Stripped')
    names = sorted(a.name for a in bpy.data.actions)
    check(names == ['Abc_Stripped.idle', 'Abc_Stripped.wave'], f'animation set guessed from the names: {names}')
    stripped = vertices(objs['Abc_Stripped_Mesh'])
    check(len(objs['Abc_Stripped_Mesh'].data.polygons) == len(expected['triangles']), 'rebuilt mesh triangles')
    check(np.allclose(np.sort(stripped, axis=0), np.sort(vertices(do_import(
        root, mesh_filter='Abc_Body', import_animations=False)['Abc_Body_Mesh']), axis=0), atol=1e-4),
        'rebuilt mesh has the same vertices')

    reset()
    objs = do_import(root, mesh_filter='Abc_*', import_animations=False)
    a, b = vertices(objs['Abc_Body_Mesh']), vertices(objs['Abc_Stripped_Mesh'])
    check(a[:, 0].max() < b[:, 0].min() or b[:, 0].max() < a[:, 0].min(), 'Arrange in Row: no overlap')

    reset()
    objs = do_import(root, mesh_filter='Abc_Body', skins='TestChars.SkinB', head_mesh='TestChars.HeadA',
                     head_skins='TestChars.Plain', import_animations=False)
    check([m.name for m in objs['Abc_Body_Mesh'].data.materials] == ['SkinB', 'Plain'], 'Skins replace slot 0 only')
    check([m.name for m in objs['HeadA_Mesh'].data.materials] == ['Plain'], 'Head Skins')
    do_import(root, mesh_filter='Abc_Body', import_animations=False)
    check(sorted(m.name for m in bpy.data.materials if m.get('postal2_path')) == ['Plain', 'Skin', 'SkinB'],
          f'materials reused on a second import: {sorted(m.name for m in bpy.data.materials)}')

    reset()
    result = run_importer(root, mesh_filter='Abc_Body', head_mesh='TestChars.Nothing', animation_set='TestChars.none')
    check(any('Head mesh' in w for w in result.warnings), 'missing head mesh is reported')
    check(any('Animation set' in w for w in result.warnings), 'missing animation set is reported')
    reset()
    result = run_importer(root, mesh_filter='Abc_Body', head_mesh='TestChars.HeadA', head_bone='nope',
                          import_animations=False)
    check(any('no head bone' in w for w in result.warnings), 'unknown head bone is reported')
    print('[PASS] options' if not FAILURES else '[....] options')


def test_real_packages(folder: Path):
    package = module('formats.ue2.package')
    skm = module('formats.ue2.skeletalmesh')
    animation = module('formats.ue2.animation')
    importer = module('formats.ukx.importer')
    transform = module('core.transform')
    start = time.perf_counter()
    meshes = sets = 0
    errors, worst = [], (0.0, '')
    for path in sorted(folder.glob('*.ukx')):
        pkg = package.load_package(path)
        reset()
        opts = importer.UkxImportOptions(import_animations=False, import_textures=False,
                                         matrix=transform.get_unreal_to_blender_matrix(1.0, 'X', 'Z'))
        try:
            result = importer.import_packages(bpy.context, [path], opts)
        except Exception as e:  # noqa: BLE001
            errors.append(f'{path.name}: {type(e).__name__}: {e}')
            continue
        expected = len(pkg.exports_of_class(skm.SKELETAL_MESH_CLASS))
        meshes += len(result.armatures)
        if len(result.armatures) != expected:
            errors.append(f'{path.name}: {len(result.armatures)} of {expected} meshes imported')
        # Each animation set: play its first sequence on a mesh of the package with all of the set's bones.
        mesh_by_name = {}
        for exp in pkg.exports_of_class(skm.SKELETAL_MESH_CLASS):
            mesh_by_name[exp.name] = skm.read_skeletal_mesh(pkg, exp)
        for exp in pkg.exports_of_class(animation.MESH_ANIMATION_CLASS):
            anim = animation.read_mesh_animation(pkg, exp)
            anim_bones = {b.name.lower() for b in anim.bones}
            mesh = next((m for m in mesh_by_name.values() if {b.name.lower() for b in m.bones} <= anim_bones
                         and pkg.object_name(m.animation_ref) == exp.name), None)
            mesh = mesh or next((m for m in mesh_by_name.values() if {b.name.lower() for b in m.bones} <= anim_bones), None)
            if mesh is None or not anim.sequences:
                continue
            seq = anim.sequences[0]
            reset()
            opts = importer.UkxImportOptions(mesh_filter=mesh.name, import_textures=False,
                                             animation_set=f'{path.stem}.{exp.name}', animation_filter=seq.name,
                                             arrange_row=False,
                                             matrix=transform.get_unreal_to_blender_matrix(1.0, 'X', 'Z'))
            result = importer.import_packages(bpy.context, [path], opts)
            arm = result.armatures[0]
            arm.animation_data_create()
            for frame in (1.0, float(max(1, seq.num_frames))):
                if seq.num_frames <= 1 and frame > 1:
                    continue
                times = sorted({float(t) for tr in seq.tracks for t in tr.times})
                if frame > 1 and times and frame - 1.0 not in times:
                    frame = 1.0 + times[-1]
                err = deform_error(result.meshes[0], arm, mesh, anim, seq, frame)
                if err > worst[0]:
                    worst = (err, f'{path.stem}.{exp.name}.{seq.name} on {mesh.name} frame {frame}')
            sets += 1
    check(not errors, f'{len(errors)} package(s) failed: {errors[:5]}')
    check(worst[0] < 0.05, f'worst deformation error {worst[0]:.4f} ({worst[1]})')
    print(f'[{"PASS" if not errors and worst[0] < 0.05 else "FAIL"}] real packages: {meshes} skeletal meshes imported, '
          f'{sets} animation sets played (worst {worst[0]:.4f}: {worst[1]}) in {time.perf_counter() - start:.0f}s')


def main():
    argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
    parser = argparse.ArgumentParser(prog='skeletal_test')
    parser.add_argument('--packages', default=os.environ.get('POSTAL2_ANIMATIONS'))
    args = parser.parse_args(argv)

    addon = importlib.import_module(PACKAGE)
    addon.register()
    import ukx_fixture
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / 'game'
        expected = ukx_fixture.write_fixture(root)
        test_readers(root, expected)
        test_skeleton_math()
        test_import(root, expected)
        test_options(root, expected)
        reset()
    if args.packages:
        test_real_packages(Path(args.packages))
    else:
        print('[SKIP] real packages (pass -- --packages DIR or set POSTAL2_ANIMATIONS)')
    addon.unregister()
    if FAILURES:
        raise SystemExit(f'Skeletal test failed: {len(FAILURES)} check(s)')
    print('Skeletal test OK')


main()
