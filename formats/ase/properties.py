"""Property groups and mixins for ASE export settings."""

from typing import Iterable, Set

from bpy.props import BoolProperty, CollectionProperty, EnumProperty, IntProperty, StringProperty
from bpy.types import Mesh, Object, PropertyGroup

from ...core.transform import TransformMixin

MATERIAL_MODE_ITEMS = (
    ('AUTOMATIC', 'Automatic', ''),
    ('MANUAL', 'Manual', ''),
)

VERTEX_COLOR_MODE_ITEMS = (
    ('ACTIVE', 'Active', 'Use the active vertex color attribute of each selected object'),
    ('EXPLICIT', 'Explicit', 'Use the vertex color attribute specified below'),
)

SMOOTHING_SOURCE_ITEMS = (
    ('AUTO', 'Auto',
     'Use the smoothing masks stored by the POSTAL 2 importer when they still match the mesh (exact '
     'round trip); otherwise compute smoothing groups from sharp edges and flat faces'),
    ('SHARP_EDGES', 'Sharp Edges', 'Always compute smoothing groups from sharp edges and flat faces'),
)

OBJECT_EVAL_STATE_ITEMS = (
    ('EVALUATED', 'Evaluated', 'Use data from fully evaluated object'),
    ('ORIGINAL', 'Original', 'Use data from original object with no modifiers applied'),
)


class POSTAL2_PG_ase_material_mapping(PropertyGroup):
    """Blender material name (key) -> name written to the ASE (value)."""
    key: StringProperty()
    value: StringProperty()


class MaterialMappingMixin:
    material_mode: EnumProperty(name='Material Mode', items=MATERIAL_MODE_ITEMS, default='AUTOMATIC', description='The material mode to use for the exported geometry')
    material_mapping: CollectionProperty(name='Materials', type=POSTAL2_PG_ase_material_mapping)
    material_mapping_index: IntProperty(name='Index', default=0)


def get_vertex_color_attributes_from_objects(objects: Iterable[Object]) -> Set[str]:
    """
    Get the unique vertex color attributes from all the selected objects.
    :param objects: The objects to search for vertex color attributes.
    :return: A set of unique vertex color attributes.
    """
    items = set()
    for obj in filter(lambda x: x.type == 'MESH', objects):
        assert isinstance(obj.data, Mesh)
        for layer in filter(lambda x: x.domain in ('CORNER', 'POINT'), obj.data.color_attributes):
            items.add(layer.name)
    return items


def _vertex_color_attribute_items(self, _context):
    return [(x.name, x.name, '') for x in self.vertex_color_attributes]


class POSTAL2_PG_ase_vertex_color_attribute(PropertyGroup):
    name: StringProperty()


class VertexColorMixin:
    should_export_vertex_colors: BoolProperty(name='Export Vertex Colors', default=True)
    vertex_color_mode: EnumProperty(name='Vertex Color Mode', items=VERTEX_COLOR_MODE_ITEMS)
    has_vertex_colors: BoolProperty(name='Has Vertex Colors', default=False, options={'HIDDEN'})
    vertex_color_attributes: CollectionProperty(type=POSTAL2_PG_ase_vertex_color_attribute, options={'HIDDEN'})
    vertex_color_attribute: EnumProperty(name='Attribute', items=_vertex_color_attribute_items)


class AseExportMixin(TransformMixin, MaterialMappingMixin, VertexColorMixin):
    object_eval_state: EnumProperty(items=OBJECT_EVAL_STATE_ITEMS, name='Data', default='EVALUATED')
    smoothing_source: EnumProperty(items=SMOOTHING_SOURCE_ITEMS, name='Smoothing', default='AUTO')
    include_collision_children: BoolProperty(
        name='Include Collision Children', default=True,
        description='Also export MCDCX_ collision objects parented under the exported objects, without '
                    'selecting them (as the importer creates them)')
    should_invert_normals: BoolProperty(name='Invert Normals', default=False, description='Invert the normals of the exported geometry. This should be used if the software you are exporting to uses a different winding order than Blender')
    scct_versus_mcdcx_flip: BoolProperty(name='SCCT MCDCX Flip', default=False, description='Flip X and Y axes for MCDCX collision meshes only (for Splinter Cell: Chaos Theory Versus compatibility)')


class POSTAL2_PG_ase_export(PropertyGroup, AseExportMixin):
    """Scene-level ASE export settings (Scene.postal2.ase_export)."""


classes = (
    POSTAL2_PG_ase_material_mapping,
    POSTAL2_PG_ase_vertex_color_attribute,
    POSTAL2_PG_ase_export,
)
