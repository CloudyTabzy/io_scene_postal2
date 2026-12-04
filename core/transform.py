"""Coordinate-system conversion and transform settings shared by every format."""

import math

import bpy
from bpy.props import EnumProperty, FloatProperty
from bpy.types import Context, PropertyGroup, Scene, UILayout
from mathutils import Matrix, Vector

AXIS_IDENTIFIERS = ('X', 'Y', 'Z', '-X', '-Y', '-Z')

FORWARD_AXIS_ITEMS = tuple((axis, f'{axis} Forward', '') for axis in AXIS_IDENTIFIERS)
UP_AXIS_ITEMS = tuple((axis, f'{axis} Up', '') for axis in AXIS_IDENTIFIERS)

TRANSFORM_SOURCE_ITEMS = (
    ('SCENE', 'Scene', ''),
    ('CUSTOM', 'Custom', ''),
)


def _forward_axis_update(self, _context: Context):
    if self.forward_axis[-1] == self.up_axis[-1]:
        self.up_axis = next((axis for axis in AXIS_IDENTIFIERS if axis[-1] != self.forward_axis[-1]), 'Z')


def _up_axis_update(self, _context: Context):
    if self.up_axis[-1] == self.forward_axis[-1]:
        self.forward_axis = next((axis for axis in AXIS_IDENTIFIERS if axis[-1] != self.up_axis[-1]), 'X')


class TransformMixin:
    transform_source: EnumProperty(name='Transform Source', items=TRANSFORM_SOURCE_ITEMS, default='SCENE', description='The source of the transform to apply to the exported geometry')
    scale: FloatProperty(name='Scale', default=1.0, min=0.0001, soft_max=1000.0, description='Scale factor to apply to the exported geometry')
    forward_axis: EnumProperty(name='Forward', items=FORWARD_AXIS_ITEMS, default='X', update=_forward_axis_update)
    up_axis: EnumProperty(name='Up', items=UP_AXIS_ITEMS, default='Z', update=_up_axis_update)


class POSTAL2_PG_transform(PropertyGroup, TransformMixin):
    """Scene-wide default transform (Scene.postal2.transform)."""


def get_vector_from_axis_identifier(axis_identifier: str) -> Vector:
    match axis_identifier:
        case 'X':
            return Vector((1.0, 0.0, 0.0))
        case 'Y':
            return Vector((0.0, 1.0, 0.0))
        case 'Z':
            return Vector((0.0, 0.0, 1.0))
        case '-X':
            return Vector((-1.0, 0.0, 0.0))
        case '-Y':
            return Vector((0.0, -1.0, 0.0))
        case '-Z':
            return Vector((0.0, 0.0, -1.0))
        case _:
            assert False, f"Invalid axis identifier '{axis_identifier}'"


def get_coordinate_system_transform(forward_axis: str = 'X', up_axis: str = 'Z') -> Matrix:
    forward = get_vector_from_axis_identifier(forward_axis)
    up = get_vector_from_axis_identifier(up_axis)
    left = up.cross(forward)
    assert isinstance(left, Vector)
    return Matrix((
        (forward.x, forward.y, forward.z, 0.0),
        (left.x, left.y, left.z, 0.0),
        (up.x, up.y, up.z, 0.0),
        (0.0, 0.0, 0.0, 1.0)
    ))


# PostEd mirrors X when it imports ASE vertices: Unreal space = POSTED_MIRROR_X @ ASE space.
POSTED_MIRROR_X = Matrix.Scale(-1.0, 4, Vector((1.0, 0.0, 0.0)))


def get_blender_to_ase_matrix(scale: float, forward_axis: str, up_axis: str) -> Matrix:
    """Blender space -> ASE file space, as the ASE exporter applies it (on top of matrix_world)."""
    return (get_coordinate_system_transform(forward_axis, up_axis) @
            Matrix.Rotation(math.pi, 4, 'Z') @
            Matrix.Scale(scale, 4))


def get_unreal_to_blender_matrix(scale: float, forward_axis: str, up_axis: str) -> Matrix:
    """Unreal space (as stored in packages) -> Blender space.

    The exact inverse of "ASE export + PostEd import" with the same settings, so importing a mesh
    and exporting it again reproduces the original coordinates.
    """
    return (POSTED_MIRROR_X @ get_blender_to_ase_matrix(scale, forward_axis, up_axis)).inverted()


def resolve_transform_settings(props: TransformMixin, scene: Scene) -> TransformMixin:
    """Return the settings that actually apply: the scene defaults or the custom ones on `props`."""
    match props.transform_source:
        case 'SCENE':
            return scene.postal2.transform
        case 'CUSTOM':
            return props
        case _:
            assert False, f'Unknown transform source {props.transform_source}'


def draw_transform_controls(layout: UILayout, props: TransformMixin):
    layout.use_property_split = True
    layout.use_property_decorate = False
    layout.prop(props, 'scale')
    layout.prop(props, 'forward_axis')
    layout.prop(props, 'up_axis')


def draw_transform_panel(layout: UILayout, props: TransformMixin):
    """Collapsible Transform panel for operators: source (scene/custom) and the resulting values."""
    transform_header, transform_panel = layout.panel('Transform', default_closed=True)
    transform_header.label(text='Transform')

    if transform_panel:
        transform_panel.use_property_split = True
        transform_panel.use_property_decorate = False

        if hasattr(props, 'export_space'):
            transform_panel.prop(props, 'export_space')

        transform_panel.prop(props, 'transform_source')

        flow = transform_panel.grid_flow()
        flow.enabled = props.transform_source != 'SCENE'
        draw_transform_controls(flow, resolve_transform_settings(props, bpy.context.scene))


classes = (
    POSTAL2_PG_transform,
)
