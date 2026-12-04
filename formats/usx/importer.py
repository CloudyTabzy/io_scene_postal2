"""Build Blender objects from the StaticMesh exports of POSTAL 2 packages."""

import colorsys
import fnmatch
import math
import zlib
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import bmesh
import bpy
from bpy.types import Collection, Context, Material, Object
from mathutils import Matrix, Vector

from ..ase.model import COLLISION_PREFIX
from ..ase.smoothing import STORED_MASKS_ATTRIBUTE
from ..ue2.library import PackageLibrary, game_folders
from ..ue2.material import read_material, read_material_path
from ..ue2.package import Export, Package, PackageError, load_package
from ..ue2.staticmesh import STATIC_MESH_CLASS, MaterialSlot, StaticMesh, read_collision_polygons, read_static_mesh
from ..utx.materials import build_material

SMOOTHING_ATTRIBUTE = STORED_MASKS_ATTRIBUTE   # read back by the ASE exporter
COLOR_ATTRIBUTE = 'Col'
EMPTY_MATERIAL_NAME = 'None'     # same name the ASE exporter writes for an empty slot
WHITE = (255, 255, 255, 255)
QUAD_JOIN_ANGLE = math.radians(40.0)  # Blender's own Triangles to Quads default


def uv_map_name(channel: int) -> str:
    """Name of an imported UV channel (materials refer to them by these names)."""
    return 'UVMap' if channel == 0 else f'UVMap{channel + 1}'


@dataclass
class UsxImportOptions:
    mesh_filter: str = '*'
    create_collections: bool = True
    arrange_grid: bool = True
    geometry_source: str = 'RAW'
    use_smoothing_groups: bool = True
    store_smoothing_masks: bool = True
    join_quads: bool = False
    import_normals: bool = False
    vertex_colors: str = 'AUTO'
    material_naming: str = 'NAME'
    reuse_materials: bool = True
    preview_colors: bool = True
    import_collision: bool = True
    split_collision_hulls: bool = True
    import_textures: bool = True
    pack_images: bool = True
    texture_folders: tuple = ()      # extra package folders (the POSTAL 2 folder from the preferences)
    matrix: Matrix = field(default_factory=lambda: Matrix.Identity(4))  # Unreal -> Blender


@dataclass
class UsxImportResult:
    objects: list = field(default_factory=list)          # imported mesh objects (not collision)
    collision_objects: list = field(default_factory=list)
    triangles: int = 0
    skipped_triangles: int = 0
    textured_materials: int = 0
    warnings: list = field(default_factory=list)


@dataclass
class _MeshData:
    """Geometry in Blender space, ready for Mesh.from_pydata. Faces are triangles."""
    vertices: list = field(default_factory=list)
    faces: list = field(default_factory=list)
    face_materials: list = field(default_factory=list)
    face_masks: list | None = None                       # smoothing masks (raw source only)
    uv_layers: list = field(default_factory=list)        # per channel: flat [u, v, ...] per loop
    loop_colors: list = field(default_factory=list)      # per loop (r, g, b, a) bytes
    loop_normals: list | None = None                     # per loop normal (render source only)
    skipped: int = 0


# --- Geometry -----------------------------------------------------------------------------

def _mesh_data_from_raw(mesh: StaticMesh, matrix: Matrix) -> _MeshData:
    data = _MeshData(face_masks=[])
    vertex_index = {}
    unreal_vertices = []
    num_uvs = max((len(t.uvs) for t in mesh.raw_triangles), default=0)
    data.uv_layers = [[] for _ in range(num_uvs)]
    num_materials = max(1, len(mesh.materials))
    empty_uv = ((0.0, 0.0),) * 3

    for tri in mesh.raw_triangles:
        corners = []
        for position in tri.positions:
            index = vertex_index.get(position)
            if index is None:
                index = vertex_index[position] = len(unreal_vertices)
                unreal_vertices.append(position)
            corners.append(index)
        if len(set(corners)) < 3:
            data.skipped += 1
            continue
        data.faces.append(corners)
        data.face_materials.append(tri.material_index if 0 <= tri.material_index < num_materials else 0)
        data.face_masks.append(tri.smoothing_mask)
        for channel in range(num_uvs):
            for u, v in (tri.uvs[channel] if channel < len(tri.uvs) else empty_uv):
                data.uv_layers[channel] += (u, 1.0 - v)  # stored with V flipped (top-left origin)
        data.loop_colors += tri.colors

    data.vertices = [matrix @ Vector(p) for p in unreal_vertices]
    return data


