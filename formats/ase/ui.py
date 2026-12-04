"""UI lists and panel-drawing helpers for the ASE export operators.

Drawing helpers take operator idnames as arguments so this module never imports
the operators (which import it).
"""

import bpy
from bpy.types import UIList, UILayout

from ...core.transform import TransformMixin, draw_transform_controls, resolve_transform_settings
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


def draw_transform_panel(layout: UILayout, props: TransformMixin):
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


def draw_advanced_panel(layout: UILayout, props):
    advanced_header, advanced_panel = layout.panel('Advanced', default_closed=True)
    advanced_header.label(text='Advanced')

    if advanced_panel:
        advanced_panel.use_property_split = True
        advanced_panel.use_property_decorate = False
        advanced_panel.prop(props, 'object_eval_state')

        fixes_header, fixes_panel = advanced_panel.panel('Fixes', default_closed=True)
        fixes_header.label(text='Fixes')

        if fixes_panel:
            fixes_panel.use_property_split = True
            fixes_panel.use_property_decorate = False
            fixes_panel.prop(props, 'should_invert_normals')
            fixes_panel.prop(props, 'scct_versus_mcdcx_flip')


classes = (
    POSTAL2_UL_ase_material_mapping,
)
