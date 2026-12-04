"""Game Shading Preview: show in Blender how POSTAL 2 will shade the exported static mesh.

The ASE model is built exactly as the exporter would build it (same objects, settings and smoothing
groups, all objects merged into one mesh). The game's normals are rebuilt from it (game_shading.py)
and put on preview copies of the objects as custom normals, in place of the originals. A corner
colour attribute shows how far each normal is from Blender's own.

It is a measure, not the game's renderer: lighting, materials and the editor's vertex welding are
not reproduced, only the normals the game builds.
"""

import math
from collections import defaultdict
from dataclasses import dataclass, field

import bpy
from bpy.types import Context, Mesh, Object
from mathutils import Vector

from .builder import ASEBuildOptions, build_ase
from .game_shading import game_corner_normals
from .model import PREVIEW_SOURCE_PROPERTY, is_collision_name

PREVIEW_COLLECTION_NAME = 'POSTAL 2 Game Shading Preview'
PREVIEW_COLLECTION_PROPERTY = 'postal2_preview_collection'
PREVIEW_SUFFIX = ' (Game Shading)'
HIDDEN_PROPERTY = 'postal2_preview_hidden'          # object this preview hid ('' if none)
MEAN_PROPERTY = 'postal2_preview_mean_deviation'    # degrees
MAX_PROPERTY = 'postal2_preview_max_deviation'      # degrees
DEVIATION_COLOR_ATTRIBUTE = 'Game Shading Deviation'
DEVIATION_VALUE_ATTRIBUTE = 'postal2_shading_deviation'   # FLOAT per corner, degrees


class PreviewError(Exception):
    pass


@dataclass
class PreviewResult:
    objects: list = field(default_factory=list)
    deviations: list = field(default_factory=list)   # degrees, per previewed corner
    warnings: list = field(default_factory=list)

    def summary(self) -> str:
        values = sorted(self.deviations)
        if not values:
            return f'Game shading preview: {len(self.objects)} object(s)'
        count = len(values)
        within = 100.0 * sum(v <= 5.0 for v in values) / count
        return (f'Game shading preview: {len(self.objects)} object(s), {count} corners. Difference from '
                f'Blender: mean {sum(values) / count:.1f}°, 95% within {values[int(0.95 * (count - 1))]:.1f}°, '
                f'max {values[-1]:.1f}°; {within:.0f}% of corners within 5°')


def preview_objects() -> list:
    return [obj for obj in bpy.data.objects if PREVIEW_SOURCE_PROPERTY in obj]


def is_preview(obj: Object) -> bool:
    return PREVIEW_SOURCE_PROPERTY in obj


def _heat(t: float) -> tuple:
    """0 -> green, 0.5 -> yellow, 1 -> red (sRGB)."""
    if t < 0.5:
        u = t / 0.5
        return (0.15 + 0.85 * u, 0.75 + 0.10 * u, 0.20 - 0.10 * u)
    u = (t - 0.5) / 0.5
    return (1.0 - 0.10 * u, 0.85 - 0.75 * u, 0.10)


def _preview_collection(context: Context):
    for collection in bpy.data.collections:
        if collection.get(PREVIEW_COLLECTION_PROPERTY):
            break
    else:
        collection = bpy.data.collections.new(PREVIEW_COLLECTION_NAME)
        collection[PREVIEW_COLLECTION_PROPERTY] = True
    if collection.name not in context.scene.collection.children:
        context.scene.collection.children.link(collection)
    return collection


def clear_preview(context: Context) -> int:
    """Remove all preview objects and their meshes; show and select the objects they hid."""
    removed = 0
    for obj in preview_objects():
        hidden = obj.get(HIDDEN_PROPERTY, '')
        target = bpy.data.objects.get(hidden) if hidden else None
        mesh = obj.data
        bpy.data.objects.remove(obj)
        if isinstance(mesh, Mesh) and mesh.users == 0:
            bpy.data.meshes.remove(mesh)
        if target is not None:
            try:
                target.hide_set(False)
                target.select_set(True)
            except RuntimeError:
                pass    # not in the active view layer
        removed += 1
    for collection in list(bpy.data.collections):
        if collection.get(PREVIEW_COLLECTION_PROPERTY) and not collection.objects and not collection.children:
            bpy.data.collections.remove(collection)
    context.view_layer.update()
    return removed