def _mesh_data_from_render(mesh: StaticMesh, matrix: Matrix) -> _MeshData:
    data = _MeshData(loop_normals=[])
    data.vertices = [matrix @ Vector(p) for p in mesh.positions]
    normal_matrix = matrix.to_3x3().inverted().transposed()
    normals = [(normal_matrix @ Vector(n)).normalized() for n in mesh.normals]
    data.uv_layers = [[] for _ in mesh.uv_streams]
    has_colors = len(mesh.colors) == len(mesh.positions)

    for section_index, section in enumerate(mesh.sections):
        for t in range(section.num_triangles):
            first = section.first_index + 3 * t
            corners = list(mesh.indices[first:first + 3])
            if len(corners) < 3 or len(set(corners)) < 3:
                data.skipped += 1
                continue
            data.faces.append(corners)
            data.face_materials.append(section_index)
            for channel, stream in enumerate(mesh.uv_streams):
                for i in corners:
                    u, v = stream[i]
                    data.uv_layers[channel] += (u, 1.0 - v)
            data.loop_colors += [mesh.colors[i] if has_colors else WHITE for i in corners]
            data.loop_normals += [normals[i] for i in corners]
    return data


def _apply_smoothing(me: bpy.types.Mesh, masks: list):
    """Sharp edges between faces sharing no smoothing bit; flat faces where the mask is 0."""
    face_count = len(me.polygons)
    sharp_face = me.attributes.get('sharp_face') or me.attributes.new('sharp_face', 'BOOLEAN', 'FACE')
    sharp_face.data.foreach_set('value', [mask == 0 for mask in masks])

    loop_edges = [0] * len(me.loops)
    me.loops.foreach_get('edge_index', loop_edges)
    edge_faces = defaultdict(list)
    for face in range(face_count):
        for corner in range(3):
            edge_faces[loop_edges[face * 3 + corner]].append(face)
    sharp = [False] * len(me.edges)
    for edge, faces in edge_faces.items():
        if len(faces) > 1:
            # Two faceted (mask 0) faces need no sharp edge: they are flat-shaded already, and an
            # extra sharp edge would only stop Triangles to Quads from joining them.
            sharp[edge] = any(masks[a] & masks[b] == 0 and (masks[a] or masks[b])
                              for i, a in enumerate(faces) for b in faces[i + 1:])
    sharp_edge = me.attributes.get('sharp_edge') or me.attributes.new('sharp_edge', 'BOOLEAN', 'EDGE')
    sharp_edge.data.foreach_set('value', sharp)


def _join_quads(me: bpy.types.Mesh, masks: list | None):
    """Join triangle pairs into quads without losing smoothing, material, UV or color data."""
    bm = bmesh.new()
    try:
        bm.from_mesh(me)
        bm.faces.ensure_lookup_table()
        if masks is not None:
            # Temporary seams keep faces with different smoothing masks apart.
            for edge in bm.edges:
                faces = edge.link_faces
                if len(faces) == 2 and masks[faces[0].index] != masks[faces[1].index]:
                    edge.seam = True
        bmesh.ops.join_triangles(bm, faces=bm.faces[:], cmp_seam=True, cmp_sharp=True, cmp_uvs=True,
                                 cmp_vcols=True, cmp_materials=True,
                                 angle_face_threshold=QUAD_JOIN_ANGLE, angle_shape_threshold=QUAD_JOIN_ANGLE)
        for edge in bm.edges:
            edge.seam = False
        bm.to_mesh(me)
    finally:
        bm.free()


def _wants_colors(mode: str, loop_colors: list) -> bool:
    match mode:
        case 'ALWAYS':
            return bool(loop_colors)
        case 'NEVER':
            return False
        case _:
            return any(color != WHITE for color in loop_colors)


