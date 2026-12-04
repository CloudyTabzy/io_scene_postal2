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


def fail_invalid_material_names(path):
    obj = make_mesh_object('SM_Cube', cube)
    obj.data.materials.append(material('Walls\\Brick'))     # PostEd would keep only 'Brick'
    select_only([obj])
    call_operator(OP_EXPORT, expect='CANCELLED', filepath=str(path))


FAILURE_CASES = {
    'non_latin1_material': fail_non_latin1_material,
    'invalid_material_names': fail_invalid_material_names,
}


# --- Checks: assertions on behaviour (no golden files) ----------------------------------

def validation_module():
    return sys.modules[f'{MODULE_NAME}.formats.ase.validation']


def run_check(objects):
    select_only(objects)
    call_operator('postal2.ase_check')
    return validation_module().last_check


def export_and_parse(objects, path):
    """Export, then read what PostEd would store: per loop-corner colour bytes and face count."""
    select_only(objects)
    call_operator(OP_EXPORT, filepath=str(path))
    lines = path.read_text(encoding='latin-1').splitlines()
    cverts = [tuple(min(255, max(0, math.floor(float(x) * 255.0))) for x in line.split()[2:5])
              for line in lines if line.strip().startswith('*MESH_VERTCOL ')]
    cfaces = [tuple(int(x) for x in line.split()[2:5]) for line in lines if line.strip().startswith('*MESH_CFACE ')]
    verts = [tuple(float(x) for x in line.split()[2:5]) for line in lines if line.strip().startswith('*MESH_VERTEX ')]
    faces = [tuple(int(x) for x in line.split()[3:8:2]) for line in lines if line.strip().startswith('*MESH_FACE ')]
    return cverts, cfaces, verts, faces


def blender_bytes(mesh, name):
    """Per loop (r, g, b, a) bytes Blender shows for a colour attribute (vertex domain expanded)."""
    attribute = mesh.color_attributes[name]
    values = [tuple(min(255, max(0, math.floor(c * 255.0 + 0.5))) for c in d.color_srgb) for d in attribute.data]
    if attribute.domain == 'POINT':
        return [values[loop.vertex_index] for loop in mesh.loops]
    return values


def check_vertex_colors_exact(tmp):
    """Every byte value, byte and float attributes, corner and vertex domains: PostEd stores exactly what
    Blender shows (0.4.0 wrote linear values, so (40, 75, 135) came out as (5, 17, 61))."""
    problems = []
    obj = make_mesh_object('SM_Grid', lambda bm: bmesh.ops.create_grid(bm, x_segments=16, y_segments=16, size=2.0))
    obj.data.materials.append(material('M_Grid'))
    colors = obj.data.color_attributes.new('Col', 'BYTE_COLOR', 'CORNER')
    obj.data.color_attributes.active_color = colors
    for i, item in enumerate(colors.data):
        r, g, b = i % 256, (i * 7 + 3) % 256, (i * 13 + 5) % 256
        item.color_srgb = (r / 255.0, g / 255.0, b / 255.0, r / 255.0)
    cverts, *_ = export_and_parse([obj], tmp / 'bytes.ase')
    expected = [c[:3] for c in blender_bytes(obj.data, 'Col')]
    if cverts != expected:
        problems.append(f'byte corner colours differ at {sum(a != b for a, b in zip(cverts, expected))} corners')
    if len({c[0] for c in expected}) != 256:
        problems.append('test does not cover all 256 byte values')

    float_obj = make_mesh_object('SM_Float', cube)
    float_obj.data.materials.append(material('M_Grid'))
    point = float_obj.data.color_attributes.new('Paint', 'FLOAT_COLOR', 'POINT')
    float_obj.data.color_attributes.active_color = point
    for i, item in enumerate(point.data):
        item.color_srgb = (i / 7.0, 1.0 - i / 7.0, 0.5, 1.0)
    point.data[0].color = (1.5, -0.2, 0.3, 1.0)     # out of range: clamped, with a warning
    cverts, *_ = export_and_parse([float_obj], tmp / 'float.ase')
    expected = [c[:3] for c in blender_bytes(float_obj.data, 'Paint')]
    if cverts != expected:
        problems.append('float vertex-domain colours not exported exactly')
    result = validation_module().last_check
    if not any('clamped' in w for w in result.warnings):
        problems.append(f'no clamping warning: {result.warnings}')
    return problems


