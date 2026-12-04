"""ASE export regression test.

Builds deterministic test scenes in a background Blender, exports each with the
add-on, and compares the output byte-for-byte with tests/golden/*.ase.

Run from anywhere:
    blender -b --factory-startup --python-exit-code 1 --python tests/export_regression.py
Regenerate golden files after an *intentional* output change:
    blender -b --factory-startup --python-exit-code 1 --python tests/export_regression.py -- --update
"""

import argparse
import importlib.util
import math
import sys
import tempfile
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix

sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parent.parent
GOLDEN_DIR = REPO / 'tests' / 'golden'

# --- Add-on API surface (update these when the add-on is renamed) -----------
MODULE_NAME = 'io_scene_postal2'
OP_EXPORT = 'postal2.ase_export'
OP_EXPORT_COLLECTION = 'postal2.ase_export_collection'


def export_settings(scene):
    return scene.postal2.ase_export


def transform_settings(scene):
    return scene.postal2.transform
# -----------------------------------------------------------------------------


def load_addon():
    spec = importlib.util.spec_from_file_location(
        MODULE_NAME, REPO / '__init__.py', submodule_search_locations=[str(REPO)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[MODULE_NAME] = module
    spec.loader.exec_module(module)
    module.register()
    return module


def call_operator(idname: str, expect: str = 'FINISHED', **kwargs):
    category, name = idname.split('.')
    datablocks_before = (len(bpy.data.meshes), len(bpy.data.objects))
    try:
        result = getattr(getattr(bpy.ops, category), name)(**kwargs)
    except RuntimeError as e:
        # bpy.ops raises when the operator reports an ERROR (it then returns CANCELLED).
        if expect != 'CANCELLED':
            raise
        print(f'  operator error (expected): {e}')
        return
    if expect not in result:
        raise RuntimeError(f'{idname} returned {result}, expected {expect}')
    datablocks_after = (len(bpy.data.meshes), len(bpy.data.objects))
    if datablocks_after != datablocks_before:
        raise RuntimeError(f'{idname} leaked datablocks: meshes/objects {datablocks_before} -> {datablocks_after}')


# --- Scene helpers -------------------------------------------------------------

def reset_property_group(pg):
    for prop in pg.bl_rna.properties:
        if prop.identifier != 'rna_type' and not prop.is_readonly:
            pg.property_unset(prop.identifier)
    if hasattr(pg, 'material_mapping'):
        pg.material_mapping.clear()


def reset_scene():
    for datablocks in (bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.collections):
        for datablock in list(datablocks):
            datablocks.remove(datablock)
    scene = bpy.context.scene
    reset_property_group(export_settings(scene))
    reset_property_group(transform_settings(scene))


def make_mesh_object(name, build, collection=None, smooth=False, uv=True):
    bm = bmesh.new()
    if uv:
        bm.loops.layers.uv.new('UVMap')
    build(bm)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    if smooth:
        mesh.shade_smooth()
    obj = bpy.data.objects.new(name, mesh)
    (collection or bpy.context.scene.collection).objects.link(obj)
    return obj


def material(name):
    return bpy.data.materials.get(name) or bpy.data.materials.new(name)


def mark_sharp(mesh, edge_indices):
    attr = mesh.attributes.get('sharp_edge') or mesh.attributes.new('sharp_edge', 'BOOLEAN', 'EDGE')
    for i in edge_indices:
        attr.data[i].value = True


def select_only(objects, active=None):
    # Removing/linking objects leaves stale (None) bases until the view layer is synced.
    bpy.context.view_layer.update()
    for obj in bpy.context.view_layer.objects:
        obj.select_set(False)
    for obj in objects:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = active or objects[0]


def cube(bm, size=2.0, matrix=Matrix.Identity(4)):
    bmesh.ops.create_cube(bm, size=size, matrix=matrix, calc_uvs=True)


def uv_sphere(bm, segments=16, rings=8):
    # Built by hand: bmesh.ops.create_uvsphere returns a different face order on every run.
    uv_layer = bm.loops.layers.uv.active
    top = bm.verts.new((0.0, 0.0, 1.0))
    rows = []
    for r in range(1, rings):
        theta = math.pi * r / rings
        rows.append([bm.verts.new((math.sin(theta) * math.cos(2 * math.pi * s / segments),
                                   math.sin(theta) * math.sin(2 * math.pi * s / segments),
                                   math.cos(theta))) for s in range(segments)])
    bottom = bm.verts.new((0.0, 0.0, -1.0))

    def add_face(verts, uvs):
        face = bm.faces.new(verts)
        if uv_layer is not None:
            for loop, uv in zip(face.loops, uvs):
                loop[uv_layer].uv = uv

    for s in range(segments):
        n = (s + 1) % segments
        u0, u1 = s / segments, (s + 1) / segments
        add_face((top, rows[0][s], rows[0][n]), ((u0, 1.0), (u0, 1 - 1 / rings), (u1, 1 - 1 / rings)))
        for r in range(rings - 2):
            v0, v1 = 1 - (r + 1) / rings, 1 - (r + 2) / rings
            add_face((rows[r][s], rows[r + 1][s], rows[r + 1][n], rows[r][n]),
                     ((u0, v0), (u0, v1), (u1, v1), (u1, v0)))
        add_face((rows[-1][s], bottom, rows[-1][n]), ((u0, 1 / rings), (u0, 0.0), (u1, 1 / rings)))


def cylinder(bm):
    bmesh.ops.create_cone(bm, cap_ends=True, segments=8, radius1=1.0, radius2=1.0, depth=2.0, calc_uvs=True)


def cone(bm):
    bmesh.ops.create_cone(bm, cap_ends=True, segments=6, radius1=1.0, radius2=0.0, depth=2.0, calc_uvs=True)


# --- Cases -----------------------------------------------------------------------
# Each case builds its scene and performs one export into `path`.

def case_basic_cube(path):
    obj = make_mesh_object('SM_Cube', cube, smooth=True)
    mesh = obj.data
    mesh.materials.append(material('M_Wall'))
    mesh.materials.append(material('M_Floor'))
    for poly in mesh.polygons:
        poly.material_index = 1 if abs(poly.normal.z) > 0.5 else 0
    mark_sharp(mesh, range(4))
    uv2 = mesh.uv_layers.new(name='UV2')
    for loop_uv in uv2.data:
        loop_uv.uv = (loop_uv.uv[0] * 0.5 + 0.25, loop_uv.uv[1] * 0.5)
    select_only([obj])
    call_operator(OP_EXPORT, filepath=str(path))


def case_vertex_colors(path):
    obj = make_mesh_object('SM_Grid', lambda bm: bmesh.ops.create_grid(
        bm, x_segments=3, y_segments=3, size=2.0, calc_uvs=True))
    mesh = obj.data
    mesh.materials.append(material('M_Grid'))
    colors = mesh.color_attributes.new('Col', 'BYTE_COLOR', 'CORNER')
    mesh.color_attributes.active_color = colors
    for i, item in enumerate(colors.data):
        item.color_srgb = ((i % 7) / 6.0, (i % 5) / 4.0, (i % 3) / 2.0, 1.0)
    select_only([obj])
    call_operator(OP_EXPORT, filepath=str(path))


def case_collision(path):
    render = make_mesh_object('SM_Box', cube, smooth=False)
    render.data.materials.append(material('M_Box'))
    collision = make_mesh_object('MCDCX_SM_Box', lambda bm: cube(bm, size=2.2), uv=False)
    collision.location = (0.0, 0.0, 0.1)
    select_only([render, collision], active=render)
    call_operator(OP_EXPORT, filepath=str(path))


def build_multi_object_scene(collection=None):
    shared = material('M_Shared')
    sphere = make_mesh_object('SM_Sphere', uv_sphere, collection=collection, smooth=True)
    sphere.data.materials.append(shared)
    sphere.location = (-3.0, 0.0, 0.0)

    cyl = make_mesh_object('SM_Cylinder', cylinder, collection=collection)
    cyl.data.materials.append(shared)
    cyl.data.materials.append(material('M_Cap'))
    for poly in cyl.data.polygons:
        poly.material_index = 1 if abs(poly.normal.z) > 0.5 else 0
    cyl.scale = (-1.0, 1.0, 1.5)

    source = bpy.data.collections.new('InstanceSource')
    cone_obj = make_mesh_object('SM_Cone', cone, collection=source)
    cone_obj.data.materials.append(shared)
    cone_obj.location = (0.0, 0.0, 1.0)
    source.instance_offset = (0.0, 0.0, 1.0)
    instance = bpy.data.objects.new('Instance', None)
    instance.instance_type = 'COLLECTION'
    instance.instance_collection = source
    instance.location = (3.0, 0.0, 0.0)
    instance.rotation_euler = (0.0, 0.0, 0.5)
    (collection or bpy.context.scene.collection).objects.link(instance)
    return [sphere, cyl, instance]


def case_multi_object(path):
    objects = build_multi_object_scene()
    select_only(objects)
    call_operator(OP_EXPORT, filepath=str(path))


def case_collection_export(path):
    collection = bpy.data.collections.new('ExportCollection')
    bpy.context.scene.collection.children.link(collection)
    collection.instance_offset = (1.0, 0.0, 0.0)
    build_multi_object_scene(collection)
    call_operator(OP_EXPORT_COLLECTION, filepath=str(path), collection=collection.name)


def case_no_material(path):
    obj = make_mesh_object('SM_Monkey', lambda bm: bmesh.ops.create_monkey(bm), uv=False, smooth=True)
    select_only([obj])
    call_operator(OP_EXPORT, filepath=str(path))


def case_custom_transform(path):
    obj = make_mesh_object('SM_Cube', cube)
    obj.data.materials.append(material('M_Wall'))
    obj.location = (1.0, 2.0, 3.0)
    settings = transform_settings(bpy.context.scene)
    settings.scale = 2.5
    settings.forward_axis = '-Y'
    settings.up_axis = 'Z'
    select_only([obj])
    call_operator(OP_EXPORT, filepath=str(path))


def case_flat_sphere(path):
    # 128 flat faces -> more smoothing groups than the importer's 32 bits.
    obj = make_mesh_object('SM_FlatSphere', uv_sphere, smooth=False)
    obj.data.materials.append(material('M_Rock'))
    select_only([obj])
    call_operator(OP_EXPORT, filepath=str(path))


def case_material_rename(path):
    obj = make_mesh_object('SM_Cube', cube)
    obj.data.materials.append(material('M_Wall'))
    settings = export_settings(bpy.context.scene)
    settings.material_mode = 'MANUAL'
    item = settings.material_mapping.add()
    item.key = 'M_Wall'
    item.value = 'Walls_Brick01'
    select_only([obj])
    call_operator(OP_EXPORT, filepath=str(path))


# --- Expected failures: the export must be cancelled and write no file -------------------

def fail_non_latin1_material(path):
    obj = make_mesh_object('SM_Cube', cube)
    obj.data.materials.append(material('M_Стена'))  # Cyrillic, not Latin-1
    select_only([obj])
    call_operator(OP_EXPORT, expect='CANCELLED', filepath=str(path))


FAILURE_CASES = {
    'non_latin1_material': fail_non_latin1_material,
}


CASES = {
    'basic_cube': case_basic_cube,
    'vertex_colors': case_vertex_colors,
    'collision': case_collision,
    'multi_object': case_multi_object,
    'collection_export': case_collection_export,
    'no_material': case_no_material,
    'custom_transform': case_custom_transform,
    'flat_sphere': case_flat_sphere,
    'material_rename': case_material_rename,
}


def main():
    argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
    parser = argparse.ArgumentParser(prog='export_regression')
    parser.add_argument('--update', action='store_true', help='rewrite golden files instead of comparing')
    parser.add_argument('cases', nargs='*', help='subset of cases to run (default: all)')
    args = parser.parse_args(argv)

    load_addon()
    names = args.cases or list(CASES)
    failures = []
    with tempfile.TemporaryDirectory() as tmp:
        for name in names:
            reset_scene()
            out = Path(tmp) / f'{name}.ase'
            CASES[name](out)
            golden = GOLDEN_DIR / f'{name}.ase'
            if args.update:
                GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
                golden.write_bytes(out.read_bytes())
                print(f'[UPDATED] {name}')
            elif not golden.exists():
                failures.append(name)
                print(f'[MISSING] {name}: no golden file {golden}')
            elif golden.read_bytes() != out.read_bytes():
                failures.append(name)
                print(f'[FAIL] {name}: output differs from {golden}')
            else:
                print(f'[PASS] {name}')
        if not args.cases:
            for name, case in FAILURE_CASES.items():
                reset_scene()
                out = Path(tmp) / f'{name}.ase'
                case(out)
                if out.exists():
                    failures.append(name)
                    print(f'[FAIL] {name}: export was cancelled but still wrote {out.name}')
                else:
                    print(f'[PASS] {name} (cancelled as expected)')
    if failures:
        raise SystemExit(f'Export regression failed: {", ".join(failures)}')
    print(f'Export regression OK ({len(names)} cases' + ('' if args.cases else f' + {len(FAILURE_CASES)} failure cases') + ')')


main()
