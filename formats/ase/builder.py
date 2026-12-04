"""Convert Blender objects into an ASEScene."""

import math
from collections import Counter, OrderedDict
from typing import Dict, Iterable, List, Optional, cast

import bmesh
from bpy.types import Context, Material, Mesh
from mathutils import Matrix, Vector

from ...core.transform import get_coordinate_system_transform
from ...core.traversal import DfsObject
from .model import ASEScene, ASEGeometryObject, ASEFace, ASEFaceNormal, ASEVertexNormal, ASEUVLayer, ASESource, PREVIEW_SOURCE_PROPERTY, RENDER_NODE_NAME, is_collision_name
from .smoothing import GROUP_COUNT, STORED_MASKS_ATTRIBUTE, SmoothingMesh, assign_smoothing
from .game_shading import game_corner_normals
from .validation import INDEX_LIMIT, check_material_name, check_mesh_size, srgb_to_byte

# Largest concave dihedral angle accepted on MCDCX_ collision hulls.
COLLISION_CONVEX_TOLERANCE = math.radians(1.0)

class ASEBuildError(Exception):
    pass


class ASEBuildOptions(object):
    def __init__(self):
        self.object_eval_state = 'EVALUATED'
        self.materials: Optional[List[Material]] = None
        self.material_mapping: Dict[str, str] = OrderedDict()
        self.transform = Matrix.Identity(4)
        self.should_export_vertex_colors = True
        self.vertex_color_mode = 'ACTIVE'
        self.has_vertex_colors = False
        self.vertex_color_attribute = ''
        self.should_invert_normals = False
        self.scale = 1.0
        self.forward_axis = 'X'
        self.up_axis = 'Z'
        self.scct_versus_mcdcx_flip = False
        self.smoothing_source = 'AUTO'


def _smoothing_mesh(mesh_data: Mesh, positions, use_stored_masks: bool) -> SmoothingMesh:
    """Smoothing input for one exported object (positions in export space), one entry per loop
    triangle in loop-triangle order. The game reads smoothing per triangle, so near the tip of a
    crease a triangle that doesn't touch the crease's far end can stay smooth."""
    mesh_data.calc_loop_triangles()
    count = len(mesh_data.loop_triangles)
    corners = [0] * (3 * count)
    mesh_data.loop_triangles.foreach_get('vertices', corners)
    tri_polygon = [0] * count
    mesh_data.loop_triangles.foreach_get('polygon_index', tri_polygon)
    triangles = [tuple(corners[3 * i:3 * i + 3]) for i in range(count)]
    smooth = [False] * len(mesh_data.polygons)
    mesh_data.polygons.foreach_get('use_smooth', smooth)

    sharp_edges = set()
    attribute = mesh_data.attributes.get('sharp_edge')
    if attribute is not None and attribute.domain == 'EDGE' and attribute.data_type == 'BOOLEAN':
        flags = [False] * len(mesh_data.edges)
        attribute.data.foreach_get('value', flags)
        edge_vertices = [0] * (2 * len(mesh_data.edges))
        mesh_data.edges.foreach_get('vertices', edge_vertices)
        for i, sharp in enumerate(flags):
            if sharp:
                a, b = edge_vertices[2 * i], edge_vertices[2 * i + 1]
                sharp_edges.add((a, b) if a < b else (b, a))

    stored = None
    if use_stored_masks:
        attribute = mesh_data.attributes.get(STORED_MASKS_ATTRIBUTE)
        if attribute is not None and attribute.domain == 'FACE' and attribute.data_type == 'INT':
            values = [0] * len(mesh_data.polygons)
            attribute.data.foreach_get('value', values)
            stored = [values[p] & 0xFFFFFFFF for p in tri_polygon]

    return SmoothingMesh(triangles, [tuple(p) for p in positions], [not smooth[p] for p in tri_polygon],
                         sharp_edges, stored)


