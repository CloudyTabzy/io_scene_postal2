"""Build Blender armatures, skinned meshes and actions from POSTAL 2 animation packages (.ukx)."""

import fnmatch
import math
from dataclasses import dataclass, field
from pathlib import Path

import bpy
import numpy as np
from bpy.types import Context, Object
from mathutils import Matrix

from ..ue2.animation import MESH_ANIMATION_CLASS, MeshAnimation, read_mesh_animation
from ..ue2.library import PackageLibrary, game_folders
from ..ue2.package import Package, PackageError, load_package
from ..ue2.skeletalmesh import SKELETAL_MESH_CLASS, SkeletalMesh, read_skeletal_mesh
from ..ue2.staticmesh import MaterialSlot
from ..usx.importer import TextureContext, get_material
from . import skeleton as sk

FACING_ROTATION = {
    'FRONT': Matrix.Rotation(-math.pi / 2, 4, 'Z'),    # the game's +X forward turned to -Y
    'GAME': Matrix.Identity(4),
}
LINEAR = 1   # keyframe interpolation enum value


@dataclass
class UkxImportOptions:
    mesh_filter: str = '*'
    create_collections: bool = True
    arrange_row: bool = True
    facing: str = 'FRONT'
    use_mesh_origin: bool = False
    head_mesh: str = ''
    head_bone: str = ''
    skins: str = ''
    head_skins: str = ''
    import_animations: bool = True
    animation_set: str = ''
    animation_filter: str = '*'
    material_naming: str = 'NAME'
    reuse_materials: bool = True
    preview_colors: bool = True
    import_textures: bool = True
    pack_images: bool = True
    texture_folders: tuple = ()
    matrix: Matrix = field(default_factory=lambda: Matrix.Identity(4))   # Unreal -> Blender


@dataclass
class UkxImportResult:
    armatures: list = field(default_factory=list)
    meshes: list = field(default_factory=list)
    heads: list = field(default_factory=list)
    actions: int = 0
    triangles: int = 0
    repaired_keys: int = 0
    warnings: list = field(default_factory=list)


def _patterns(text: str):
    compiled = [p.strip().lower() for p in text.split(',') if p.strip()] or ['*']
    return lambda name: any(fnmatch.fnmatchcase(name.lower(), p) for p in compiled)


def _np(matrix: Matrix) -> np.ndarray:
    return np.array([list(row) for row in matrix], np.float64)


def _placement(mesh: SkeletalMesh, options: UkxImportOptions) -> np.ndarray:
    """4x4: mirror space of `mesh` -> Blender space."""
    actor = sk.mesh_to_actor(mesh.rot_origin, mesh.mesh_scale, mesh.mesh_origin, options.use_mesh_origin)
    return _np(FACING_ROTATION[options.facing] @ options.matrix) @ actor @ sk.MIRROR


def _rigid(m: np.ndarray):
    """Split a 4x4 into (rotation with unit columns, uniform scale)."""
    scale = np.cbrt(abs(np.linalg.det(m[:3, :3])))
    r = m.copy()
    r[:3, :3] /= scale
    return r, scale


def _skins(text: str) -> list:
    return [s.strip() for s in text.split(',')] if text.strip() else []


