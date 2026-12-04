"""StaticMesh exports (package file version 118, as shipped with POSTAL 2).

Positions are returned exactly as stored, in Unreal space. Conversion to Blender space is the
importer's job.
"""

from dataclasses import dataclass, field

from .package import Export, Package, PackageError, Reader, read_properties

STATIC_MESH_CLASS = 'StaticMesh'
SUPPORTED_FILE_VERSIONS = range(112, 126)  # layout shared by these versions (verified on 118)


@dataclass
class Section:
    is_strip: int
    first_index: int
    min_vertex: int
    max_vertex: int
    num_triangles: int
    num_primitives: int


@dataclass
class RawTriangle:
    """One source triangle as it was imported (positions in Unreal space, UVs as stored)."""
    positions: tuple        # 3 x (x, y, z)
    uvs: list               # per UV channel: 3 x (u, v)
    colors: tuple           # 3 x (r, g, b, a) bytes
    material_index: int
    smoothing_mask: int     # unsigned 32-bit


@dataclass
class MaterialSlot:
    path: str | None        # e.g. 'StuffSkins.Catnip' (package.group.name), None when empty
    enable_collision: bool = True
    ref: int = 0            # the object reference in the mesh's package (export > 0, import < 0)

    @property
    def name(self) -> str | None:
        """Bare object name, which is what PostEd's ASE importer matches against."""
        return None if self.path is None else self.path.rpartition('.')[2]


@dataclass
class StaticMesh:
    name: str
    path: str
    materials: list = field(default_factory=list)
    flags: dict = field(default_factory=dict)       # bool properties present on the export
    sections: list = field(default_factory=list)
    positions: list = field(default_factory=list)   # render vertex stream
    normals: list = field(default_factory=list)
    colors: list = field(default_factory=list)      # render colour stream, (r, g, b, a)
    alphas: list = field(default_factory=list)
    uv_streams: list = field(default_factory=list)  # per channel: list of (u, v) per render vertex
    indices: list = field(default_factory=list)
    collision_model_ref: int = 0
    raw_triangles: list = field(default_factory=list)
    internal_version: int = 0
    physics_props_ref: int = 0                      # KMeshProps (Karma), not decoded


def _read_box(r: Reader):
    return r.vec3(), r.vec3(), r.u8()


def _parse_materials(prop, pkg: Package) -> list:
    """'Materials' array property: count, then each StaticMeshMaterial as tagged properties."""
    r = Reader(prop.data)
    slots = []
    for _ in range(r.index()):
        slot = MaterialSlot(None)
        for p in read_properties(r, pkg):
            if p.name == 'Material':
                ref = Reader(p.data).index()
                slot.path = pkg.object_path(ref) if ref else None
                slot.ref = ref
            elif p.name == 'EnableCollision':
                slot.enable_collision = p.bool_value
        slots.append(slot)
    return slots


def _read_raw_triangle(r: Reader) -> RawTriangle:
    positions = (r.vec3(), r.vec3(), r.vec3())
    num_uvs = r.i32()
    if not 0 <= num_uvs <= 8:
        raise PackageError(f'raw triangle has {num_uvs} UV channels')
    uvs = [((r.f32(), r.f32()), (r.f32(), r.f32()), (r.f32(), r.f32())) for _ in range(num_uvs)]
    colors = (tuple(r.read(4)), tuple(r.read(4)), tuple(r.read(4)))
    material_index = r.i32()
    smoothing_mask = r.u32()
    return RawTriangle(positions, uvs, colors, material_index, smoothing_mask)


