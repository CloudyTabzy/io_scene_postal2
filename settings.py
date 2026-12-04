"""Scene-level settings: the Scene.postal2 root property group and its Properties panel.

Every format adds its scene settings here as a PointerProperty, so all add-on data lives
under one namespace (scene.postal2.*).
"""

import bpy
from bpy.props import PointerProperty
from bpy.types import Context, Panel, PropertyGroup

from .core.transform import POSTAL2_PG_transform, draw_transform_controls
from .formats.ase.properties import POSTAL2_PG_ase_export


class POSTAL2_PG_scene(PropertyGroup):
    transform: PointerProperty(type=POSTAL2_PG_transform)
    ase_export: PointerProperty(type=POSTAL2_PG_ase_export)


class POSTAL2_PT_scene_settings(Panel):
    bl_label = 'POSTAL 2'
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = 'scene'
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context: Context):
        return context.space_data.type == 'PROPERTIES' and hasattr(context.scene, 'postal2')

    def draw(self, context: Context):
        layout = self.layout
        assert layout is not None

        transform_header, transform_panel = layout.panel('Transform', default_closed=True)
        transform_header.label(text='Transform')

        if transform_panel:
            flow = transform_panel.grid_flow()
            draw_transform_controls(flow, context.scene.postal2.transform)


classes = (
    POSTAL2_PG_scene,
    POSTAL2_PT_scene_settings,
)

_register_classes, _unregister_classes = bpy.utils.register_classes_factory(classes)


def register():
    _register_classes()
    bpy.types.Scene.postal2 = PointerProperty(type=POSTAL2_PG_scene, options={'HIDDEN'})


def unregister():
    del bpy.types.Scene.postal2
    _unregister_classes()