def check_mixed_vertex_colors(tmp):
    """One object without colours must not shift the colours of the others (and gets white)."""
    problems = []
    plain = make_mesh_object('SM_Plain', lambda bm: cube(bm, matrix=Matrix.Translation((-10.0, 0.0, 0.0))))
    painted = make_mesh_object('SM_Painted', lambda bm: cube(bm, matrix=Matrix.Translation((10.0, 0.0, 0.0))))
    for obj in (plain, painted):
        obj.data.materials.append(material('M_Box'))
    colors = painted.data.color_attributes.new('Col', 'BYTE_COLOR', 'CORNER')
    painted.data.color_attributes.active_color = colors
    for i, item in enumerate(colors.data):
        item.color_srgb = ((i * 9 % 256) / 255.0, (i * 5 % 256) / 255.0, 0.25, (i * 9 % 256) / 255.0)
    cverts, cfaces, verts, faces = export_and_parse([plain, painted], tmp / 'mixed.ase')
    expected = [c[:3] for c in blender_bytes(painted.data, 'Col')]
    if len(cverts) != len(plain.data.loops) + len(painted.data.loops) or len(cfaces) != len(faces):
        problems.append(f'colour list sizes: {len(cverts)} CVERTs, {len(cfaces)} CFACEs for {len(faces)} faces')
        return problems
    # ASE x = -Blender x, so the painted cube (Blender x = +10) has negative ASE x.
    painted_faces = [i for i, f in enumerate(faces) if verts[f[0]][0] < 0.0]
    offset = min(min(cfaces[i]) for i in painted_faces)
    for i, face in enumerate(cfaces):
        for index in face:
            got = cverts[index]
            want = expected[index - offset] if i in painted_faces else (255, 255, 255)
            if got != want:
                problems.append(f'face {i}: colour {got}, expected {want}')
                return problems
    result = validation_module().last_check
    if not any('SM_Plain' in w and 'white' in w for w in result.warnings):
        problems.append(f'no warning about the object without colours: {result.warnings}')
    return problems


def check_vertex_color_alpha(tmp):
    """Alpha painted separately from red is lost in PostEd: warned. Exporting colours adds the
    note on how POSTAL 2 shows them."""
    obj = make_mesh_object('SM_Alpha', cube)
    obj.data.materials.append(material('M_Box'))
    colors = obj.data.color_attributes.new('Col', 'BYTE_COLOR', 'CORNER')
    obj.data.color_attributes.active_color = colors
    for item in colors.data:
        item.color_srgb = (0.2, 0.4, 0.6, 0.5)
    result = run_check([obj])
    problems = []
    if not any('alpha' in w and 'red' in w for w in result.warnings):
        problems.append(f'no alpha warning: {result.warnings}')
    if not any('VertexColor' in n for n in result.notes):
        problems.append(f'no note on VertexColor materials: {result.notes}')
    return problems


