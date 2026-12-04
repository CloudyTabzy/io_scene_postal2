"""SkeletalMesh exports (package file version 118, as shipped with POSTAL 2).

Reads the base mesh (the data as it was imported into the editor: points, wedges, triangles with
smoothing groups, bone influences), the reference skeleton, the materials and the mesh-to-actor
transform (MeshScale, MeshOrigin, RotOrigin). Meshes saved without a base mesh are rebuilt from the
render data of their first LOD model (decode_skinning_stream).

Everything is returned as stored, in Unreal space. No Blender dependency.
"""

from dataclasses import dataclass, field

import numpy as np

from .package import Export, Package, PackageError, Reader, read_properties

SKELETAL_MESH_CLASS = 'SkeletalMesh'
SUPPORTED_FILE_VERSIONS = range(112, 120)   # no AuthKey (>= 120) or Karma data (>= 124); verified on 118

WEDGE_DTYPE = np.dtype([('point', '<u2'), ('u', '<f4'), ('v', '<f4')])
TRIANGLE_DTYPE = np.dtype([('wedges', '<u2', 3), ('material', 'u1'), ('aux_material', 'u1'), ('smoothing', '<u4')])
INFLUENCE_DTYPE = np.dtype([('weight', '<f4'), ('point', '<u2'), ('bone', '<u2')])


@dataclass
class Bone:
    name: str
    parent: int             # index into the bone list; the root is its own parent (0)
    rotation: tuple         # quaternion (x, y, z, w), relative to the parent, as stored
    position: tuple         # relative to the parent
    length: float = 0.0
    size: tuple = (0.0, 0.0, 0.0)
    flags: int = 0


@dataclass
class MeshMaterial:
    path: str | None        # 'Package.Group.Name' of the material, None when empty
    ref: int = 0            # object reference in the mesh's package
    poly_flags: int = 0


@dataclass
class Socket:
    alias: str
    bone: str
    origin: tuple
    axes: tuple             # X, Y, Z axis vectors


@dataclass
class SkeletalMesh:
    name: str
    path: str
    version: int = 0
    materials: list = field(default_factory=list)   # MeshMaterial per section (triangle material index)
    mesh_scale: tuple = (1.0, 1.0, 1.0)
    mesh_origin: tuple = (0.0, 0.0, 0.0)
    rot_origin: tuple = (0, 0, 0)                     # Pitch, Yaw, Roll (65536 = full turn)
    bones: list = field(default_factory=list)
    points: np.ndarray = None                       # (N, 3) float32
    wedges: np.ndarray = None                       # WEDGE_DTYPE
    triangles: np.ndarray = None                    # TRIANGLE_DTYPE
    influences: np.ndarray = None                   # INFLUENCE_DTYPE
    sockets: list = field(default_factory=list)
    animation_ref: int = 0                          # default MeshAnimation, 0 when none
    lod_count: int = 0
    source: str = 'base'                            # 'base' mesh, or rebuilt from the first 'lod' model


def read_array(r: Reader, dtype) -> np.ndarray:
    """A TArray of fixed-size items, read in one go."""
    dtype = np.dtype(dtype)
    count = r.index()
    if count < 0:
        raise PackageError(f'negative array size at offset {r.pos:#x}')
    return np.frombuffer(r.read(count * dtype.itemsize), dtype).copy()


def skip_array(r: Reader, item_size: int):
    count = r.index()
    if count < 0:
        raise PackageError(f'negative array size at offset {r.pos:#x}')
    r.read(count * item_size)


def read_lazy_array(r: Reader, dtype, exp: Export) -> np.ndarray:
    """A lazy array: absolute end offset in the file, then the array."""
    end = r.i32()
    data = read_array(r, dtype)
    if exp.serial_offset + r.pos != end:
        raise PackageError(f'{exp.path}: lazy array size mismatch')
    return data


def skip_lazy_array(r: Reader, exp: Export):
    end = r.i32()
    r.pos = end - exp.serial_offset
    if not 0 <= r.pos <= len(r.data):
        raise PackageError(f'{exp.path}: lazy array points outside the export')


SECTION_DTYPE = np.dtype([('material', '<u2'), ('min_stream_index', '<u2'), ('min_wedge', '<u2'),
                          ('max_wedge', '<u2'), ('num_stream_indices', '<u2'), ('bone', '<u2'), ('unused', '<u2'),
                          ('first_face', '<u2'), ('num_faces', '<u2')])
SKIN_POINT_DTYPE = np.dtype([('position', '<f4', 3), ('normal', '<u4')])
STREAM_END = 0xFFFFFFFF
SHARED_WEDGE = 0xF                  # top 4 bits of a stream word: wedge of an already-written point


