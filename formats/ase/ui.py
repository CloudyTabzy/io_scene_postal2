"""UI lists and panel-drawing helpers for the ASE export operators.

Drawing helpers take operator idnames as arguments so this module never imports
the operators (which import it).
"""

import textwrap

import bpy
from bpy.types import Panel, UIList, UILayout

from ...core.transform import draw_transform_panel  # noqa: F401  (re-exported for operators)
from . import validation
from .model import PREVIEW_SOURCE_PROPERTY
from .preview import MAX_PROPERTY, MEAN_PROPERTY, preview_objects
from .properties import MaterialMappingMixin, VertexColorMixin


class POSTAL2_UL_ase_material_mapping(UIList):
    bl_idname = 'POSTAL2_UL_ase_material_mapping'

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row()
        material = bpy.data.materials.get(item.key, None)
        col = row.column()
        col.enabled = False
        col.prop(item, 'key', text='', emboss=False, icon_value=layout.icon(material) if material is not None else 0)
        row.label(icon='RIGHTARROW', text='')
        material = bpy.data.materials.get(item.value, None)
        row.prop(item, 'value', text='', emboss=False, icon_value=layout.icon(material) if material is not None else 0)


def draw_materials_panel(
        layout: UILayout,
        props: MaterialMappingMixin,
        populate_operator_idname: str,
        add_operator_idname: str,
        remove_operator_idname: str,
        move_up_operator_idname: str,
        move_down_operator_idname: str
        ):
    materials_header, materials_panel = layout.panel('Materials', default_closed=False)
    materials_header.label(text='Materials')

    if materials_panel:
        flow = materials_panel.grid_flow()
        flow.use_property_split = True
        flow.use_property_decorate = False
        flow.prop(props, 'material_mode')
        if props.material_mode == 'MANUAL':
            row = flow.row()
            row.template_list(POSTAL2_UL_ase_material_mapping.bl_idname, '', props, 'material_mapping', props, 'material_mapping_index')
            col = row.column(align=True)
            col.operator(populate_operator_idname, icon='FILE_REFRESH', text='')
            col.separator()
            col.operator(add_operator_idname, icon='ADD', text='')
            col.operator(remove_operator_idname, icon='REMOVE', text='')
            col.separator()
            col.operator(move_up_operator_idname, icon='TRIA_UP', text='')
            col.operator(move_down_operator_idname, icon='TRIA_DOWN', text='')


def draw_vertex_colors_panel(layout: UILayout, props: VertexColorMixin, populate_operator_idname: str):
    vertex_colors_header, vertex_colors_panel = layout.panel_prop(props, 'should_export_vertex_colors')
    row = vertex_colors_header.row()
    row.prop(props, 'should_export_vertex_colors', text='Vertex Colors')

    if vertex_colors_panel:
        vertex_colors_panel.use_property_split = True
        vertex_colors_panel.use_property_decorate = False
        vertex_colors_panel.prop(props, 'vertex_color_mode', text='Mode')
        if props.vertex_color_mode == 'EXPLICIT':
            row.use_property_split = False
            row = vertex_colors_panel.row()
            split = row.split(factor=0.4, align=True)
            split.alignment = 'RIGHT'
            split.label(text='Attribute')
            row = split.row(align=True)
            row.operator(populate_operator_idname, icon='FILE_REFRESH', text='')
            row.prop(props, 'vertex_color_attribute', icon='GROUP_VCOL', text='')


def draw_advanced_panel(layout: UILayout, props):
    advanced_header, advanced_panel = layout.panel('Advanced', default_closed=True)
    advanced_header.label(text='Advanced')

    if advanced_panel:
        advanced_panel.use_property_split = True
        advanced_panel.use_property_decorate = False
        advanced_panel.prop(props, 'object_eval_state')
        advanced_panel.prop(props, 'smoothing_source')
        advanced_panel.prop(props, 'include_collision_children')

        fixes_header, fixes_panel = advanced_panel.panel('Fixes', default_closed=True)
        fixes_header.label(text='Fixes')

        if fixes_panel:
            fixes_panel.use_property_split = True
            fixes_panel.use_property_decorate = False
            fixes_panel.prop(props, 'should_invert_normals')
            fixes_panel.prop(props, 'scct_versus_mcdcx_flip')


def draw_wrapped(layout, text: str, icon: str = 'NONE', width: int = 60):
    """Labels for a long message, wrapped (Blender labels don't wrap)."""
    for i, line in enumerate(textwrap.wrap(text, width) or ['']):
        layout.label(text=line, icon=icon if i == 0 else 'BLANK1')


def draw_check_result(layout, result, width: int = 60):
    """Errors (block the export), warnings and notes of a validation.CheckResult."""
    column = layout.column(align=True)
    for text in result.errors:
        draw_wrapped(column, text, 'CANCEL', width)
    for text in result.warnings:
        draw_wrapped(column, text, 'ERROR', width)
    for text in result.notes:
        draw_wrapped(column, text, 'INFO', width)
    if result.ok and not result.warnings:
        column.label(text='No problems found', icon='CHECKMARK')


class POSTAL2_PT_ase_check(Panel):
    """3D View sidebar > POSTAL 2: check the selection for problems PostEd would have."""
    bl_idname = 'POSTAL2_PT_ase_check'
    bl_label = 'PostEd Check'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'POSTAL 2'

    def draw(self, context):
        layout = self.layout
        layout.operator('postal2.ase_check', text='Check Selection', icon='VIEWZOOM')
        result = validation.last_check
        if result is None:
            layout.label(text='Exports are checked too', icon='INFO')
            return
        region = getattr(context, 'region', None)
        width = max(24, int(region.width / 7.5)) if region is not None and region.width else 48
        box = layout.box()
        box.label(text=f'Last check: {result.summary().split(": ", 1)[-1]}')
        draw_check_result(box, result, width)


class POSTAL2_PT_game_shading_preview(Panel):
    """3D View sidebar > POSTAL 2: show how the game will shade the selection once exported."""
    bl_idname = 'POSTAL2_PT_game_shading_preview'
    bl_label = 'Game Shading Preview'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'POSTAL 2'

    def draw(self, context):
        layout = self.layout
        previews = preview_objects()
        column = layout.column(align=True)
        column.operator('postal2.game_shading_preview', icon='NORMALS_VERTEX_FACE',
                        text='Refresh Preview' if previews else 'Preview Game Shading')
        if not previews:
            layout.label(text='Uses the scene export settings', icon='INFO')
            return
        column.operator('postal2.game_shading_preview_clear', text='Clear Preview', icon='X')

        box = layout.box().column(align=True)
        box.label(text='Difference from Blender:')
        for obj in previews[:10]:
            box.label(text=f'{obj.get(PREVIEW_SOURCE_PROPERTY, obj.name)}: mean {obj.get(MEAN_PROPERTY, 0.0):.1f}°, '
                           f'max {obj.get(MAX_PROPERTY, 0.0):.1f}°')
        if len(previews) > 10:
            box.label(text=f'... and {len(previews) - 10} more')

        shading = getattr(context.space_data, 'shading', None)
        if shading is not None and shading.type == 'SOLID':
            layout.prop(shading, 'color_type', text='Color')
            if shading.color_type != 'VERTEX':
                layout.label(text='Color > Attribute shows deviation colors')


classes = (
    POSTAL2_UL_ase_material_mapping,
    POSTAL2_PT_ase_check,
    POSTAL2_PT_game_shading_preview,
)
