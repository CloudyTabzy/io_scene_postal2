"""Tests for ASE smoothing and game shading: formats/ase/smoothing.py (smoothing-group assignment),
formats/ase/game_shading.py (the game's normal rebuild) and the Game Shading Preview operators.

Run:
    blender -b --factory-startup --python-exit-code 1 --python tests/smoothing_test.py
"""

import importlib
import math
import sys
from pathlib import Path

from mathutils import Vector

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO.parent))
smoothing = importlib.import_module(f'{REPO.name}.formats.ase.smoothing')
SmoothingMesh = smoothing.SmoothingMesh
assign = smoothing.assign_smoothing

FAILURES = []


def check(condition, message):
    print(f'  [{"PASS" if condition else "FAIL"}] {message}')
    if not condition:
        FAILURES.append(message)


def edges(*pairs):
    return {(a, b) if a < b else (b, a) for a, b in pairs}


def cylinder(sides=8, offset=(0.0, 0.0, 0.0), stored=None):
    """Smooth sides, caps separated by sharp ring edges."""
    ox, oy, oz = offset
    positions = [(ox + math.cos(2 * math.pi * i / sides), oy + math.sin(2 * math.pi * i / sides), oz + z)
                 for z in (0.0, 1.0) for i in range(sides)]
    polygons = [(i, (i + 1) % sides, sides + (i + 1) % sides, sides + i) for i in range(sides)]
    polygons += [tuple(reversed(range(sides))), tuple(range(sides, 2 * sides))]
    sharp = edges(*[(i, (i + 1) % sides) for i in range(sides)], *[(sides + i, sides + (i + 1) % sides) for i in range(sides)])
    return SmoothingMesh(polygons, positions, [False] * len(polygons), sharp, stored)


def strip(x0, y0, quads=2, shared=None):
    """A row of quads along +X. Returns (positions, polygons)."""
    positions = [(x0 + i, y0 + j, 0.0) for j in (0, 1) for i in range(quads + 1)]
    n = quads + 1
    polygons = [(i, i + 1, n + i + 1, n + i) for i in range(quads)]
    return positions, polygons


def single_bit(mask):
    return mask != 0 and mask & (mask - 1) == 0


def test_basic():
    print('[TEST] basic regions')
    r = assign([cylinder()])
    sides, caps = r.masks[0][:8], r.masks[0][8:]
    check(len(set(sides)) == 1 and single_bit(sides[0]), f'cylinder sides share one group: {sides}')
    check(caps == [0, 0], f'lone cap faces are faceted: {caps}')
    check(r.unresolved_conflicts == 0 and r.split_regions == 0, "no diagnostics")

    # 4 quads; the middle vertical edge (2-7) is sharp -> two regions that must differ.
    positions, polygons = strip(0, 0, quads=4)
    r = assign([SmoothingMesh(polygons, positions, [False] * 4, edges((2, 7)))])
    m = r.masks[0]
    check(m[0] == m[1] and m[2] == m[3] and m[0] != m[2] and all(map(single_bit, m)), f'sharp edge splits regions: {m}')

    # Flat faces are always faceted.
    r = assign([SmoothingMesh(polygons, positions, [True] * 4, set())])
    check(r.masks[0] == [0, 0, 0, 0], f'flat faces: {r.masks[0]}')


def test_vertex_contact():
    print('[TEST] contact at a single vertex / across objects')
    # Two 2-quad strips sharing only vertex index 0 (a bowtie): different groups (the game smooths by position).
    positions = [(0, 0, 0), (1, 0, 0), (2, 0, 0), (0, 1, 0), (1, 1, 0), (2, 1, 0),
                 (-1, 0, 0), (-2, 0, 0), (0, -1, 0), (-1, -1, 0), (-2, -1, 0)]
    polygons = [(0, 1, 4, 3), (1, 2, 5, 4), (7, 6, 9, 10), (6, 0, 8, 9)]
    r = assign([SmoothingMesh(polygons, positions, [False] * 4, set())])
    m = r.masks[0]
    check(m[0] == m[1] and m[2] == m[3] and m[0] != m[2], f'vertex-only contact separates groups: {m}')

    # Two objects whose corners come within 0.005 (inside the 0.008 tolerance) -> different groups.
    pa, qa = strip(0, 0)
    pb, qb = strip(2.005, 0)
    r = assign([SmoothingMesh(qa, pa, [False] * 2, set()), SmoothingMesh(qb, pb, [False] * 2, set())])
    check(r.masks[0][0] != r.masks[1][0], f'near-coincident objects get different groups: {r.masks}')
    # 0.02 apart (outside the tolerance) -> free to share.
    pb, qb = strip(2.02, 0)
    r = assign([SmoothingMesh(qa, pa, [False] * 2, set()), SmoothingMesh(qb, pb, [False] * 2, set())])
    check(r.masks[0][0] == r.masks[1][0], f'separate objects may share a group: {r.masks}')