def _read_lod_model(r: Reader, exp: Export) -> dict:
    """One LOD model. Keeps the render data (skinning stream, skin points, soft sections and indices)."""
    lod = {'skinning': read_array(r, '<u4'), 'skin_points': read_array(r, SKIN_POINT_DTYPE)}
    lod['soft_wedges'] = r.i32()
    lod['soft_sections'] = read_array(r, SECTION_DTYPE)
    lod['rigid_sections'] = read_array(r, SECTION_DTYPE)
    lod['soft_indices'] = read_array(r, '<u2')
    r.i32()
    lod['rigid_indices'] = read_array(r, '<u2')
    r.i32()
    r.read(12)                                      # rigid vertex stream header
    skip_array(r, 32)                               # rigid vertices: position, normal, UV
    for _ in range(4):                              # editable influences, wedges, faces, points
        skip_lazy_array(r, exp)
    r.read(24)                                      # distance factor, hysteresis, shared points, ...
    return lod


def decode_skinning_stream(stream: np.ndarray, num_wedges: int):
    """The packed skinning stream of a LOD model -> (wedges, influences), in WEDGE_DTYPE and INFLUENCE_DTYPE.

    One entry per wedge, ended by 0xFFFFFFFF. An entry starts with a word whose top 4 bits say:
    - 0xF: the wedge reuses a point written earlier; the low 28 bits / 6 index the list of shared
      points (see below). Then U, V.
    - otherwise: the wedge starts the next point. Bit 31 marks a point other wedges reuse (it takes the
      next slot in the shared list); bits 28-30 count the influence words after this one. Each influence
      word holds the weight in bits 12-27 (65535 = 1) and the bone index * 6 in bits 0-11. Then U, V.
    """
    words = stream.astype(np.int64)
    floats = stream.view('<f4')
    wedges = np.zeros(num_wedges, WEDGE_DTYPE)
    influences, shared = [], []
    i = point = 0
    for w in range(num_wedges):
        if i >= len(words):
            raise PackageError('skinning stream ends early')
        head = int(words[i])
        if head == STREAM_END:
            raise PackageError('skinning stream ends early')
        if head >> 28 == SHARED_WEDGE:
            slot, rest = divmod(head & 0x0FFFFFFF, 6)
            if rest or slot >= len(shared):
                raise PackageError('bad shared point in skinning stream')
            wedges[w]['point'] = shared[slot]
            i += 1
        else:
            count = 1 + ((head >> 28) & 7)
            if i + count > len(words):
                raise PackageError('skinning stream ends early')
            if head >> 31:
                shared.append(point)
            for word in words[i:i + count]:
                bone, rest = divmod(int(word) & 0xFFF, 6)
                if rest:
                    raise PackageError('bad bone index in skinning stream')
                influences.append(((int(word) >> 12 & 0xFFFF) / 65535.0, point, bone))
            wedges[w]['point'] = point
            point += 1
            i += count
        if i + 2 > len(words):
            raise PackageError('skinning stream ends early')
        wedges[w]['u'], wedges[w]['v'] = floats[i], floats[i + 1]
        i += 2
    if i >= len(words) or int(words[i]) != STREAM_END:
        raise PackageError('skinning stream has extra data')
    return wedges, np.array(influences, INFLUENCE_DTYPE), point