def check_material_names(tmp):
    """Names PostEd can't match: errors block, warnings explain. All listed in one check."""
    problems = []
    names = ['Brick.001', 'Josh-textures.Sign01', 'Walls\\Brick', 'Say "hi"', 'M_Good']
    objects = []
    for i, name in enumerate(names):
        obj = make_mesh_object(f'SM_{i}', lambda bm, i=i: cube(bm, matrix=Matrix.Translation((4.0 * i, 0.0, 0.0))))
        obj.data.materials.append(material(name))
        objects.append(obj)
    result = run_check(objects)
    for name, severity in (('Walls\\Brick', 'errors'), ('Say "hi"', 'errors'),
                           ('Brick.001', 'warnings'), ('Josh-textures.Sign01', 'warnings')):
        if not any(f"'{name}'" in text for text in getattr(result, severity)):
            problems.append(f'{name}: expected in {severity}')
    if any("'M_Good'" in text for text in result.errors + result.warnings):
        problems.append('M_Good flagged')
    if len(result.errors) != 2:
        problems.append(f'expected 2 errors, got {result.errors}')
    return problems


def check_errors_collected(tmp):
    """Several blocking problems are all listed (not just the first), and nothing is written."""
    problems = []
    obj = make_mesh_object('SM_Slots', cube)
    obj.data.materials.append(None)                                  # empty slot
    obj.data.polygons[0].material_index = 3                          # slot that doesn't exist
    hull = make_mesh_object('MCDCX_Concave', lambda bm: bmesh.ops.create_monkey(bm), uv=False)
    result = run_check([obj, hull])
    for needle in ('empty', 'do not exist', 'not manifold'):
        if not any(needle in e for e in result.errors):
            problems.append(f'missing error "{needle}": {result.errors}')
    path = tmp / 'blocked.ase'
    select_only([obj, hull])
    call_operator(OP_EXPORT, expect='CANCELLED', filepath=str(path))
    if path.exists():
        problems.append('export with errors still wrote a file')
    return problems


def check_clean_scene(tmp):
    obj = make_mesh_object('SM_Cube', cube)
    obj.data.materials.append(material('M_Wall'))
    result = run_check([obj])
    return [] if result.ok and not result.warnings else [f'clean cube reported {result.errors + result.warnings}']


def ase_nodes_and_bitmaps(path):
    text = path.read_text(encoding='latin-1')
    nodes = [line.split('"')[1] for line in text.splitlines() if line.strip().startswith('*NODE_NAME')]
    bitmaps = [line.split('"')[1] for line in text.splitlines() if line.strip().startswith('*BITMAP')]
    return nodes, bitmaps


def check_collision_children(tmp):
    """MCDCX_ children of exported objects come along without being selected (option, on by default)."""
    problems = []
    render = make_mesh_object('SM_Box', cube)
    render.data.materials.append(material('M_Box'))
    hull = make_mesh_object('MCDCX_SM_Box', lambda bm: cube(bm, size=2.2), uv=False)
    hull.parent = render
    path = tmp / 'children.ase'
    select_only([render])
    call_operator(OP_EXPORT, filepath=str(path))
    nodes, _ = ase_nodes_and_bitmaps(path)
    if 'MCDCX_SM_Box' not in nodes:
        problems.append(f'collision child not exported: {nodes}')
    if not any('MCDCX_SM_Box' in n for n in validation_module().last_check.notes):
        problems.append('no note about the included collision child')
    export_settings(bpy.context.scene).include_collision_children = False
    path = tmp / 'no_children.ase'
    call_operator(OP_EXPORT, filepath=str(path))
    if 'MCDCX_SM_Box' in ase_nodes_and_bitmaps(path)[0]:
        problems.append('collision child exported with the option off')
    return problems


def check_object_linked_materials(tmp):
    """Object-linked material slots win over the mesh's own materials (they used to be ignored)."""
    problems = []
    obj = make_mesh_object('SM_Linked', cube)
    obj.data.materials.append(material('M_MeshLevel'))
    obj.material_slots[0].link = 'OBJECT'
    obj.material_slots[0].material = material('M_ObjectLevel')
    bare = make_mesh_object('SM_Bare', lambda bm: cube(bm, matrix=Matrix.Translation((5.0, 0.0, 0.0))))
    path = tmp / 'linked.ase'
    select_only([obj, bare])
    call_operator(OP_EXPORT, filepath=str(path))
    _, bitmaps = ase_nodes_and_bitmaps(path)
    if not any('M_ObjectLevel' in b for b in bitmaps) or any('M_MeshLevel' in b for b in bitmaps):
        problems.append(f'object-linked material not used: {bitmaps}')
    if not any("'SM_Bare' has no materials" in w for w in validation_module().last_check.warnings):
        problems.append('no warning for the object without materials')
    return problems