class _Importer:
    def __init__(self, context: Context, options: UkxImportOptions, result: UkxImportResult):
        self.context = context
        self.options = options
        self.result = result
        self.material_cache = {}
        self.textures = None
        self.library = None
        self.collections = {}

    # --- Packages ------------------------------------------------------------------------------

    def start(self, paths):
        folders = [f for path in map(Path, paths) for f in game_folders(path)] + list(self.options.texture_folders)
        self.textures = TextureContext(folders, self.options)
        self.library = self.textures.library

    def resolve(self, full_path: str, class_name: str):
        """(package, export, full path) of a 'Package.Name' (or 'Package.Group.Name') of the given class."""
        package_name, _, inner = full_path.strip().partition('.')
        pkg = self.library.get(package_name) if package_name and inner else None
        if pkg is None:
            return None
        wanted = inner.lower()
        exports = pkg.exports_of_class(class_name)
        matches = ([e for e in exports if e.path.lower() == wanted]
                   or [e for e in exports if e.name.lower() == wanted.rsplit('.', 1)[-1]])
        if not matches:
            return None
        return pkg, matches[0], f'{pkg.path.stem}.{matches[0].path}'

    # --- Building ------------------------------------------------------------------------------

    def collection(self, pkg: Package):
        parent = self.context.collection or self.context.scene.collection
        if not self.options.create_collections:
            return parent
        name = pkg.path.stem
        coll = self.collections.get(name)
        if coll is None:
            coll = bpy.data.collections.new(name)
            parent.children.link(coll)
            self.collections[name] = coll
        return coll

    def materials(self, pkg: Package, mesh: SkeletalMesh, overrides: list) -> list:
        out = []
        for i, m in enumerate(mesh.materials or [None]):
            override = overrides[i] if i < len(overrides) else ''
            if override:
                slot = MaterialSlot(override)
            elif m is None or m.path is None:
                slot = MaterialSlot(None)
            else:
                slot = MaterialSlot(m.path, True, m.ref)
            out.append(get_material(slot, self.options, self.material_cache, pkg, self.textures))
        return out

    def build(self, pkg: Package, mesh: SkeletalMesh, placement: np.ndarray, collection, overrides: list):
        """Armature object + skinned mesh child. `placement`: mirror space -> the armature's space."""
        bind = sk.bind_matrices(mesh.bones)
        rigid, scale = _rigid(placement)
        arm_data = bpy.data.armatures.new(mesh.name)
        arm = bpy.data.objects.new(mesh.name, arm_data)
        arm.show_in_front = True
        arm['postal2_path'] = f'{pkg.path.stem}.{mesh.path}'
        collection.objects.link(arm)

        lengths = sk.bone_lengths(mesh.bones, bind) * scale
        view_layer = self.context.view_layer
        previous_active = view_layer.objects.active
        view_layer.objects.active = arm
        bpy.ops.object.mode_set(mode='EDIT')
        try:
            edit_bones = []
            for i, b in enumerate(mesh.bones):
                eb = arm_data.edit_bones.new(b.name)
                eb.head = (0.0, 0.0, 0.0)
                eb.tail = (0.0, float(lengths[i]), 0.0)
                m = rigid @ bind[i] @ sk.BONE_AXES
                m[:3, 3] = (placement @ bind[i])[:3, 3]
                eb.matrix = Matrix(m.tolist())
                if i:
                    eb.parent = edit_bones[b.parent]
                edit_bones.append(eb)
        finally:
            bpy.ops.object.mode_set(mode='OBJECT')
            view_layer.objects.active = previous_active

        # Mesh: points become vertices, wedges carry the UVs. Mirroring the points turns the game's
        # clockwise front faces into Blender's counter-clockwise ones, so the stored order is kept.
        tri_w = mesh.triangles['wedges'].astype(np.int64)
        tri = mesh.wedges['point'].astype(np.int64)[tri_w]
        keep = (tri[:, 0] != tri[:, 1]) & (tri[:, 1] != tri[:, 2]) & (tri[:, 0] != tri[:, 2])
        tri, tri_w = tri[keep], tri_w[keep]
        # Points no triangle uses are left out (the game never draws them; a few stock meshes have
        # stray points, one of them at an absurd position).
        used = np.unique(tri)
        remap = np.full(len(mesh.points), -1, np.int64)
        remap[used] = np.arange(len(used))
        tri = remap[tri]
        points = mesh.points[used].astype(np.float64) * sk.MIRROR[:3, :3].diagonal()   # Unreal -> mirror space
        verts = points @ placement[:3, :3].T + placement[:3, 3]
        me = bpy.data.meshes.new(mesh.name)
        me.from_pydata(verts.tolist(), [], tri.tolist())
        uv_layer = me.uv_layers.new(name='UVMap')
        uvs = np.stack([mesh.wedges['u'][tri_w].ravel(), 1.0 - mesh.wedges['v'][tri_w].ravel()], axis=1)
        uv_layer.data.foreach_set('uv', uvs.astype(np.float32).ravel())
        for mat in self.materials(pkg, mesh, overrides):
            me.materials.append(mat)
        materials = mesh.triangles['material'][keep].astype(np.int64)
        materials[(materials < 0) | (materials >= len(me.materials))] = 0
        me.polygons.foreach_set('material_index', materials.astype(np.int32))
        me.shade_smooth()
        me.update()
        obj = bpy.data.objects.new(f'{mesh.name}_Mesh', me)
        collection.objects.link(obj)
        obj.parent = arm
        groups = [obj.vertex_groups.new(name=b.name) for b in mesh.bones]
        for weight, point, bone in zip(mesh.influences['weight'].tolist(), remap[mesh.influences['point']].tolist(),
                                       mesh.influences['bone'].tolist()):
            if point >= 0:
                groups[bone].add([point], weight, 'ADD')
        modifier = obj.modifiers.new('Armature', 'ARMATURE')
        modifier.object = arm
        self.result.triangles += len(tri)
        skipped = int(np.count_nonzero(~keep))
        if skipped:
            self.result.warnings.append(f'{mesh.path}: {skipped} degenerate triangles skipped')
        return arm, obj, bind

    # --- Heads ---------------------------------------------------------------------------------

    def head_bone(self, mesh: SkeletalMesh) -> int | None:
        wanted = self.options.head_bone.strip().lower()
        names = [b.name.lower() for b in mesh.bones]
        if wanted:
            return names.index(wanted) if wanted in names else None
        candidates = [i for i, n in enumerate(names) if n == 'head' or n.endswith(' head') or n.endswith('_head')]
        return candidates[0] if candidates else None

    def attach_head(self, body_mesh, body_arm, body_bind, placement, collection):
        found = self.resolve(self.options.head_mesh.strip(), SKELETAL_MESH_CLASS)
        if found is None:
            self.result.warnings.append(f'Head mesh "{self.options.head_mesh}" not found')
            return
        index = self.head_bone(body_mesh)
        if index is None:
            self.result.warnings.append(f'{body_mesh.path}: no head bone found (set Head Bone)')
            return
        head_pkg, head_exp, _full = found
        head = read_skeletal_mesh(head_pkg, head_exp)
        head_world = placement @ body_bind[index] @ sk.head_attachment(head)
        arm, obj, _bind = self.build(head_pkg, head, np.eye(4), collection, _skins(self.options.head_skins))
        bone = body_mesh.bones[index].name
        arm.parent = body_arm
        arm.parent_type = 'BONE'
        arm.parent_bone = bone
        self.context.view_layer.update()
        arm.matrix_world = body_arm.matrix_world @ Matrix(head_world.tolist())
        self.result.heads.append(arm)

    # --- Animation -----------------------------------------------------------------------------

    def animation_set(self, pkg: Package, mesh: SkeletalMesh):
        if self.options.animation_set.strip():
            found = self.resolve(self.options.animation_set.strip(), MESH_ANIMATION_CLASS)
            if found is None:
                self.result.warnings.append(f'Animation set "{self.options.animation_set}" not found')
            return found
        if mesh.animation_ref:
            found = self.library.resolve(pkg, mesh.animation_ref)
            if found is not None and found[1].class_name == MESH_ANIMATION_CLASS:
                return found
        # No default set: guess from the names in the same package (mesh 'Abc_Def' -> set 'animAbc'),
        # else the only set there that animates all of the mesh's bones.
        sets = pkg.exports_of_class(MESH_ANIMATION_CLASS)
        prefix = mesh.name.split('_')[0].lower()
        named = [e for e in sets if e.name.lower() in (f'anim{prefix}', f'anim_{prefix}')]
        if len(named) == 1:
            return pkg, named[0], f'{pkg.path.stem}.{named[0].path}'
        bones = {b.name.lower() for b in mesh.bones}
        covering = [e for e in sets if bones <= {b.name.lower() for b in read_mesh_animation(pkg, e).bones}]
        if len(covering) == 1:
            return pkg, covering[0], f'{pkg.path.stem}.{covering[0].path}'
        if sets:
            self.result.warnings.append(
                f'{mesh.name}: no default animation set; set Animation Set to one of '
                + ', '.join(f'{pkg.path.stem}.{e.path}' for e in sets[:8]))
        return None

    def animations(self, mesh: SkeletalMesh, arm: Object, anim: MeshAnimation, set_path: str, scale: float):
        wanted = _patterns(self.options.animation_filter)
        bone_index = {b.name.lower(): i for i, b in enumerate(mesh.bones)}
        tracks_for, taken = [], set()
        for j, b in enumerate(anim.bones):        # a few stock sets list a bone twice: the first track wins
            i = bone_index.get(b.name.lower())
            if i is not None and i not in taken:
                taken.add(i)
                tracks_for.append((i, j))
        missing = [mesh.bones[i].name for i in range(len(mesh.bones)) if i not in taken]
        if missing:
            self.result.warnings.append(f'{mesh.name}: {len(missing)} bones are not animated by {set_path}')
        for seq in anim.sequences:
            if not wanted(seq.name):
                continue
            action = bpy.data.actions.new(f'{mesh.name}.{seq.name}')
            action.use_fake_user = True
            action['postal2_animation'] = set_path
            action['postal2_sequence'] = seq.name
            action['postal2_rate'] = seq.rate
            slot = action.slots.new('OBJECT', arm.name)
            channelbag = action.layers.new('Layer').strips.new(type='KEYFRAME').channelbag(slot, ensure=True)
            for mesh_i, track_j in tracks_for:
                bone = mesh.bones[mesh_i]
                track = seq.tracks[track_j]
                q0 = np.asarray(bone.rotation, np.float64)
                rotations, repaired = sk.clean_rotations(track.rotations, q0)
                positions, repaired_positions = sk.clean_positions(track.positions, bone.position)
                self.result.repaired_keys += repaired + repaired_positions
                quats, locs = sk.pose_basis_keys(bone.rotation, bone.position, mesh_i == 0, rotations,
                                                 positions, scale)
                times = track.times if len(track.times) else np.zeros(1)
                group = channelbag.groups.new(bone.name)
                base = f'pose.bones["{bone.name}"]'
                self._curves(channelbag, group, f'{base}.rotation_quaternion', times, quats)
                if len(locs):
                    self._curves(channelbag, group, f'{base}.location', times, locs)
                else:
                    self._curves(channelbag, group, f'{base}.location', np.zeros(1), np.zeros((1, 3)))
            action.use_frame_range = True
            action.frame_start = 1.0
            action.frame_end = float(max(seq.num_frames, 2))
            self.result.actions += 1

    @staticmethod
    def _curves(channelbag, group, data_path, times, values):
        values = np.asarray(values, np.float64)
        n = len(values)
        frames = (np.asarray(times, np.float64)[:n] if len(times) >= n else np.zeros(n)) + 1.0
        for index in range(values.shape[1]):
            fc = channelbag.fcurves.new(data_path, index=index)
            fc.group = group
            fc.keyframe_points.add(n)
            fc.keyframe_points.foreach_set('co', np.stack([frames, values[:, index]], axis=1).ravel())
            fc.keyframe_points.foreach_set('interpolation', [LINEAR] * n)
            fc.update()

    # --- Per mesh ------------------------------------------------------------------------------

    def import_mesh(self, pkg: Package, mesh: SkeletalMesh):
        placement = _placement(mesh, self.options)
        _rigid_part, scale = _rigid(placement)
        collection = self.collection(pkg)
        arm, obj, bind = self.build(pkg, mesh, placement, collection, _skins(self.options.skins))
        self.result.armatures.append(arm)
        self.result.meshes.append(obj)
        if self.options.head_mesh.strip():
            self.attach_head(mesh, arm, bind, placement, collection)
        if self.options.import_animations:
            found = self.animation_set(pkg, mesh)
            if found is not None:
                anim_pkg, anim_exp, set_path = found
                anim = read_mesh_animation(anim_pkg, anim_exp)
                self.animations(mesh, arm, anim, set_path, scale)
        return arm