def _build_mesh(name: str, data: _MeshData, materials: list, options: UsxImportOptions) -> bpy.types.Mesh:
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(v) for v in data.vertices], [], data.faces, shade_flat=True)
    for material in materials:
        me.materials.append(material)
    me.polygons.foreach_set('material_index', data.face_materials)

    for channel, uvs in enumerate(data.uv_layers):
        layer = me.uv_layers.new(name=uv_map_name(channel))
        layer.uv.foreach_set('vector', uvs)

    if _wants_colors(options.vertex_colors, data.loop_colors):
        attribute = me.color_attributes.new(COLOR_ATTRIBUTE, 'BYTE_COLOR', 'CORNER')
        attribute.data.foreach_set('color_srgb', [c / 255.0 for color in data.loop_colors for c in color])
        me.color_attributes.active_color = attribute
        me.color_attributes.render_color_index = me.color_attributes.active_color_index

    if data.face_masks is not None:
        if options.use_smoothing_groups:
            _apply_smoothing(me, data.face_masks)
        if options.store_smoothing_masks:
            attribute = me.attributes.new(SMOOTHING_ATTRIBUTE, 'INT', 'FACE')
            # Masks are unsigned 32-bit; INT attributes are signed.
            attribute.data.foreach_set('value', [m - (1 << 32) if m & 0x80000000 else m for m in data.face_masks])
    else:
        me.shade_smooth()
        if options.import_normals and data.loop_normals:
            me.normals_split_custom_set([tuple(n) for n in data.loop_normals])

    if options.join_quads:
        _join_quads(me, data.face_masks)
    # No Mesh.validate(): it deletes faces sharing the same vertices in any order, which removes the
    # reversed duplicates game meshes use for double-sided surfaces. The input is already clean.
    return me


# --- Materials ----------------------------------------------------------------------------

def _preview_color(name: str) -> tuple:
    hue = (zlib.crc32(name.encode('utf-8')) % 360) / 360.0
    r, g, b = colorsys.hsv_to_rgb(hue, 0.45, 0.85)
    return r, g, b, 1.0


UV_MAP_NAMES = [uv_map_name(channel) for channel in range(8)]


class TextureContext:
    """Shared across one import: the package library, decoded images, and what was missing."""

    def __init__(self, folders, options):
        self.library = PackageLibrary(folders)
        self.options = options
        self.images = {}
        self.missing = set()        # material/texture paths that could not be read
        self.textured = 0

    def add_package(self, pkg):
        self.library._cache.setdefault(pkg.path.stem.lower(), pkg)


def _full_path(slot: MaterialSlot, pkg=None, textures=None) -> str | None:
    """'Package.Group.Name' of the slot's material. Slots keep exports of the mesh's own package
    without the package name, and a typed path may differ in case from the package's own names."""
    if slot.path is None:
        return None
    if slot.ref > 0 and pkg is not None:
        return f'{pkg.path.stem}.{slot.path}'
    if not slot.ref and textures is not None:
        found = textures.library.resolve_path(slot.path)
        if found is not None:
            return found[2]
    return slot.path


def _reusable_material(path: str | None, name: str) -> Material | None:
    """An existing material for this game material: one imported from it (whatever its name), else a
    material of the same name that was not imported from another game material."""
    if path is not None:
        for material in bpy.data.materials:
            if material.get('postal2_path') == path:
                return material
    material = bpy.data.materials.get(name)
    if material is not None and material.get('postal2_path') not in (None, '', path):
        return None     # same object name, different game material (e.g. two packages' 'Skin')
    return material