def check_manual_material_order(tmp):
    """Manual material mapping keeps the list order (it came from a set, so the order varied by run)."""
    names = ['M_E', 'M_B', 'M_D', 'M_A', 'M_C']
    obj = make_mesh_object('SM_Five', cube)
    for name in sorted(names):
        obj.data.materials.append(material(name))
    for i, poly in enumerate(obj.data.polygons):
        poly.material_index = i % 5
    settings = export_settings(bpy.context.scene)
    settings.material_mode = 'MANUAL'
    for name in names:
        item = settings.material_mapping.add()
        item.key = item.value = name
    path = tmp / 'order.ase'
    select_only([obj])
    call_operator(OP_EXPORT, filepath=str(path))
    order = [b.strip('\\').rsplit('.', 1)[0] for b in ase_nodes_and_bitmaps(path)[1]]
    return [] if order == names else [f'material order {order}, expected {names}']


def check_size_limits(tmp):
    """PostEd's 16-bit limits: the check function itself, and a real mesh whose second material
    would start past index 65,535 (22,050 triangles in the first)."""
    problems = []
    validation = validation_module()
    errors, warnings = validation.check_mesh_size([65536], 10, None)
    if not any('65,535 per material' in e for e in errors):
        problems.append('section over 65,535 triangles not an error')
    errors, warnings = validation.check_mesh_size([30000, 10], 100, None)
    if not any('start at index' in e for e in errors):
        problems.append('section start over 65,535 not an error')
    errors, warnings = validation.check_mesh_size([20000], 70000, None)
    if not any('distinct vertex positions' in e for e in errors):
        problems.append('over 65,536 positions not an error')
    errors, warnings = validation.check_mesh_size([20000], 30000, 70000)
    if errors or not any('about 70,000 vertices' in w for w in warnings):
        problems.append('estimated vertices over the limit not a warning')
    if validation.check_mesh_size([21000, 5], 30000, 40000) != ([], []):
        problems.append('a mesh within the limits was flagged')

    obj = make_mesh_object('SM_Big', lambda bm: bmesh.ops.create_grid(bm, x_segments=105, y_segments=105, size=50.0))
    obj.data.materials.append(material('M_Big'))
    obj.data.materials.append(material('M_Small'))
    obj.data.polygons[0].material_index = 1
    result = run_check([obj])
    if not any('Material #2 would start at index' in e for e in result.errors):
        problems.append(f'big mesh: expected the section start error, got {result.errors}')
    return problems


CHECKS = {
    'vertex_colors_exact': check_vertex_colors_exact,
    'collision_children': check_collision_children,
    'object_linked_materials': check_object_linked_materials,
    'manual_material_order': check_manual_material_order,
    'size_limits': check_size_limits,
    'mixed_vertex_colors': check_mixed_vertex_colors,
    'vertex_color_alpha': check_vertex_color_alpha,
    'material_names': check_material_names,
    'errors_collected': check_errors_collected,
    'clean_scene': check_clean_scene,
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
            for name, check in CHECKS.items():
                reset_scene()
                problems = check(Path(tmp))
                if problems:
                    failures.append(name)
                    print(f'[FAIL] {name}: ' + '; '.join(problems))
                else:
                    print(f'[PASS] {name} (check)')
    if failures:
        raise SystemExit(f'Export regression failed: {", ".join(failures)}')
    print(f'Export regression OK ({len(names)} cases' + ('' if args.cases else
          f' + {len(FAILURE_CASES)} failure cases + {len(CHECKS)} checks') + ')')


main()