def test_limits():
    print('[TEST] more than 32 regions meeting')
    meshes = []
    for k in range(40):
        a = 2 * math.pi * k / 40
        positions = [(0.0, 0.0, 0.0), (math.cos(a), math.sin(a), 0.0), (2 * math.cos(a), 2 * math.sin(a), 0.0),
                     (0.0, 0.0, 1.0), (math.cos(a), math.sin(a), 1.0), (2 * math.cos(a), 2 * math.sin(a), 1.0)]
        meshes.append(SmoothingMesh([(0, 1, 4, 3), (1, 2, 5, 4)], positions, [False, False], set()))
    r = assign(meshes)
    groups = {mask for masks in r.masks for mask in masks}
    check(len(groups) == 32 and r.unresolved_conflicts > 0, f'32 groups used, unresolved {r.unresolved_conflicts}')

    # 34 two-triangle wings meet at the origin: 17 planes, each holding two opposite wings (twins
    # with the same normal). Two regions must share a group; each must share with its twin.
    positions, polygons, plane_of = [(0.0, 0.0, 0.0)], [], []
    for side in (1.0, -1.0):           # all first wings, then all twins
        for i in range(17):
            z = 0.05 + 0.9 * i / 16    # plane normals spread over a hemisphere (golden spiral)
            r, a = math.sqrt(1 - z * z), i * math.pi * (3 - math.sqrt(5))
            n = (r * math.cos(a), r * math.sin(a), z)
            u = (-math.sin(a), math.cos(a), 0.0)                                       # in-plane
            w = (n[1] * u[2] - n[2] * u[1], n[2] * u[0] - n[0] * u[2], n[0] * u[1] - n[1] * u[0])
            first = len(positions)
            for d in (-0.1 * side, 0.0, 0.1 * side):     # keeps the twin's winding (same normal)
                positions.append(tuple(side * (math.cos(d) * u[k]) + math.sin(d) * w[k] for k in range(3)))
            polygons += [(0, first, first + 1), (0, first + 1, first + 2)]
            plane_of += [i, i]
    r = assign([SmoothingMesh(polygons, positions, [False] * len(polygons), set())])
    by_group = {}
    for face, mask in enumerate(r.masks[0]):
        by_group.setdefault(mask, set()).add(plane_of[face])
    shared = [planes for planes in by_group.values() if len(planes) > 1]
    twins_only = all(len(planes) == 1 for planes in by_group.values())
    check(len(by_group) == 32 and twins_only and r.unresolved_conflicts == 2,
          f'forced merges join twins only ({len(by_group)} groups, unresolved {r.unresolved_conflicts}, {shared})')


def test_crease():
    print('[TEST] crease ending inside a smooth surface')
    # 3x3 quads (face = 3y + x); a sharp crease along x = 1 from y = 0 to y = 2 does not split the
    # region. Faces across the crease must share no group; every smooth edge must share one.
    positions = [(x, y, 0.0) for y in range(4) for x in range(4)]
    polygons = [(y * 4 + x, y * 4 + x + 1, (y + 1) * 4 + x + 1, (y + 1) * 4 + x) for y in range(3) for x in range(3)]
    sharp = edges((1, 5), (5, 9))
    mesh = SmoothingMesh(polygons, positions, [False] * 9, sharp)
    r = assign([mesh])
    m = r.masks[0]
    apart = [(0, 1), (3, 4), (0, 4), (3, 1)]    # faces in different fans at vertex 1 or 5
    smooth = [faces for edge, faces in smoothing._edge_faces(mesh).items()
              if len(faces) == 2 and edge not in sharp]
    check(r.split_regions == 1, f'region split ({r.split_regions})')
    check(all(m[a] & m[b] == 0 for a, b in apart), f'crease stays sharp: {[hex(x) for x in m]}')
    check(all(m[a] & m[b] for a, b in smooth), 'every smooth edge shares a group')

    # A closed crease loop separates the regions: no split needed.
    positions = [(x, y, 0.0) for y in range(4) for x in range(4)]
    ring = edges((5, 6), (6, 10), (10, 9), (9, 5))
    r = assign([SmoothingMesh(polygons, positions, [True if f == 4 else False for f in range(9)], ring)])
    check(r.split_regions == 0 and r.masks[0][4] == 0, f'closed loop: no split, centre faceted ({r.masks[0]})')