def _build_preview_mesh(obj: Object, me: Mesh, source, triangle_faces: dict, normals: list,
                        deviation_colors: bool, deviation_range: float):
    """Preview mesh: the loop triangles of `me` (what the ASE holds), with the game's normals."""
    triangles = me.loop_triangles
    count = len(triangles)
    corner_vertices = [0] * (3 * count)
    triangles.foreach_get('vertices', corner_vertices)
    corner_loops = [0] * (3 * count)
    triangles.foreach_get('loops', corner_loops)
    material_indices = [0] * count
    triangles.foreach_get('material_index', material_indices)
    co = [0.0] * (3 * len(me.vertices))
    me.vertices.foreach_get('co', co)

    preview = bpy.data.meshes.new(obj.name + PREVIEW_SUFFIX)
    preview.from_pydata([tuple(co[i:i + 3]) for i in range(0, len(co), 3)], [],
                        [tuple(corner_vertices[i:i + 3]) for i in range(0, len(corner_vertices), 3)])
    preview.shade_smooth()
    for slot in obj.material_slots:
        preview.materials.append(slot.material)
    if len(preview.materials) > 0:
        preview.polygons.foreach_set('material_index', material_indices)

    # UV layers, so the preview can be viewed textured. Preview loop 3t + k = triangle t, corner k.
    for layer in me.uv_layers:
        source_uvs = [0.0] * (2 * len(me.loops))
        layer.uv.foreach_get('vector', source_uvs)
        uvs = []
        for li in corner_loops:
            uvs.extend(source_uvs[2 * li:2 * li + 2])
        preview.uv_layers.new(name=layer.name).uv.foreach_set('vector', uvs)
    if len(me.uv_layers) > 0:
        preview.uv_layers.active_index = me.uv_layers.active_index

    # Game normals: ASE space -> object space with the transpose of the export matrix (normals map
    # with its inverse transpose). The exporter keeps the winding right for mirrored objects, so the
    # result points the way Blender's normals do; with the Invert Normals fix it points the other
    # way, exactly as the game will get it.
    to_object = source.transform.to_3x3().transposed()
    blender_normals = [0.0] * (3 * len(me.loops))
    me.corner_normals.foreach_get('vector', blender_normals)
    custom, deviations, per_corner = [], [], []
    for t in range(count):
        face_normals = normals[triangle_faces[t]]
        for k in range(3):
            n = face_normals[source.corner_order[k]]   # the order is its own inverse
            if n == (0.0, 0.0, 0.0):
                custom.append((0.0, 0.0, 0.0))         # degenerate: keep Blender's own normal
                per_corner.append(0.0)
                continue
            v = to_object @ Vector(n)
            v.normalize()
            custom.append(tuple(v))
            li = corner_loops[3 * t + k]
            blender = Vector(blender_normals[3 * li:3 * li + 3])
            deviation = math.degrees(v.angle(blender, 0.0))
            deviations.append(deviation)
            per_corner.append(deviation)
    preview.normals_split_custom_set(custom)

    values = preview.attributes.new(DEVIATION_VALUE_ATTRIBUTE, 'FLOAT', 'CORNER')
    values.data.foreach_set('value', per_corner)
    if deviation_colors:
        full = max(math.degrees(deviation_range), 1e-6)
        colors = []
        for deviation in per_corner:
            colors.extend(_heat(min(deviation / full, 1.0)))
            colors.append(1.0)
        attribute = preview.color_attributes.new(DEVIATION_COLOR_ATTRIBUTE, 'BYTE_COLOR', 'CORNER')
        attribute.data.foreach_set('color_srgb', colors)
        preview.color_attributes.active_color = attribute
    return preview, deviations


def build_preview(context: Context, options: ASEBuildOptions, dfs_objects, hide_originals: bool = True,
                  deviation_colors: bool = True, deviation_range: float = math.radians(15.0)) -> PreviewResult:
    """Replace the previewable objects among `dfs_objects` by preview copies (call clear_preview first
    when refreshing). Raises PreviewError or ASEBuildError."""
    dfs_objects = [x for x in dfs_objects if x.obj.type == 'MESH' and not is_collision_name(x.obj.name)
                   and not is_preview(x.obj)]
    if not dfs_objects:
        raise PreviewError('Select at least one mesh to preview (collision meshes are not previewed)')
    ase = build_ase(context, options, dfs_objects)
    render = next((g for g in ase.geometry_objects if not g.is_collision), None)
    if render is None or not render.faces:
        raise PreviewError('Nothing to preview: the selection has no render faces')

    # Errors would block an export but don't change the shading: report them, preview anyway.
    result = PreviewResult(warnings=[f'Export would be blocked: {e}' for e in ase.errors] + list(ase.warnings))
    positions = [tuple(v) for v in render.vertices]
    normals = game_corner_normals(positions, [(f.a, f.b, f.c) for f in render.faces],
                                  [f.smoothing for f in render.faces])
    faces_of = defaultdict(dict)       # source index -> {loop triangle index: face index}
    for face_index, (source_index, triangle_index) in enumerate(render.face_sources):
        faces_of[source_index][triangle_index] = face_index

    depsgraph = context.evaluated_depsgraph_get()
    collection = _preview_collection(context)
    built = []
    for source_index, source in enumerate(render.sources):
        obj = source.dfs_object.obj
        evaluated = None
        if options.object_eval_state == 'EVALUATED':
            evaluated = obj.evaluated_get(depsgraph)
            me = evaluated.to_mesh(preserve_all_data_layers=True, depsgraph=depsgraph)
        else:
            me = obj.data
        try:
            me.calc_loop_triangles()
            triangle_faces = faces_of[source_index]
            if len(triangle_faces) != len(me.loop_triangles):
                raise PreviewError(f'\'{obj.name}\': mesh changed while building the preview')
            mesh, deviations = _build_preview_mesh(obj, me, source, triangle_faces, normals,
                                                   deviation_colors, deviation_range)
        finally:
            if evaluated is not None:
                evaluated.to_mesh_clear()
        preview = bpy.data.objects.new(mesh.name, mesh)
        preview.matrix_world = source.dfs_object.matrix_world.copy()
        preview[PREVIEW_SOURCE_PROPERTY] = obj.name
        preview[MEAN_PROPERTY] = sum(deviations) / len(deviations) if deviations else 0.0
        preview[MAX_PROPERTY] = max(deviations, default=0.0)
        preview[HIDDEN_PROPERTY] = ''
        collection.objects.link(preview)
        built.append((preview, source.dfs_object))
        result.objects.append(preview)
        result.deviations.extend(deviations)

    # Hide the originals last: everything above still needs their evaluated meshes.
    if hide_originals:
        hidden = set()
        for preview, dfs_object in built:
            # Objects inside a collection instance are hidden through their instancer.
            target = dfs_object.instance_objects[0] if dfs_object.instance_objects else dfs_object.obj
            if target.name in hidden:
                continue
            try:
                if not target.hide_get():
                    target.hide_set(True)
                    preview[HIDDEN_PROPERTY] = target.name
                    hidden.add(target.name)
            except RuntimeError:
                pass    # not in the active view layer
    context.view_layer.update()
    return result