def import_packages(context: Context, paths: list, options: UkxImportOptions) -> UkxImportResult:
    result = UkxImportResult()
    if context.object is not None and context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    importer = _Importer(context, options, result)
    importer.start(paths)
    wanted = _patterns(options.mesh_filter)
    for path in map(Path, paths):
        pkg = load_package(path)
        importer.textures.add_package(pkg)
        for exp in pkg.exports_of_class(SKELETAL_MESH_CLASS):
            if not (wanted(exp.name) or wanted(exp.path)):
                continue
            try:
                mesh = read_skeletal_mesh(pkg, exp)
            except PackageError as e:
                result.warnings.append(f'{path.name}: {exp.path}: {e}')
                continue
            importer.import_mesh(pkg, mesh)

    if options.arrange_row and len(result.armatures) > 1:
        _arrange(context, result.armatures)
    if importer.textures.missing:
        result.warnings.append('Some textures could not be read: ' + ', '.join(sorted(importer.textures.missing)[:5]))
    if result.repaired_keys:
        result.warnings.append(f'{result.repaired_keys} damaged animation keys were repaired')
    for obj in context.view_layer.objects:
        obj.select_set(False)
    for arm in result.armatures:
        arm.select_set(True)
    if result.armatures:
        context.view_layer.objects.active = result.armatures[-1]
    return result


def _arrange(context: Context, armatures: list):
    """Side by side along X, in import order."""
    context.view_layer.update()
    x = 0.0
    for arm in armatures:
        meshes = [c for c in arm.children_recursive if c.type == 'MESH']
        xs = [(c.matrix_world @ v.co).x for c in meshes for v in c.data.vertices] or [0.0]
        width = max(xs) - min(xs)
        arm.location.x += x - min(xs)
        x += width * 1.25
