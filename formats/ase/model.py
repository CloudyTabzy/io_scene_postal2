"""In-memory model of an ASE (ASCII Scene Export) file, as written for PostEd."""

from typing import List


class ASEFace:
    def __init__(self):
        self.a: int = 0
        self.b: int = 0
        self.c: int = 0
        self.ab: int = 0
        self.bc: int = 0
        self.ca: int = 0
        self.smoothing: int = 0     # 32-bit smoothing mask, 0 = faceted (see smoothing.py)
        self.material_index: int = 0


class ASEVertexNormal:
    def __init__(self):
        self.vertex_index: int = 0
        self.normal: tuple[float, float, float] = (0.0, 0.0, 0.0)


class ASEFaceNormal:
    def __init__(self):
        self.normal: tuple[float, float, float] = (0.0, 0.0, 1.0)
        self.vertex_normals: list[ASEVertexNormal] = [ASEVertexNormal()] * 3


# NODE_NAME of the single GEOMOBJECT holding all render geometry (PostEd ignores it,
# but it must not start with 'MCD').
RENDER_NODE_NAME = 'io_scene_postal2'

# PostEd only recognises MCDCX-prefixed collision nodes; other MCD* nodes are skipped.
COLLISION_PREFIX = 'MCDCX_'


def is_collision_name(name: str) -> bool:
    return name.startswith(COLLISION_PREFIX)


# Custom property marking a Game Shading Preview object (value: name of the previewed object).
# The builder skips such objects so a preview is never exported.
PREVIEW_SOURCE_PROPERTY = 'postal2_preview_source'


class ASESource:
    """One Blender object that contributed faces to a geometry object."""
    def __init__(self, dfs_object, transform, corner_order: tuple[int, int, int]):
        self.dfs_object = dfs_object        # core.traversal.DfsObject
        self.transform = transform          # object space -> ASE space (mathutils.Matrix)
        self.corner_order = corner_order    # ASE face corner j = loop triangle corner corner_order[j]


class ASEUVLayer:
    def __init__(self):
        self.texture_vertices: list[tuple[float, float, float]] = []


class ASEGeometryObject:
    def __init__(self):
        self.name: str = ''
        self.vertices: list[tuple[float, float, float]] = []
        self.uv_layers: list[ASEUVLayer] = []
        self.faces: list[ASEFace] = []
        self.texture_vertex_faces: list[tuple[int, int, int]] = []
        self.face_normals: list[ASEFaceNormal] = []
        self.vertex_colors: list[tuple[int, int, int]] = []    # sRGB bytes per loop
        self.vertex_offset: int = 0
        self.texture_vertex_offset: int = 0
        self.sources: list[ASESource] = []
        self.face_sources: list[tuple[int, int]] = []   # per face: (source index, loop triangle index)

    @property
    def is_collision(self):
        return is_collision_name(self.name)


class ASEScene:
    def __init__(self):
        self.materials: List[str] = []
        self.geometry_objects: List[ASEGeometryObject] = []
        self.errors: List[str] = []     # block the export (see validation.py)
        self.warnings: List[str] = []
        self.notes: List[str] = []
        self.smoothing_stored_objects: int = 0   # objects exported with their stored masks