def test_writer():
    print('[TEST] ASE smoothing values')
    writer = importlib.import_module(f'{REPO.name}.formats.ase.writer')
    datum = writer.smoothing_datum
    check(datum(0) == '\t' and type(datum(0)) is writer.RawText, 'faceted: empty value (tab)')
    check(datum(1) == 1 and datum(0x80000000) == 32, 'single groups as numbers (bit 31 = group 32)')
    check(datum(0b10011) == '1,2,5' and type(datum(0b10011)) is str, 'several groups as a quoted list')
    try:
        datum(1 << 32)
        check(False, 'masks wider than 32 bits are rejected')
    except ValueError:
        check(True, 'masks wider than 32 bits are rejected')


def test_stored():
    print('[TEST] stored masks')
    masks = [32] * 8 + [0, 0]
    r = assign([cylinder(stored=masks)])
    check(r.used_stored == [True] and r.masks[0] == masks, f'consistent masks kept exactly: {r.masks[0]}')
    high = [0x80000000] * 8 + [0, 0]
    r = assign([cylinder(stored=high)])
    check(r.masks[0] == high, 'bit 31 kept')

    stale = cylinder(stored=masks)
    stale.sharp_edges -= edges(*[(i, (i + 1) % 8) for i in range(8)])   # bottom ring no longer sharp
    r = assign([stale])
    check(r.used_stored == [False], 'stale masks fall back to computed')
    multi = [0b1011] * 8 + [0, 0]
    r = assign([cylinder(stored=multi)])
    check(r.used_stored == [True] and r.masks[0] == multi, f'multi-group masks kept exactly: {r.masks[0][:2]}')
    flattened = cylinder(stored=masks)
    flattened.flat[0] = True
    r = assign([flattened])
    check(r.used_stored == [False] and r.masks[0][0] == 0, 'a flattened face invalidates stored masks')

    # Two stored meshes touching (shared cap ring position) with the same bit: one is remapped.
    a = cylinder(stored=masks)
    b = cylinder(offset=(0.0, 0.0, 1.0), stored=masks)
    r = assign([a, b])
    check(r.used_stored == [True, True] and r.masks[0][:8] == masks[:8], f'first mesh exact: {r.masks[0][:8]}')
    check(len(set(r.masks[1][:8])) == 1 and r.masks[1][0] != r.masks[0][0], f'second mesh remapped: {r.masks[1][:8]}')


def blender_oracle(label, obj, expect_split=False, max_lost=None):
    """Compare the exported masks (one per loop triangle, as written to the ASE) with Blender's own
    shading. Loops of one vertex with equal corner normals lie in one smoothing fan. The game
    smooths two triangles at a shared vertex when their masks share a bit, so: different fans must
    never share (added smoothing); the same fan should share, and may only fail where it is
    impossible: the two triangles share another vertex at which Blender shades them apart (the tip
    of a crease), and one mask per triangle cannot satisfy both vertices."""
    builder = importlib.import_module(f'{REPO.name}.formats.ase.builder')
    me = obj.data
    mesh = builder._smoothing_mesh(me, [tuple(v.co) for v in me.vertices], False)
    r = assign([mesh])
    masks = r.masks[0]
    corner = {}                       # (triangle, vertex) -> Blender corner normal
    at_vertex = {}
    for t, lt in enumerate(me.loop_triangles):
        for v, li in zip(lt.vertices, lt.loops):
            corner[t, v] = tuple(me.corner_normals[li].vector)
            at_vertex.setdefault(v, []).append(t)

    def same_fan(a, b, v):
        return max(abs(p - q) for p, q in zip(corner[a, v], corner[b, v])) < 1e-4

    added = lost = avoidable = 0
    for v, faces in at_vertex.items():
        for i, a in enumerate(faces):
            for b in faces[i + 1:]:
                share = masks[a] & masks[b] != 0
                if share and not same_fan(a, b, v):
                    added += 1
                elif same_fan(a, b, v) and not share and not (mesh.flat[a] or mesh.flat[b]):
                    lost += 1
                    others = (set(mesh.polygons[a]) & set(mesh.polygons[b])) - {v}
                    avoidable += not any(not same_fan(a, b, w) for w in others)
    check(added == 0 and avoidable == 0 and (r.split_regions > 0) == expect_split
          and (max_lost is None or lost <= max_lost),
          f'{label}: added {added}, lost {lost} (avoidable {avoidable}), '
          f'split regions {r.split_regions}, unresolved {r.unresolved_conflicts}')
    return lost