def get_material(slot: MaterialSlot, options, cache: dict, pkg=None, textures=None) -> Material:
    """The Blender material for a material slot, built from the game's material graph when textures
    are on. `slot.ref` is an object reference in `pkg`; without one, `slot.path` is resolved as a full
    'Package.Group.Name' path. `options` needs material_naming, reuse_materials, preview_colors and
    pack_images."""
    path = _full_path(slot, pkg, textures)
    if path is None:
        name = EMPTY_MATERIAL_NAME
    else:
        name = path.rpartition('.')[2] if options.material_naming == 'NAME' else path
    key = path or EMPTY_MATERIAL_NAME
    material = cache.get(key)
    if material is not None:
        return material
    material = _reusable_material(path, name) if options.reuse_materials else None
    created = material is None
    if created:
        material = bpy.data.materials.new(name)
        material['postal2_path'] = path or ''
        if options.preview_colors and path is not None:
            color = _preview_color(name)
            material.diffuse_color = color
            if material.node_tree is not None:
                bsdf = next((n for n in material.node_tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
                if bsdf is not None:
                    bsdf.inputs[0].default_value = color  # Base Color
    # Textures: for new materials, or for our own earlier untextured ones (never for user materials).
    ours = created or material.get('postal2_path')
    if textures is not None and path is not None and ours and not material.get('postal2_textured'):
        if slot.ref:
            root = read_material(textures.library, pkg, slot.ref)
        else:
            root = read_material_path(textures.library, path)
        builder = build_material(material, root, UV_MAP_NAMES, options.pack_images, textures.images)
        material['postal2_textured'] = not builder.missing    # retried on the next import if not
        material['postal2_class'] = root.class_name if root is not None else ''
        material['postal2_vertex_color'] = builder.uses_vertex_color
        textures.missing.update(builder.missing)
        textures.textured += 1
    cache[key] = material
    return material


# --- Collision ----------------------------------------------------------------------------

def _split_hulls(polygons: list) -> list:
    """Group polygons into connected pieces (shared exact vertex positions)."""
    parent = {}

    def find(v):
        root = v
        while parent.setdefault(root, root) != root:
            root = parent[root]
        while parent[v] != root:
            parent[v], v = root, parent[v]
        return root

    for poly in polygons:
        for v in poly[1:]:
            parent[find(v)] = find(poly[0])
    hulls = defaultdict(list)
    for poly in polygons:
        hulls[find(poly[0])].append(poly)
    return list(hulls.values())


def _build_collision_objects(pkg: Package, mesh: StaticMesh, owner: Object, collection: Collection,
                             options: UsxImportOptions, result: UsxImportResult):
    polygons = read_collision_polygons(pkg, mesh)
    if not polygons:
        return
    hulls = _split_hulls(polygons) if options.split_collision_hulls else [polygons]
    for i, hull in enumerate(hulls):
        vertex_index, vertices, faces = {}, [], []
        for poly in hull:
            face = []
            for p in poly:
                if p not in vertex_index:
                    vertex_index[p] = len(vertices)
                    vertices.append(tuple(options.matrix @ Vector(p)))
                face.append(vertex_index[p])
            if len(set(face)) >= 3:
                faces.append(face)
        name = f'{COLLISION_PREFIX}{mesh.name}' + (f'_{i + 1:02d}' if len(hulls) > 1 else '')
        me = bpy.data.meshes.new(name)
        me.from_pydata(vertices, [], faces, shade_flat=True)
        obj = bpy.data.objects.new(name, me)
        obj.parent = owner
        obj.display_type = 'WIRE'
        obj.hide_render = True
        collection.objects.link(obj)
        result.collision_objects.append(obj)


# --- Organisation -------------------------------------------------------------------------

def _mesh_filter(patterns: str):
    compiled = [p.strip().lower() for p in patterns.split(',') if p.strip()] or ['*']

    def wanted(exp: Export) -> bool:
        name, path = exp.name.lower(), exp.path.lower()
        return any(fnmatch.fnmatchcase(name, p) or fnmatch.fnmatchcase(path, p) for p in compiled)
    return wanted


def _target_collection(context: Context, pkg: Package, exp: Export, options: UsxImportOptions,
                       cache: dict) -> Collection:
    parent = context.collection or context.scene.collection
    if not options.create_collections:
        return parent
    root = cache.get(pkg.path)
    if root is None:
        root = cache[pkg.path] = bpy.data.collections.new(pkg.path.stem)
        parent.children.link(root)
    if not exp.group:
        return root
    key = (pkg.path, exp.group)
    group = cache.get(key)
    if group is None:
        group = cache[key] = bpy.data.collections.new(exp.group)
        root.children.link(group)
    return group


def _arrange_in_grid(objects: list):
    """Shelf-pack objects along +X, rows along -Y, using their mesh bounds."""
    if len(objects) < 2:
        return
    bounds = []
    for obj in objects:
        xs = [v.co.x for v in obj.data.vertices] or [0.0]
        ys = [v.co.y for v in obj.data.vertices] or [0.0]
        bounds.append((min(xs), max(xs), min(ys), max(ys)))
    sizes = sorted(max(b[1] - b[0], b[3] - b[2]) for b in bounds)
    gap = max(sizes[len(sizes) // 2] * 0.25, 1e-3)
    row_width = math.sqrt(sum((b[1] - b[0] + gap) * (b[3] - b[2] + gap) for b in bounds)) * 1.5
    x = y = row_depth = 0.0
    for obj, (min_x, max_x, min_y, max_y) in zip(objects, bounds):
        width, depth = max_x - min_x, max_y - min_y
        if x > 0.0 and x + width > row_width:
            x, y, row_depth = 0.0, y - row_depth - gap, 0.0
        obj.location = (x - min_x, y - max_y, 0.0)
        x += width + gap
        row_depth = max(row_depth, depth)


# --- Entry point --------------------------------------------------------------------------

def import_packages(context: Context, paths: list, options: UsxImportOptions) -> UsxImportResult:
    result = UsxImportResult()
    wanted = _mesh_filter(options.mesh_filter)
    material_cache, collection_cache = {}, {}
    textures = None
    if options.import_textures:
        folders = [f for path in map(Path, paths) for f in game_folders(path)] + list(options.texture_folders)
        textures = TextureContext(folders, options)

    for path in map(Path, paths):
        pkg = load_package(path)
        if textures is not None:
            textures.add_package(pkg)
        for exp in pkg.exports_of_class(STATIC_MESH_CLASS):
            if not wanted(exp):
                continue
            try:
                mesh = read_static_mesh(pkg, exp)
            except PackageError as e:
                result.warnings.append(f'{path.name}: {exp.path}: {e}')
                continue

            source = options.geometry_source
            if source == 'RAW' and not mesh.raw_triangles:
                result.warnings.append(f'{exp.path}: no original triangles stored, used render buffers')
                source = 'RENDER'
            data = (_mesh_data_from_raw if source == 'RAW' else _mesh_data_from_render)(mesh, options.matrix)
            slots = mesh.materials or [MaterialSlot(None)]
            materials = [get_material(slot, options, material_cache, pkg, textures) for slot in slots]

            me = _build_mesh(mesh.name, data, materials, options)
            # A material reading vertex colours needs the colour layer, white where the mesh has none.
            if (options.vertex_colors != 'NEVER' and COLOR_ATTRIBUTE not in me.color_attributes
                    and any(m.get('postal2_vertex_color') for m in materials)):
                attribute = me.color_attributes.new(COLOR_ATTRIBUTE, 'BYTE_COLOR', 'CORNER')
                attribute.data.foreach_set('color_srgb', [1.0] * (4 * len(me.loops)))
                me.color_attributes.active_color = attribute
            obj = bpy.data.objects.new(mesh.name, me)
            obj['postal2_package'] = path.name
            obj['postal2_path'] = mesh.path
            for flag, value in mesh.flags.items():
                obj[f'postal2_{flag}'] = value
            if mesh.physics_props_ref:
                obj['postal2_karma_props'] = True
            collection = _target_collection(context, pkg, exp, options, collection_cache)
            collection.objects.link(obj)
            result.objects.append(obj)
            result.triangles += len(data.faces)
            result.skipped_triangles += data.skipped

            if options.import_collision and mesh.collision_model_ref > 0:
                try:
                    _build_collision_objects(pkg, mesh, obj, collection, options, result)
                except PackageError as e:
                    result.warnings.append(f'{exp.path}: collision not imported: {e}')

    if textures is not None:
        result.textured_materials = textures.textured
        missing_packages = sorted(textures.library.missing)
        if textures.missing:
            note = f' (packages not found: {", ".join(missing_packages[:6])})' if missing_packages else ''
            result.warnings.append(f'{len(textures.missing)} material(s) or texture(s) could not be read and show a '
                                   f'preview colour{note}. If the packages are elsewhere, set the POSTAL 2 folder in '
                                   f'the add-on preferences')

    if options.arrange_grid:
        _arrange_in_grid(result.objects)

    for obj in context.selected_objects:
        obj.select_set(False)
    for obj in result.objects:
        obj.select_set(True)
    if result.objects:
        context.view_layer.objects.active = result.objects[0]
    return result