def read_static_mesh(pkg: Package, exp: Export) -> StaticMesh:
    if pkg.file_version not in SUPPORTED_FILE_VERSIONS:
        raise PackageError(f'unsupported package version {pkg.file_version}')
    r = pkg.export_reader(exp)
    mesh = StaticMesh(exp.name, exp.path)

    for p in read_properties(r, pkg):
        if p.name == 'Materials':
            mesh.materials = _parse_materials(p, pkg)
        elif p.type == 'Bool':
            mesh.flags[p.name] = p.bool_value

    _read_box(r)                                    # primitive bounding box
    r.read(16)                                      # bounding sphere
    mesh.sections = r.tarray(lambda: Section(r.i32(), r.u16(), r.u16(), r.u16(), r.u16(), r.u16()))
    _read_box(r)
    for _ in range(r.index()):                      # vertex stream: position + normal
        mesh.positions.append(r.vec3())
        mesh.normals.append(r.vec3())
    r.i32()                                         # revision
    mesh.colors = r.tarray(lambda: tuple(r.read(4)))
    r.i32()
    mesh.alphas = r.tarray(lambda: tuple(r.read(4)))
    r.i32()

    def uv_stream():
        uvs = r.tarray(lambda: (r.f32(), r.f32()))
        r.i32()                                     # coordinate index
        r.i32()                                     # revision
        return uvs
    mesh.uv_streams = r.tarray(uv_stream)
    mesh.indices = r.tarray(r.u16)
    r.i32()
    r.tarray(r.u16)                                 # wireframe indices
    r.i32()
    mesh.collision_model_ref = r.index()
    r.tarray(lambda: (r.read(64), [r.index() for _ in range(4)]))   # collision triangles
    r.tarray(lambda: ([r.index() for _ in range(4)], _read_box(r)))  # collision tree nodes

    raw_end = r.i32()                               # lazy array: absolute end offset
    mesh.raw_triangles = r.tarray(lambda: _read_raw_triangle(r))
    if exp.serial_offset + r.pos != raw_end:
        raise PackageError(f'{exp.path}: raw triangle data size mismatch')
    mesh.internal_version = r.i32()
    mesh.physics_props_ref = r.index()
    if r.pos != len(r.data):
        raise PackageError(f'{exp.path}: {len(r.data) - r.pos} unread bytes')
    return mesh


# --- Collision: the UModel referenced by a StaticMesh and its source polygons ---------------

def _read_zone_mask(r: Reader, pkg: Package) -> bytes:
    """POSTAL 2 packages (licensee >= 1) store 256-bit zone masks: i32 byte count + bytes."""
    if pkg.licensee_version >= 1:
        return r.read(r.i32())
    return r.read(8)


def _model_polys_ref(pkg: Package, model: Export) -> int:
    """Walk a Model export up to its Polys reference (the BSP data before it is skipped)."""
    r = pkg.export_reader(model)
    read_properties(r, pkg)
    _read_box(r)
    r.read(16)
    r.tarray(r.vec3)                                # vectors
    r.tarray(r.vec3)                                # points

    def node():
        r.read(16)                                  # plane
        _read_zone_mask(r, pkg)
        r.u8()                                      # flags
        for _ in range(7):
            r.index()
        r.read(32)                                  # two bounding spheres
        r.read(3)                                   # zones, vertex count
        r.read(20)                                  # leaves, section, first vertex, lightmap
    r.tarray(node)

    def surf():
        r.index()                                   # material
        r.u32()                                     # poly flags
        for _ in range(6):                          # base, normal, texture U/V, lightmap, actor
            r.index()
        r.read(16)                                  # plane
        r.f32()                                     # lightmap scale
    r.tarray(surf)
    r.tarray(lambda: (r.index(), r.index()))        # verts
    r.i32()                                         # shared sides
    for _ in range(r.i32()):                        # zones
        r.index()
        _read_zone_mask(r, pkg)
        _read_zone_mask(r, pkg)
        r.f32()
    return r.index()


def _read_polys(pkg: Package, polys: Export) -> list:
    r = pkg.export_reader(polys)
    read_properties(r, pkg)
    count, _capacity = r.i32(), r.i32()
    result = []
    for _ in range(count):
        num_vertices = r.index()
        r.read(48)                                  # base, normal, texture U/V
        result.append([r.vec3() for _ in range(num_vertices)])
        r.u32()                                     # poly flags
        for _ in range(5):                          # actor, material, item name, link, brush poly
            r.index()
        r.f32()                                     # lightmap scale
    if r.pos != len(r.data):
        raise PackageError(f'{polys.path}: {len(r.data) - r.pos} unread bytes')
    return result


def read_collision_polygons(pkg: Package, mesh: StaticMesh) -> list:
    """Source polygons of the MCDCX collision hulls, in the order the editor stored them.

    The editor stores each imported triangle with its corners reversed; this returns them
    reversed back, i.e. in the same winding as the render triangles.
    """
    if mesh.collision_model_ref <= 0:
        return []
    model = pkg.export(mesh.collision_model_ref)
    polys = pkg.export(_model_polys_ref(pkg, model))
    if polys.class_name != 'Polys':
        raise PackageError(f'{model.path}: expected a Polys reference, found {polys.class_name}')
    return [list(reversed(poly)) for poly in _read_polys(pkg, polys)]