def _corner_color_bytes(mesh_data: Mesh, name: str):
    """(colours, clamped): per loop (r, g, b, a) bytes of a colour attribute as Blender shows them
    (sRGB), and how many channel values lay outside 0..1. (None, 0) if the mesh has no such
    attribute. Face-corner and vertex domains, byte and float colours."""
    attribute = mesh_data.color_attributes.get(name) if name else None
    if attribute is None or attribute.domain not in ('CORNER', 'POINT'):
        return None, 0
    values = [0.0] * (4 * len(attribute.data))
    attribute.data.foreach_get('color_srgb', values)
    clamped = sum(1 for v in values if v < 0.0 or v > 1.0)
    per_element = [tuple(srgb_to_byte(v) for v in values[i:i + 4]) for i in range(0, len(values), 4)]
    if attribute.domain == 'CORNER':
        return per_element, clamped
    vertex_of_loop = [0] * len(mesh_data.loops)
    mesh_data.loops.foreach_get('vertex_index', vertex_of_loop)
    return [per_element[v] for v in vertex_of_loop], clamped


class _ColorReport:
    """Collects what the vertex colours of one export need to warn about."""

    def __init__(self):
        self.missing = []       # objects exported white: no colour attribute
        self.alpha_lost = []    # objects whose alpha differs from red somewhere
        self.clamped = {}       # object -> channel values outside 0..1
        self.painted = False    # some exported colour is not white

    def add(self, name, colors, clamped):
        if any(c[3] != c[0] for c in colors):
            self.alpha_lost.append(name)
        if clamped:
            self.clamped[name] = clamped
        if not self.painted and any(c[:3] != (255, 255, 255) for c in colors):
            self.painted = True

    def report(self, ase: ASEScene):
        if self.missing and (self.painted or self.alpha_lost or self.clamped):
            ase.warnings.append(f'No vertex colour attribute to export on {_names(self.missing)}: exported white')
        if self.alpha_lost:
            ase.warnings.append(f'Vertex alpha differs from red on {_names(self.alpha_lost)}: PostEd sets alpha to the '
                                f'red channel, so painted alpha is lost. Paint blend and opacity amounts in red')
        for name, count in self.clamped.items():
            ase.warnings.append(f'\'{name}\': {count} vertex colour values outside 0..1 were clamped')
        if self.painted:
            ase.notes.append('Vertex colours exported. In POSTAL 2 they show only through a material that uses a '
                             'VertexColor material (e.g. a Combiner mask or a Shader opacity), which reads alpha, '
                             'i.e. the red channel')


def _check_size(geometry_object: ASEGeometryObject, ase: ASEScene):
    """16-bit limits of PostEd's mesh build (render geometry with smoothing assigned)."""
    faces = geometry_object.faces
    counts = Counter(face.material_index for face in faces)
    sections = [counts[m] for m in sorted(counts)]
    corners = 3 * len(faces)
    if corners <= INDEX_LIMIT and max(sections, default=0) < INDEX_LIMIT:
        return      # within every limit whatever PostEd merges
    rounded = [tuple(round(c, 4) for c in v) for v in geometry_object.vertices]    # as written (%.4f)
    estimate = None
    unique_positions = len(set(rounded))
    if corners > INDEX_LIMIT and unique_positions <= INDEX_LIMIT:
        # The game merges corners equal in position, normal, UVs and colour [Inferred].
        normals = game_corner_normals([tuple(v) for v in geometry_object.vertices],
                                      [(f.a, f.b, f.c) for f in faces], [f.smoothing for f in faces])
        layers = [layer.texture_vertices for layer in geometry_object.uv_layers]
        colors = geometry_object.vertex_colors
        keys = set()
        for face, loops, corner_normals in zip(faces, geometry_object.texture_vertex_faces, normals):
            for v, loop, n in zip((face.a, face.b, face.c), loops, corner_normals):
                keys.add((rounded[v], tuple(round(c, 4) for c in n),
                          tuple((round(layer[loop][0], 4), round(layer[loop][1], 4)) for layer in layers),
                          colors[loop] if colors else None))
        estimate = len(keys)
    errors, warnings = check_mesh_size(sections, unique_positions, estimate)
    ase.errors.extend(errors)
    ase.warnings.extend(warnings)


def _names(names, limit=4):
    shown = ', '.join(f'\'{n}\'' for n in names[:limit])
    return shown + (f' and {len(names) - limit} more' if len(names) > limit else '')