def test_blender_shading():
    print('[TEST] exported smoothing vs Blender shading')
    import bmesh
    import bpy

    def mark_sharp(obj, degrees):
        me = obj.data
        bm = bmesh.new()
        bm.from_mesh(me)
        for face in bm.faces:
            face.smooth = True
        for edge in bm.edges:
            edge.smooth = not (edge.is_manifold and edge.calc_face_angle(0.0) > math.radians(degrees))
        bm.to_mesh(me)
        bm.free()
        me.update()

    bpy.ops.mesh.primitive_monkey_add()
    monkey = bpy.context.active_object
    # Upper bounds on lost pairs (all unavoidable, at crease tips) catch regressions. Assigning
    # groups per triangle rather than per polygon lost 257 pairs instead of 43 at 30 degrees.
    for degrees, max_lost in ((30, 43), (60, 59)):
        mark_sharp(monkey, degrees)
        blender_oracle(f'Suzanne, sharp above {degrees} deg', monkey, expect_split=True, max_lost=max_lost)

    # Wavy grid with a crease that ends inside the surface. Asymmetric, so the fans on the two
    # sides of the crease never have equal normals (which would fool the oracle).
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=8, y_subdivisions=8, size=4.0)
    grid = bpy.context.active_object
    for v in grid.data.vertices:
        v.co.z = 0.3 * math.sin(1.7 * v.co.x + 0.5) * math.cos(1.3 * v.co.y + 0.3)   # asymmetric
    bm = bmesh.new()
    bm.from_mesh(grid.data)
    for face in bm.faces:
        face.smooth = True
    for edge in bm.edges:
        (x0, y0, _), (x1, y1, _) = (edge.verts[0].co, edge.verts[1].co)
        edge.smooth = not (abs(x0) < 1e-4 and abs(x1) < 1e-4 and min(y0, y1) >= -1.0 - 1e-4)
    bm.to_mesh(grid.data)
    bm.free()
    blender_oracle('grid with a crease ending inside', grid, expect_split=True, max_lost=1)

    bpy.ops.mesh.primitive_cylinder_add(vertices=24)
    cylinder_obj = bpy.context.active_object
    mark_sharp(cylinder_obj, 30)
    blender_oracle('cylinder, sharp above 30 deg', cylinder_obj)


def close(a, b, tolerance=1e-5):
    return all(abs(x - y) <= tolerance for x, y in zip(a, b))