def _mesh_from_lod(mesh: 'SkeletalMesh', lod: dict):
    """Rebuild the editable arrays from a LOD model's render data (meshes stored without a base mesh)."""
    if len(lod['rigid_sections']):
        raise PackageError(f'{mesh.path}: rigid LOD sections are not supported')
    wedges, influences, num_points = decode_skinning_stream(lod['skinning'], lod['soft_wedges'])
    if num_points != len(lod['skin_points']):
        raise PackageError(f'{mesh.path}: skinning stream has {num_points} points, LOD has {len(lod["skin_points"])}')
    indices = lod['soft_indices'].astype(np.int64)
    triangles = np.zeros(len(indices) // 3, TRIANGLE_DTYPE)
    triangles['wedges'] = indices[:len(triangles) * 3].reshape(-1, 3)
    for section in lod['soft_sections']:
        first, count = int(section['first_face']), int(section['num_faces'])
        triangles['material'][first:first + count] = section['material']
    mesh.points = lod['skin_points']['position'].copy()
    mesh.wedges, mesh.influences, mesh.triangles = wedges, influences, triangles
    mesh.source = 'lod'


def read_skeletal_mesh(pkg: Package, exp: Export) -> SkeletalMesh:
    if pkg.file_version not in SUPPORTED_FILE_VERSIONS:
        raise PackageError(f'unsupported package version {pkg.file_version}')
    r = pkg.export_reader(exp)
    mesh = SkeletalMesh(exp.name, exp.path)
    read_properties(r, pkg)
    r.read(25 + 16)                                 # primitive bounding box and sphere

    # Level-of-detail mesh part.
    mesh.version = r.i32()
    r.i32()                                         # vertex count
    skip_array(r, 4)                                # packed vertex-animation vertices (empty)
    if mesh.version <= 1:
        skip_array(r, 38)                           # obsolete triangle list
    textures = r.tarray(r.index)
    mesh.mesh_scale = r.vec3()
    mesh.mesh_origin = r.vec3()
    mesh.rot_origin = (r.i32(), r.i32(), r.i32())
    if mesh.version <= 1:
        skip_array(r, 2)
    skip_array(r, 2)                                # face levels
    old_faces = read_array(r, np.dtype([('wedges', '<u2', 3), ('material', '<u2')]))
    skip_array(r, 2)                                # collapse wedges
    old_wedges = read_array(r, WEDGE_DTYPE)
    section_materials = read_array(r, np.dtype([('poly_flags', '<u4'), ('texture', '<i4')]))
    r.read(24)                                      # scale max and LOD parameters
    if mesh.version >= 3:
        r.read(4)
        r.index()                                   # impostor material
        r.read(12 + 12 + 12 + 4 + 12)
    if mesh.version >= 4:
        r.f32()

    for m in section_materials:
        ref = textures[m['texture']] if 0 <= m['texture'] < len(textures) else 0
        mesh.materials.append(MeshMaterial(pkg.object_path(ref) if ref else None, ref, int(m['poly_flags'])))

    # Skeletal part.
    old_points = read_array(r, np.dtype(('<f4', 3)))

    def bone():
        name = pkg.names[r.index()]
        flags = r.u32()
        rotation = (r.f32(), r.f32(), r.f32(), r.f32())
        position = r.vec3()
        length = r.f32()
        size = r.vec3()
        r.i32()                                     # child count
        return Bone(name, r.i32(), rotation, position, length, size, flags)
    mesh.bones = r.tarray(bone)
    mesh.animation_ref = r.index()
    r.i32()                                         # skeletal depth
    weight_indices = r.tarray(lambda: (read_array(r, '<u2'), r.i32()))
    bone_influences = read_array(r, np.dtype([('weight', '<u2'), ('bone', '<u2')]))
    aliases = r.tarray(lambda: pkg.names[r.index()])
    socket_bones = r.tarray(lambda: pkg.names[r.index()])
    coords = r.tarray(lambda: [r.vec3() for _ in range(4)])
    mesh.sockets = [Socket(a, b, c[0], tuple(c[1:])) for a, b, c in zip(aliases, socket_bones, coords)]

    if mesh.version <= 1:
        skip_array(r, 18)
        skip_array(r, 18)
        skip_array(r, 2)
        mesh.points, mesh.wedges = old_points, old_wedges
        mesh.triangles = np.zeros(len(old_faces), TRIANGLE_DTYPE)
        mesh.triangles['wedges'] = old_faces['wedges']
        mesh.triangles['material'] = old_faces['material']
        rows = []
        for count, (points, start) in enumerate(weight_indices, 1):
            index = start
            for point in points:
                for _ in range(count):
                    rows.append((bone_influences[index]['weight'] / 65535.0, point, bone_influences[index]['bone']))
                    index += 1
        mesh.influences = np.array(rows, INFLUENCE_DTYPE)
    else:
        lod_count = r.index()
        lods = [_read_lod_model(r, exp) for _ in range(lod_count)]
        mesh.lod_count = lod_count
        r.index()                                   # unused object reference
        mesh.points = read_lazy_array(r, np.dtype(('<f4', 3)), exp)
        mesh.wedges = read_lazy_array(r, WEDGE_DTYPE, exp)
        mesh.triangles = read_lazy_array(r, TRIANGLE_DTYPE, exp)
        mesh.influences = read_lazy_array(r, INFLUENCE_DTYPE, exp)
        skip_lazy_array(r, exp)                     # collapse wedges
        skip_lazy_array(r, exp)                     # per-triangle point list
        if not len(mesh.triangles) and lods:
            # Some packages keep only the built render data; rebuild the mesh from the first LOD.
            _mesh_from_lod(mesh, lods[0])
    # Anything after this belongs to newer engine versions (sockets/collision) and is ignored.
    _check(mesh)
    return mesh


def _check(mesh: SkeletalMesh):
    n_points, n_wedges, n_bones = len(mesh.points), len(mesh.wedges), len(mesh.bones)
    if not n_bones:
        raise PackageError(f'{mesh.path}: no bones')
    if n_wedges and mesh.wedges['point'].max() >= n_points:
        raise PackageError(f'{mesh.path}: wedge points outside the point list')
    if len(mesh.triangles) and mesh.triangles['wedges'].max() >= n_wedges:
        raise PackageError(f'{mesh.path}: triangle wedges outside the wedge list')
    if len(mesh.influences):
        if mesh.influences['point'].max() >= n_points or mesh.influences['bone'].max() >= n_bones:
            raise PackageError(f'{mesh.path}: bone influences outside the point or bone list')
    for i, b in enumerate(mesh.bones):
        if not 0 <= b.parent < n_bones or (i and b.parent >= i):
            raise PackageError(f'{mesh.path}: bone {b.name} has an invalid parent')