def build_ase(context: Context, options: ASEBuildOptions, dfs_objects: Iterable[DfsObject]) -> ASEScene:
    ase = ASEScene()
    color_report = _ColorReport()
    if options.materials is None:
        ase.materials = []
    else:
        ase.materials = [x.name if x is not None else 'None' for x in options.materials]

    # If no materials are assigned to the object, add an empty material.
    # This is necessary for the ASE format to be compatible with the UT2K4 importer.
    if len(ase.materials) == 0:
        ase.materials.append('')

    dfs_objects = list(dfs_objects)
    previews = [x for x in dfs_objects if PREVIEW_SOURCE_PROPERTY in x.obj]
    if previews:
        dfs_objects = [x for x in dfs_objects if PREVIEW_SOURCE_PROPERTY not in x.obj]
        ase.warnings.append(f'Skipped {len(previews)} Game Shading Preview object(s); clear the preview and '
                            f'select the original objects to export them')
    dfs_objects_processed = 0

    context.window_manager.progress_begin(0, len(dfs_objects))

    class GeometryObjectInfo:
        def __init__(self, name: str):
            self.name = name
            self.dfs_objects = []

    main_geometry_object_info = GeometryObjectInfo(RENDER_NODE_NAME)
    geometry_object_infos: List[GeometryObjectInfo] = [
        main_geometry_object_info,
    ]

    for object_index, dfs_object in enumerate(dfs_objects):
        if is_collision_name(dfs_object.obj.name):
            geometry_object_info = GeometryObjectInfo(dfs_object.obj.name)
            geometry_object_info.dfs_objects.append(dfs_object)
            geometry_object_infos.append(geometry_object_info)
        else:
            main_geometry_object_info.dfs_objects.append(dfs_object)

    # Sort the DFS objects into collision and non-collision objects.
    coordinate_system_transform = get_coordinate_system_transform(options.forward_axis, options.up_axis)

    for geometry_object_info in geometry_object_infos:
        geometry_object = ASEGeometryObject()
        geometry_object.name = geometry_object_info.name

        max_uv_layers = 0
        for dfs_object in geometry_object_info.dfs_objects:
            mesh_data = cast(Mesh, dfs_object.obj.data)
            max_uv_layers = max(max_uv_layers, len(mesh_data.uv_layers))

        geometry_object.uv_layers = [ASEUVLayer() for _ in range(max_uv_layers)]
        smoothing_meshes = []   # one SmoothingMesh per exported object of this geometry object
        face_triangles = []     # per render face: (smoothing mesh index, loop triangle index)

        for dfs_object in geometry_object_info.dfs_objects:
            obj = dfs_object.obj

            if geometry_object.is_collision:
                # Test that collision meshes are manifold and convex.
                bm = bmesh.new()
                try:
                    bm.from_mesh(obj.data)
                    bm.normal_update()
                    if not all(edge.is_manifold for edge in bm.edges):
                        ase.errors.append(f'Collision mesh \'{obj.name}\' is not manifold (closed): '
                                          f'MCDCX_ hulls must be closed')
                    # Tolerance instead of BMEdge.is_convex, which also fails nearly flat edges
                    # (float noise on coplanar triangles); the game's own hulls need this.
                    elif any(edge.calc_face_angle_signed(0.0) < -COLLISION_CONVEX_TOLERANCE for edge in bm.edges):
                        ase.errors.append(f'Collision mesh \'{obj.name}\' is not convex: split it into convex '
                                          f'MCDCX_ hulls')
                finally:
                    bm.free()

            matrix_world = dfs_object.matrix_world

            # Save the active color name for vertex color export.
            active_color_name = obj.data.color_attributes.active_color_name

            # Owner of a temporary evaluated mesh, cleared at the end of this iteration.
            evaluated_object = None
            match options.object_eval_state:
                case 'ORIGINAL':
                    mesh_data = obj.data
                case 'EVALUATED':
                    # Evaluate the mesh after modifiers are applied. to_mesh() returns a temporary
                    # mesh owned by the evaluated object (not added to bpy.data).
                    depsgraph = context.evaluated_depsgraph_get()
                    evaluated_object = obj.evaluated_get(depsgraph)
                    mesh_data = evaluated_object.to_mesh(preserve_all_data_layers=True, depsgraph=depsgraph)
                case _:
                    assert False, f"Invalid object_eval_state '{options.object_eval_state}'"

            vertex_transform = (Matrix.Rotation(math.pi, 4, 'Z') @
                                Matrix.Scale(options.scale, 4) @
                                options.transform @
                                matrix_world)

            # Apply SCCT Versus MCDCX flip for collision meshes
            apply_collision_flip = options.scct_versus_mcdcx_flip and geometry_object.is_collision
            full_transform = coordinate_system_transform @ vertex_transform
            if apply_collision_flip:
                flip_transform = Matrix.Scale(-1.0, 4, Vector((1, 0, 0))) @ Matrix.Scale(-1.0, 4, Vector((0, 1, 0)))
                full_transform = flip_transform @ full_transform

            for _, vertex in enumerate(mesh_data.vertices):
                geometry_object.vertices.append(full_transform @ vertex.co)

            material_indices = []
            if not geometry_object.is_collision:
                # The object's slots, as evaluated when exporting evaluated data: they honour
                # object-linked slots (obj.data.materials would only list the mesh's own).
                slots = (evaluated_object or obj).material_slots
                for slot_index, slot in enumerate(slots):
                    material = slot.material
                    if material is None:
                        ase.errors.append(f'Material slot {slot_index + 1} of \'{obj.name}\' is empty: '
                                          f'assign a material or remove the slot')
                        material_indices.append(0)
                        continue
                    if material.name not in ase.materials:
                        ase.materials.append(material.name)
                    material_indices.append(ase.materials.index(material.name))

            if len(material_indices) == 0:
                # If no materials are assigned to the mesh, just have a single empty material.
                material_indices.append(0)
                if not geometry_object.is_collision and ase.materials[0] != '':
                    ase.warnings.append(f'\'{obj.name}\' has no materials: its faces get the first material of the '
                                        f'export (\'{ase.materials[0]}\')')

            mesh_data.calc_loop_triangles()

            # Smoothing input for this object; groups are assigned once all objects are known,
            # because PostEd smooths across objects that touch.
            if not geometry_object.is_collision:
                smoothing_meshes.append(_smoothing_mesh(
                    mesh_data, geometry_object.vertices[geometry_object.vertex_offset:],
                    options.smoothing_source == 'AUTO'))
                if mesh_data.has_custom_normals:
                    ase.warnings.append(f'\'{obj.name}\' has custom normals, which PostEd ignores: '
                                        f'shading in game comes from sharp edges and flat faces')
            smoothing_mesh_index = len(smoothing_meshes) - 1

            # Figure out how many scaling axes are negative.
            # This is important for calculating the normals of the mesh.
            _, _, scale = vertex_transform.decompose()
            negative_scaling_axes = sum([1 for x in scale if x < 0])
            should_invert_normals = negative_scaling_axes % 2 == 1
            if options.should_invert_normals:
                should_invert_normals = not should_invert_normals

            loop_triangle_index_order = (2, 1, 0) if should_invert_normals else (0, 1, 2)
            source_index = len(geometry_object.sources)
            geometry_object.sources.append(ASESource(dfs_object, full_transform.copy(), loop_triangle_index_order))

            # Gather the list of unique material indices in the loop triangles.
            face_material_indices = {loop_triangle.material_index for loop_triangle in mesh_data.loop_triangles}

            # Make sure that each material index is within the bounds of the material indices list
            # (collision faces carry no material).
            missing_slots = sorted(i for i in face_material_indices if i >= len(material_indices))
            if missing_slots and not geometry_object.is_collision:
                ase.errors.append(f'Faces of \'{obj.name}\' use material slot(s) {[i + 1 for i in missing_slots]} that '
                                  f'do not exist: add materials or reassign those faces')

            del face_material_indices

            # Faces (smoothing masks are filled in after all objects; collision faces stay 0)
            for triangle_index, loop_triangle in enumerate(mesh_data.loop_triangles):
                face = ASEFace()
                face.a, face.b, face.c = map(lambda j: geometry_object.vertex_offset + mesh_data.loops[loop_triangle.loops[j]].vertex_index, loop_triangle_index_order)
                geometry_object.face_sources.append((source_index, triangle_index))
                if not geometry_object.is_collision:
                    slot = loop_triangle.material_index
                    face.material_index = material_indices[slot] if slot < len(material_indices) else material_indices[0]
                    face_triangles.append((smoothing_mesh_index, triangle_index))
                geometry_object.faces.append(face)

            if not geometry_object.is_collision:
                # Normals
                for _, loop_triangle in enumerate(mesh_data.loop_triangles):
                    face_normal = ASEFaceNormal()
                    # Copy: RNA vectors are live views into the (possibly temporary) mesh.
                    face_normal.normal = tuple(loop_triangle.normal)
                    face_normal.vertex_normals = []
                    for i in loop_triangle_index_order:
                        vertex_normal = ASEVertexNormal()
                        vertex_normal.vertex_index = geometry_object.vertex_offset + mesh_data.loops[loop_triangle.loops[i]].vertex_index
                        vertex_normal.normal = tuple(loop_triangle.split_normals[i])
                        if should_invert_normals:
                            vertex_normal.normal = (-Vector(vertex_normal.normal)).to_tuple()
                        face_normal.vertex_normals.append(vertex_normal)
                    geometry_object.face_normals.append(face_normal)

                # Texture Coordinates
                loop_count = len(mesh_data.loops)
                for i, mesh_uv_layer in enumerate(mesh_data.uv_layers):
                    uv_layer = geometry_object.uv_layers[i]
                    uvs = [0.0] * (loop_count * 2)
                    mesh_uv_layer.uv.foreach_get('vector', uvs)
                    for loop_index in range(loop_count):
                        uv_layer.texture_vertices.append((uvs[loop_index * 2], uvs[loop_index * 2 + 1], 0.0))

                # Add zeroed texture vertices for any missing UV layers.
                for i in range(len(mesh_data.uv_layers), max_uv_layers):
                    uv_layer = geometry_object.uv_layers[i]
                    for _ in mesh_data.loops:
                        uv_layer.texture_vertices.append((0.0, 0.0, 0.0))

                # Texture Faces
                for loop_triangle in mesh_data.loop_triangles:
                    geometry_object.texture_vertex_faces.append(
                        tuple(map(lambda l: geometry_object.texture_vertex_offset + loop_triangle.loops[l], loop_triangle_index_order))
                    )

                # Vertex Colors: one (r, g, b) byte triple per loop, exactly as Blender shows them
                # (sRGB). Objects without the attribute get white, so every CFACE index stays valid
                # and later objects keep their own colours.
                if options.should_export_vertex_colors and options.has_vertex_colors:
                    match options.vertex_color_mode:
                        case 'ACTIVE':
                            color_attribute_name = active_color_name
                        case 'EXPLICIT':
                            color_attribute_name = options.vertex_color_attribute
                        case _:
                            raise ASEBuildError('Invalid vertex color mode')
                    colors, clamped = _corner_color_bytes(mesh_data, color_attribute_name)
                    if colors is None:
                        colors = [(255, 255, 255, 255)] * len(mesh_data.loops)
                        color_report.missing.append(obj.name)
                    else:
                        color_report.add(obj.name, colors, clamped)
                    geometry_object.vertex_colors.extend(color[:3] for color in colors)

            # Update data offsets for next iteration
            geometry_object.texture_vertex_offset += len(mesh_data.loops)
            geometry_object.vertex_offset = len(geometry_object.vertices)

            if evaluated_object is not None:
                evaluated_object.to_mesh_clear()

            dfs_objects_processed += 1
            context.window_manager.progress_update(dfs_objects_processed)

        if smoothing_meshes:
            smoothing = assign_smoothing(smoothing_meshes)
            for face, (mesh_index, triangle_index) in zip(geometry_object.faces, face_triangles):
                face.smoothing = smoothing.masks[mesh_index][triangle_index]
            ase.smoothing_stored_objects += sum(smoothing.used_stored)
            if smoothing.unresolved_conflicts:
                ase.warnings.append(f'More than {GROUP_COUNT} smoothing groups meet in one place: '
                                    f'{smoothing.unresolved_conflicts} touching group pairs had to share a group and '
                                    f'will be smoothed together in game (the most similar surfaces were chosen)')
            _check_size(geometry_object, ase)

        ase.geometry_objects.append(geometry_object)
    
    # Apply the material mapping.
    material_mapping_items: list[tuple[str, str]] = list(options.material_mapping.items())
    material_mapping_keys = list(map(lambda x: x[0], material_mapping_items))
    for i in range(len(ase.materials)):
        try:
            index = material_mapping_keys.index(ase.materials[i])
            ase.materials[i] = material_mapping_items[index][1]
        except ValueError:
            pass

    # Checks on the final names (after the mapping) and on the vertex colours.
    for name in dict.fromkeys(ase.materials):
        errors, warnings = check_material_name(name)
        ase.errors.extend(errors)
        ase.warnings.extend(warnings)
    color_report.report(ase)

    context.window_manager.progress_end()

    if len(ase.geometry_objects) == 0:
        raise ASEBuildError('At least one mesh object must be selected')

    return ase