def test_game_normals():
    print('[TEST] game normal rebuild')
    gs = importlib.import_module(f'{REPO.name}.formats.ase.game_shading')
    quad = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)]
    n = gs.game_corner_normals(quad, [(0, 1, 2), (0, 2, 3)], [1, 1])
    check(all(close(c, (0.0, 0.0, 1.0)) for corners in n for c in corners), 'planar quad: face normal everywhere')

    # Triangle A in the XY plane (normal +Z), B in the XZ plane (normal +Y), sharing edge 0-1.
    fold = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)]
    faces = [(0, 1, 2), (1, 0, 3)]
    s = 1.0 / math.sqrt(2.0)
    n = gs.game_corner_normals(fold, faces, [4, 4])
    check(close(n[0][0], (0.0, s, s)) and close(n[0][1], (0.0, s, s)) and close(n[0][2], (0.0, 0.0, 1.0))
          and close(n[1][2], (0.0, 1.0, 0.0)), 'shared group: averaged at the shared corners only')
    for masks in ([1, 2], [0, 0]):
        n = gs.game_corner_normals(fold, faces, masks)
        check(all(close(c, (0.0, 0.0, 1.0)) for c in n[0]) and all(close(c, (0.0, 1.0, 0.0)) for c in n[1]),
              f'masks {masks}: own normals only')
    n = gs.game_corner_normals(fold, faces, [3, 6])
    check(close(n[0][0], (0.0, s, s)), 'masks sharing one bit (3 & 6) smooth together')

    # Unconnected triangles whose corners lie within / beyond the 0.008 tolerance.
    for gap, smoothed in ((0.005, True), (0.02, False)):
        pts = fold + [(1.0 + gap, 0.0, 0.0), (0.0, gap, 0.0), (0.0, 0.0, 1.0)]
        n = gs.game_corner_normals(pts, [(0, 1, 2), (4, 5, 6)], [1, 1])
        check(close(n[0][0], (0.0, s, s), 1e-2) == smoothed, f'corners {gap} apart smoothed: {smoothed}')


def expected_game_normals(me):
    """Independent check for a mesh made of triangles that all share one smoothing group: the game
    normal at a vertex is the normalised sum of the unit normals of all triangles touching it."""
    sums = {}
    for poly in me.polygons:
        for v in poly.vertices:
            sums[v] = sums.get(v, Vector()) + poly.normal
    return {v: n.normalized() for v, n in sums.items()}


def test_preview():
    print('[TEST] Game Shading Preview')
    import bpy
    addon = importlib.import_module(REPO.name)
    addon.register()
    preview_mod = sys.modules[f'{REPO.name}.formats.ase.preview']
    builder = importlib.import_module(f'{REPO.name}.formats.ase.builder')
    traversal = importlib.import_module(f'{REPO.name}.core.traversal')
    scene = bpy.context.scene
    settings = scene.postal2

    def reset():
        bpy.ops.postal2.game_shading_preview_clear() if preview_mod.preview_objects() else None
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj)
        bpy.context.view_layer.update()

    def select_only(*objects):
        for obj in bpy.context.view_layer.objects:
            obj.select_set(obj in objects)
        bpy.context.view_layer.objects.active = objects[0]

    def smooth_cube(name='Cube'):
        bpy.ops.mesh.primitive_cube_add(size=2.0)
        obj = bpy.context.active_object
        obj.name = name
        obj.data.shade_smooth()
        return obj

    def preview_matches(obj, flip=1.0):
        """Preview corner normals against the independent game rule on its own triangles."""
        p = preview_mod.preview_objects()[0]
        expected = expected_game_normals(p.data)
        worst = max((Vector(p.data.corner_normals[loop.index].vector) - flip * expected[loop.vertex_index]).length
                    for loop in p.data.loops)
        return worst < 1e-3, worst     # custom normals are stored compressed

    # Flat cube: the game shades it faceted, exactly like Blender.
    reset()
    bpy.ops.mesh.primitive_cube_add(size=2.0)
    cube = bpy.context.active_object
    meshes_before = set(bpy.data.meshes.keys())
    select_only(cube)
    check('FINISHED' in bpy.ops.postal2.game_shading_preview(), 'preview operator runs')
    previews = preview_mod.preview_objects()
    p = previews[0] if previews else None
    check(len(previews) == 1 and cube.hide_get() and p.data.has_custom_normals, 'one preview, original hidden')
    check(p is not None and p[preview_mod.MAX_PROPERTY] < 1e-3, 'flat cube: no difference from Blender')
    check(p is not None and preview_mod.DEVIATION_COLOR_ATTRIBUTE in p.data.color_attributes
          and preview_mod.DEVIATION_VALUE_ATTRIBUTE in p.data.attributes, 'deviation attributes present')
    check('FINISHED' in bpy.ops.postal2.game_shading_preview_clear(), 'clear operator runs')
    check(not preview_mod.preview_objects() and not cube.hide_get() and cube.select_get()
          and set(bpy.data.meshes.keys()) == meshes_before
          and not any(c.get(preview_mod.PREVIEW_COLLECTION_PROPERTY) for c in bpy.data.collections),
          'clear: original shown and selected, nothing left behind')

    # Smooth cube: the game counts each triangle once, so the preview differs from Blender.
    reset()
    cube = smooth_cube()
    select_only(cube)
    bpy.ops.postal2.game_shading_preview()
    ok, worst = preview_matches(cube)
    p = preview_mod.preview_objects()[0]
    check(ok and p[preview_mod.MAX_PROPERTY] > 1.0, f'smooth cube: game rule reproduced (worst {worst:.1e}), '
          f'max difference {p[preview_mod.MAX_PROPERTY]:.1f} deg')

    # Mirrored object, custom export axes and scale, and the invert-normals fix.
    reset()
    cube = smooth_cube()
    cube.scale.x = -1.0
    select_only(cube)
    bpy.ops.postal2.game_shading_preview()
    ok, worst = preview_matches(cube)
    check(ok, f'negative scale: normals still outward (worst {worst:.1e})')
    bpy.ops.postal2.game_shading_preview_clear()
    settings.transform.scale, settings.transform.forward_axis = 3.0, 'Y'
    select_only(cube)
    bpy.ops.postal2.game_shading_preview()
    ok, worst = preview_matches(cube)
    check(ok, f'custom export axes and scale (worst {worst:.1e})')
    settings.transform.scale, settings.transform.forward_axis = 1.0, 'X'
    bpy.ops.postal2.game_shading_preview_clear()
    settings.ase_export.should_invert_normals = True
    select_only(cube)
    bpy.ops.postal2.game_shading_preview()
    ok, worst = preview_matches(cube, flip=-1.0)
    check(ok, f'Invert Normals: the preview shows the flipped normals the game gets (worst {worst:.1e})')
    settings.ase_export.should_invert_normals = False

    # Collection instance: previewed in place, hidden through its instancer.
    reset()
    source = smooth_cube('Instanced')
    inst_collection = bpy.data.collections.new('Instanced Collection')
    for c in list(source.users_collection):
        c.objects.unlink(source)
    inst_collection.objects.link(source)
    instancer = bpy.data.objects.new('Instancer', None)
    instancer.instance_type = 'COLLECTION'
    instancer.instance_collection = inst_collection
    instancer.location = (10.0, 0.0, 0.0)
    scene.collection.objects.link(instancer)
    bpy.context.view_layer.update()
    select_only(instancer)
    bpy.ops.postal2.game_shading_preview()
    previews = preview_mod.preview_objects()
    check(len(previews) == 1 and close(previews[0].matrix_world.translation, (10.0, 0.0, 0.0))
          and instancer.hide_get(), 'collection instance: previewed in place, instancer hidden')
    bpy.ops.postal2.game_shading_preview_clear()
    check(not instancer.hide_get(), 'collection instance: instancer shown again')
    bpy.data.collections.remove(inst_collection)

    # The exporter never exports a preview.
    reset()
    cube = smooth_cube()
    select_only(cube)
    bpy.ops.postal2.game_shading_preview()
    other = smooth_cube('Other')
    p = preview_mod.preview_objects()[0]
    options = builder.ASEBuildOptions()
    ase = builder.build_ase(bpy.context, options, traversal.dfs_objects_recursive([p, other]))
    check(len(ase.geometry_objects[0].faces) == 12 and any('Skipped 1' in w for w in ase.warnings),
          'builder skips preview objects with a warning')

    # A real model: close to the separate measurement (mean about 4.6 degrees).
    reset()
    bpy.ops.mesh.primitive_monkey_add(size=60.0)
    monkey = bpy.context.active_object
    bpy.ops.object.shade_auto_smooth(angle=math.radians(45.0))
    select_only(monkey)
    bpy.ops.postal2.game_shading_preview()
    p = preview_mod.preview_objects()[0]
    mean = p[preview_mod.MEAN_PROPERTY]
    check(3.5 < mean < 6.0 and len(p.data.polygons) == 968, f'Suzanne, Auto Smooth 45: mean difference {mean:.2f} deg')
    reset()
    addon.unregister()


def main():
    test_basic()
    test_vertex_contact()
    test_limits()
    test_crease()
    test_stored()
    test_writer()
    test_blender_shading()
    test_game_normals()
    test_preview()
    if FAILURES:
        raise SystemExit(f'Smoothing test failed: {len(FAILURES)} check(s)')
    print('Smoothing test OK')


main()
