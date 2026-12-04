"""ASE export operators: scene/selection export, collection export, list helpers, and the Game Shading
Preview."""

from typing import Iterable, List, Optional, cast

import math

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, StringProperty
from bpy.types import Collection, Context, Event, Material, Object, Operator, SpaceProperties
from bpy_extras.io_utils import ExportHelper
from mathutils import Matrix, Vector

from ...core.materials import get_unique_materials
from ...core.transform import resolve_transform_settings
from ...core.traversal import DfsObject, dfs_collection_objects, dfs_objects_recursive
from .builder import ASEBuildError, ASEBuildOptions, build_ase
from .model import is_collision_name
from . import validation
from .preview import PreviewError, build_preview, clear_preview, is_preview, preview_objects
from .properties import AseExportMixin, MaterialMappingMixin, VertexColorMixin, get_vertex_color_attributes_from_objects
from .ui import draw_advanced_panel, draw_check_result, draw_materials_panel, draw_transform_panel, draw_vertex_colors_panel
from .validation import CheckResult
from .writer import ASEWriteError, write_ase

EXPORT_SPACE_ITEMS = (
    ('WORLD', 'World Space', 'Export the collection in world space'),
    ('INSTANCE', 'Instance Space', 'Export the collection in instance space'),
)


# --- Context helpers ---------------------------------------------------------------

def _get_collection_from_context(context: Context) -> Optional[Collection]:
    if context.space_data.type != 'PROPERTIES':
        return None

    space_data = cast(SpaceProperties, context.space_data)

    if space_data.use_pin_id:
        return cast(Collection, space_data.pin_id)
    else:
        return context.collection


def _get_collection_export_operator_from_context(context: Context) -> 'POSTAL2_OT_ase_export_collection | None':
    collection = _get_collection_from_context(context)
    if collection is None or collection.active_exporter_index is None:
        return None
    if not 0 <= collection.active_exporter_index < len(collection.exporters):
        return None
    exporter = collection.exporters[collection.active_exporter_index]
    # TODO: make sure this is actually an ASE exporter.
    return exporter.export_properties


def _get_selected_mesh_objects(context: Context) -> List[Object]:
    if context.selected_objects is None:
        return []
    dfs_objects = list(filter(lambda x: x.obj.type == 'MESH', dfs_objects_recursive(context.selected_objects)))
    return [x.obj for x in dfs_objects]


def _collision_children(objects: Iterable[Object], props: AseExportMixin) -> List[Object]:
    """MCDCX_ collision meshes parented (at any depth) under `objects` and not among them."""
    if not props.include_collision_children:
        return []
    seen = set(objects)
    children = []
    for obj in list(seen):
        for child in obj.children_recursive:
            if child.type == 'MESH' and is_collision_name(child.name) and child not in seen:
                seen.add(child)
                children.append(child)
    return sorted(children, key=lambda x: x.name)


def _export_selection(context: Context, props: AseExportMixin) -> tuple[List[Object], List[Object]]:
    """(objects to export, collision children added to the selection). Preview objects are left out."""
    selected = [x for x in (context.selected_objects or []) if not is_preview(x)]
    children = _collision_children(selected, props)
    return selected + children, children


def _note_collision_children(ase, children):
    if children:
        ase.notes.insert(0, f'Included {len(children)} MCDCX_ collision child object(s): '
                            + ', '.join(x.name for x in children[:6]) + (' ...' if len(children) > 6 else ''))


def _get_unique_materials_from_selected_objects(context: Context) -> List[Material]:
    return get_unique_materials(context.evaluated_depsgraph_get(), _get_selected_mesh_objects(context))


# --- Source mixins: where list operators find their objects and settings --------------

class ObjectsSource:
    """Mixin interface: subclasses implement _get_objects."""

    @staticmethod
    def _get_objects(context: Context) -> List[Object]:
        """Objects the operator works on."""


class ObjectsSourceCollection(ObjectsSource):
    @staticmethod
    def _get_objects(context: Context) -> List[Object]:
        collection = _get_collection_from_context(context)
        operator = _get_collection_export_operator_from_context(context)
        if collection is None or operator is None:
            return []
        return list(map(lambda x: x.obj, filter(lambda x: x.obj.type == 'MESH', dfs_collection_objects(collection))))


class ObjectsSourceScene(ObjectsSource):
    @staticmethod
    def _get_objects(context: Context) -> List[Object]:
        if context.selected_objects is None:
            return []
        return list(map(lambda x: x.obj, filter(lambda x: x.obj.type == 'MESH', dfs_objects_recursive(context.selected_objects))))


class MaterialsSource(ObjectsSource):
    @classmethod
    def _get_materials(cls, context: Context) -> List[Material]:
        return get_unique_materials(context.evaluated_depsgraph_get(), cls._get_objects(context))


class AseExportSource:
    """Mixin interface: subclasses implement _get_props."""

    @staticmethod
    def _get_props(context) -> AseExportMixin | None:
        pass


class AseExportSourceCollection(AseExportSource):
    @staticmethod
    def _get_props(context: Context) -> AseExportMixin | None:
        return _get_collection_export_operator_from_context(context)


class AseExportSourceScene(AseExportSource):
    @staticmethod
    def _get_props(context: Context) -> AseExportMixin | None:
        return context.scene.postal2.ase_export


# --- Material mapping list operators ---------------------------------------------------

class MaterialMappingAddOperator(Operator, AseExportSource):
    bl_label = 'Add'
    bl_description = 'Add a material mapping to the list'

    def execute(self, context: Context):
        props = self._get_props(context)

        if props is None:
            return {'CANCELLED'}

        material_mapping = props.material_mapping.add()
        material_mapping.key = 'Material'
        props.material_mapping_index = len(props.material_mapping) - 1

        return {'FINISHED'}


class POSTAL2_OT_ase_collection_material_mapping_add(MaterialMappingAddOperator, AseExportSourceCollection, ObjectsSourceCollection, MaterialsSource):
    bl_idname = 'postal2.ase_collection_material_mapping_add'


class POSTAL2_OT_ase_scene_material_mapping_add(MaterialMappingAddOperator, AseExportSourceScene, ObjectsSourceScene, MaterialsSource):
    bl_idname = 'postal2.ase_scene_material_mapping_add'


class MaterialMappingRemoveOperator(Operator, AseExportSource):
    bl_label = 'Remove'
    bl_description = 'Remove the selected material mapping from the list'

    @classmethod
    def poll(cls, context: Context):
        props = cls._get_props(context)
        if props is None:
            return False
        return 0 <= props.material_mapping_index < len(props.material_mapping)

    def execute(self, context: Context):
        props = self._get_props(context)

        if props is None:
            return {'CANCELLED'}

        props.material_mapping.remove(props.material_mapping_index)
        props.material_mapping_index -= 1

        return {'FINISHED'}


class POSTAL2_OT_ase_collection_material_mapping_remove(MaterialMappingRemoveOperator, AseExportSourceCollection, ObjectsSourceCollection, MaterialsSource):
    bl_idname = 'postal2.ase_collection_material_mapping_remove'


class POSTAL2_OT_ase_scene_material_mapping_remove(MaterialMappingRemoveOperator, AseExportSourceScene, ObjectsSourceScene, MaterialsSource):
    bl_idname = 'postal2.ase_scene_material_mapping_remove'


class MaterialMappingMoveUpOperator(Operator, AseExportSource):
    bl_label = 'Move Up'
    bl_description = 'Move the selected material mapping up one slot'

    @classmethod
    def poll(cls, context: Context):
        props = cls._get_props(context)
        if props is None:
            return False
        return props.material_mapping_index > 0

    def execute(self, context: Context):
        props = self._get_props(context)

        if props is None:
            return {'CANCELLED'}

        props.material_mapping.move(props.material_mapping_index, props.material_mapping_index - 1)
        props.material_mapping_index -= 1

        return {'FINISHED'}


class POSTAL2_OT_ase_collection_material_mapping_move_up(AseExportSourceCollection, MaterialMappingMoveUpOperator):
    bl_idname = 'postal2.ase_collection_material_mapping_move_up'


class POSTAL2_OT_ase_scene_material_mapping_move_up(AseExportSourceScene, MaterialMappingMoveUpOperator):
    bl_idname = 'postal2.ase_scene_material_mapping_move_up'


class MaterialMappingMoveDownOperator(Operator, AseExportSource):
    bl_label = 'Move Down'
    bl_description = 'Move the selected material mapping down one slot'

    @classmethod
    def poll(cls, context: Context):
        props = cls._get_props(context)
        if props is None:
            return False
        return props.material_mapping_index < len(props.material_mapping) - 1

    def execute(self, context: Context):
        props = self._get_props(context)

        if props is None:
            return {'CANCELLED'}

        props.material_mapping.move(props.material_mapping_index, props.material_mapping_index + 1)
        props.material_mapping_index += 1

        return {'FINISHED'}


class POSTAL2_OT_ase_collection_material_mapping_move_down(AseExportSourceCollection, MaterialMappingMoveDownOperator):
    bl_idname = 'postal2.ase_collection_material_mapping_move_down'


class POSTAL2_OT_ase_scene_material_mapping_move_down(AseExportSourceScene, MaterialMappingMoveDownOperator):
    bl_idname = 'postal2.ase_scene_material_mapping_move_down'


def _material_mapping_populate(props: MaterialMappingMixin, materials: Iterable[Material]):
    props.material_mapping.clear()
    for material in materials:
        m = props.material_mapping.add()
        m.key = material.name
        m.value = material.name


class MaterialMappingPopulateOperator(AseExportSource, MaterialsSource, Operator):
    bl_label = 'Populate Material Mapping'
    bl_description = 'Populate the material mapping with the materials used by the relevant objects'

    def execute(self, context):
        props = self._get_props(context)
        if props is None:
            return {'CANCELLED'}
        materials = self._get_materials(context)
        _material_mapping_populate(props, materials)
        return {'FINISHED'}


class POSTAL2_OT_ase_collection_material_mapping_populate(MaterialMappingPopulateOperator, AseExportSourceCollection, ObjectsSourceCollection, MaterialsSource):
    bl_idname = 'postal2.ase_collection_material_mapping_populate'


class POSTAL2_OT_ase_scene_material_mapping_populate(MaterialMappingPopulateOperator, AseExportSourceScene, ObjectsSourceScene, MaterialsSource):
    bl_idname = 'postal2.ase_scene_material_mapping_populate'


# --- Vertex colour attribute list operators ----------------------------------------------

def _vertex_color_attributes_populate(props: VertexColorMixin, mesh_objects: Iterable[Object]):
    props.vertex_color_attributes.clear()
    for name in get_vertex_color_attributes_from_objects(mesh_objects):
        x = props.vertex_color_attributes.add()
        x.name = name


class VertexColorAttributesPopulateOperator(Operator, ObjectsSource, VertexColorMixin, AseExportSource):
    bl_label = 'Populate Vertex Colors'
    bl_description = 'Populate the vertex colors list with those used by the relevant objects'

    def execute(self, context: Context):
        objects = self._get_objects(context)
        props = self._get_props(context)
        if props is None:
            return {'CANCELLED'}
        _vertex_color_attributes_populate(props, objects)
        return {'FINISHED'}


class POSTAL2_OT_ase_scene_vertex_color_attributes_populate(VertexColorAttributesPopulateOperator, ObjectsSourceScene, AseExportSourceScene):
    bl_idname = 'postal2.ase_scene_vertex_color_attributes_populate'


class POSTAL2_OT_ase_collection_vertex_color_attributes_populate(VertexColorAttributesPopulateOperator, ObjectsSourceCollection, AseExportSourceCollection):
    bl_idname = 'postal2.ase_collection_vertex_color_attributes_populate'


# --- Export ----------------------------------------------------------------------------

def _apply_material_mapping(materials: list[Material], material_mapping_mixin: MaterialMappingMixin):
    # Sort the materials based on the order in the material order list, keeping in mind that the material order list
    # may not contain all the materials used by the objects in the collection.
    # Position in the list (a dict keeps insertion order; a set did not, so the order changed between runs).
    material_names_map = {}
    for item in material_mapping_mixin.material_mapping:
        material_names_map.setdefault(item.key, len(material_names_map))

    # Split the list of materials into two lists: one for materials that appear in the material order list, and one
    # for materials that do not. Then append the two lists together, with the ordered materials first.
    ordered_materials = []
    unordered_materials = []
    for material in materials:
        if material is not None and material.name in material_names_map:
            ordered_materials.append(material)
        else:
            unordered_materials.append(material)

    ordered_materials.sort(key=lambda x: material_names_map[x.name])
    return ordered_materials + unordered_materials


def _check_result(ase, objects) -> CheckResult:
    """The build's findings as a CheckResult, remembered for the sidebar panel."""
    result = CheckResult(list(ase.errors), list(ase.warnings), list(ase.notes), [x.name for x in objects])
    validation.last_check = result
    return result


def _report_build_notes(operator: Operator, ase):
    for warning in ase.warnings:
        operator.report({'WARNING'}, warning)
    for note in ase.notes:
        operator.report({'INFO'}, note)
    if ase.smoothing_stored_objects:
        operator.report({'INFO'}, f'Exact smoothing kept from import on {ase.smoothing_stored_objects} object(s)')


def _blocked(operator: Operator, ase, objects) -> bool:
    """Errors block the export: report them all and write nothing."""
    _check_result(ase, objects)
    if not ase.errors:
        return False
    for error in ase.errors:
        operator.report({'ERROR'}, error)
    operator.report({'ERROR'}, f'Export cancelled: {len(ase.errors)} problem(s) PostEd would not handle '
                               f'(listed in the sidebar: POSTAL 2 > PostEd Check)')
    return True


def _options_build(options: ASEBuildOptions, props: AseExportMixin, mesh_objects: Iterable[Object]):
    options.object_eval_state = props.object_eval_state
    options.should_export_vertex_colors = props.should_export_vertex_colors
    options.vertex_color_mode = props.vertex_color_mode
    options.has_vertex_colors = len(get_vertex_color_attributes_from_objects(mesh_objects)) > 0
    options.vertex_color_attribute = props.vertex_color_attribute
    options.should_invert_normals = props.should_invert_normals
    options.scct_versus_mcdcx_flip = props.scct_versus_mcdcx_flip
    options.smoothing_source = props.smoothing_source

    transform_source = resolve_transform_settings(props, bpy.context.scene)
    options.scale = transform_source.scale
    options.forward_axis = transform_source.forward_axis
    options.up_axis = transform_source.up_axis

    options.materials = get_unique_materials(bpy.context.evaluated_depsgraph_get(), mesh_objects)
    if props.material_mode == 'MANUAL':
        options.materials = _apply_material_mapping(options.materials, props)
        options.material_mapping = {x.key: x.value for x in props.material_mapping}


class POSTAL2_OT_ase_export(Operator, ExportHelper):
    bl_idname = 'postal2.ase_export'
    bl_label = 'Export ASE'
    bl_description = 'Export selected objects to ASE'
    filename_ext = '.ase'
    filter_glob: StringProperty(default="*.ase", options={'HIDDEN'}, maxlen=255)

    @classmethod
    def poll(cls, context):
        if not context.selected_objects or not any(x.type == 'MESH' or (x.type == 'EMPTY' and x.instance_collection is not None) for x in context.selected_objects):
            cls.poll_message_set('At least one mesh or instanced collection must be selected')
            return False
        return True

    def draw(self, context):
        layout = self.layout
        assert layout is not None
        pg = cast(AseExportMixin, context.scene.postal2.ase_export)

        draw_materials_panel(layout, pg,
                             POSTAL2_OT_ase_scene_material_mapping_populate.bl_idname,
                             POSTAL2_OT_ase_scene_material_mapping_add.bl_idname,
                             POSTAL2_OT_ase_scene_material_mapping_remove.bl_idname,
                             POSTAL2_OT_ase_scene_material_mapping_move_up.bl_idname,
                             POSTAL2_OT_ase_scene_material_mapping_move_down.bl_idname,
                             )
        draw_transform_panel(layout, pg)
        draw_vertex_colors_panel(layout, pg, POSTAL2_OT_ase_scene_vertex_color_attributes_populate.bl_idname)
        draw_advanced_panel(layout, pg)

    def invoke(self, context: Context, event: Event):
        pg = cast(AseExportMixin, context.scene.postal2.ase_export)

        # Populate the material mapping list and vertex color attributes.
        materials = _get_unique_materials_from_selected_objects(context)
        _material_mapping_populate(pg, materials)

        mesh_objects = _get_selected_mesh_objects(context)
        _vertex_color_attributes_populate(pg, mesh_objects)

        if context.active_object is not None:
            self.filepath = f'{context.active_object.name}.ase'

        context.window_manager.fileselect_add(self)

        return {'RUNNING_MODAL'}

    def execute(self, context):
        pg = cast(AseExportMixin, context.scene.postal2.ase_export)

        objects, collision_children = _export_selection(context, pg)
        mesh_objects = [x.obj for x in dfs_objects_recursive(objects) if x.obj.type == 'MESH']
        options = ASEBuildOptions()
        _options_build(options, pg, mesh_objects)

        try:
            ase = build_ase(context, options, dfs_objects_recursive(objects))
            _note_collision_children(ase, collision_children)
            if _blocked(self, ase, objects):
                return {'CANCELLED'}

            # Calculate some statistics about the ASE file to display in the console.
            object_count = len(ase.geometry_objects)
            material_count = len(ase.materials)
            face_count = sum(len(x.faces) for x in ase.geometry_objects)
            vertex_count = sum(len(x.vertices) for x in ase.geometry_objects)

            write_ase(self.filepath, ase)
            _report_build_notes(self, ase)
            self.report({'INFO'}, f'ASE exported successfully ({object_count} objects, {material_count} materials, {face_count} faces, {vertex_count} vertices)')
            return {'FINISHED'}
        except (ASEBuildError, ASEWriteError) as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}


class POSTAL2_OT_ase_export_collection(Operator, ExportHelper, AseExportMixin):
    bl_idname = 'postal2.ase_export_collection'
    bl_label = 'Export collection to ASE'
    bl_description = 'Export collection to ASE'
    filename_ext = '.ase'
    filter_glob: StringProperty(default="*.ase", options={'HIDDEN'}, maxlen=255)
    collection: StringProperty()
    export_space: EnumProperty(name='Export Space', items=EXPORT_SPACE_ITEMS, default='INSTANCE')

    def draw(self, context):
        layout = self.layout
        assert layout is not None

        draw_materials_panel(layout, self,
                             POSTAL2_OT_ase_collection_material_mapping_populate.bl_idname,
                             POSTAL2_OT_ase_collection_material_mapping_add.bl_idname,
                             POSTAL2_OT_ase_collection_material_mapping_remove.bl_idname,
                             POSTAL2_OT_ase_collection_material_mapping_move_up.bl_idname,
                             POSTAL2_OT_ase_collection_material_mapping_move_down.bl_idname,
                             )
        draw_transform_panel(layout, self)
        draw_vertex_colors_panel(layout, self, POSTAL2_OT_ase_collection_vertex_color_attributes_populate.bl_idname)
        draw_advanced_panel(layout, self)

    def execute(self, context):
        collection = bpy.data.collections.get(self.collection)

        if collection is None:
            return {'CANCELLED'}

        dfs_objects = list(filter(lambda x: x.obj.type == 'MESH', dfs_collection_objects(collection)))
        # Collision children of the collection's own objects that live outside the collection.
        in_collection = {x.obj for x in dfs_objects}
        collision_children = [child for child in _collision_children([x.obj for x in dfs_objects if not x.instance_objects], self)
                              if child not in in_collection]
        dfs_objects += [DfsObject(child, [], child.matrix_world) for child in collision_children]

        # Get all the materials used by the objects in the collection.
        mesh_objects = [x.obj for x in dfs_objects]

        options = ASEBuildOptions()
        _options_build(options, self, mesh_objects)

        # Only the collection exporter has the export_space option.
        match self.export_space:
            case 'WORLD':
                options.transform = Matrix.Identity(4)
            case 'INSTANCE':
                options.transform = Matrix.Translation(-Vector(collection.instance_offset))

        try:
            ase = build_ase(context, options, dfs_objects)
        except ASEBuildError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        _note_collision_children(ase, collision_children)
        if _blocked(self, ase, mesh_objects):
            return {'CANCELLED'}

        try:
            write_ase(self.filepath, ase)
        except ASEWriteError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        except PermissionError as e:
            self.report({'ERROR'}, 'POSTAL 2 ASE export: ' + str(e))
            return {'CANCELLED'}

        _report_build_notes(self, ase)
        return {'FINISHED'}


class POSTAL2_OT_ase_check(Operator):
    bl_idname = 'postal2.ase_check'
    bl_label = 'Check for PostEd'
    bl_description = ('Check the selected objects for problems PostEd would have with the exported ASE, using the '
                      'scene export settings. Writes no file. Errors would block the export')
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        selected = [x for x in (context.selected_objects or []) if not is_preview(x)]
        if not any(x.type == 'MESH' or (x.type == 'EMPTY' and x.instance_collection is not None) for x in selected):
            cls.poll_message_set('Select the meshes to check')
            return False
        return True

    def execute(self, context):
        pg = cast(AseExportMixin, context.scene.postal2.ase_export)
        selected, collision_children = _export_selection(context, pg)
        options = ASEBuildOptions()
        _options_build(options, pg, [x.obj for x in dfs_objects_recursive(selected) if x.obj.type == 'MESH'])
        try:
            ase = build_ase(context, options, dfs_objects_recursive(selected))
            _note_collision_children(ase, collision_children)
            result = _check_result(ase, selected)
        except ASEBuildError as e:
            result = CheckResult(errors=[str(e)], objects=[x.name for x in selected])
            validation.last_check = result
        # Errors are reported as warnings here: a check that finds problems has still done its job.
        for text in result.errors:
            self.report({'WARNING'}, f'Error: {text}')
        for text in result.warnings:
            self.report({'WARNING'}, text)
        self.report({'INFO'}, result.summary())
        return {'FINISHED'}

    def invoke(self, context, event):
        self.execute(context)
        result = validation.last_check

        def draw(menu, _context):
            draw_check_result(menu.layout, result, 80)

        icon = 'CANCEL' if result.errors else ('ERROR' if result.warnings else 'CHECKMARK')
        context.window_manager.popup_menu(draw, title=result.summary(), icon=icon)
        return {'FINISHED'}


class POSTAL2_OT_game_shading_preview(Operator):
    bl_idname = 'postal2.game_shading_preview'
    bl_label = 'Preview Game Shading'
    bl_description = ('Show how POSTAL 2 will shade the selected objects once exported: preview copies get the normals '
                      'the game builds from the exported smoothing groups, using the scene export settings. Running it '
                      'again refreshes the preview')
    bl_options = {'REGISTER', 'UNDO'}

    hide_originals: BoolProperty(name='Hide Originals', default=True,
                                 description='Hide the previewed objects while the preview is shown')
    deviation_colors: BoolProperty(name='Deviation Colors', default=True,
                                   description='Add a color attribute showing how far each corner normal is from '
                                               "Blender's own: green = the same, red = Deviation Range or more "
                                               '(Viewport Shading > Color > Attribute)')
    deviation_range: FloatProperty(name='Deviation Range', subtype='ANGLE', default=math.radians(15.0),
                                   min=math.radians(1.0), max=math.radians(90.0),
                                   description='Difference shown as full red')

    @classmethod
    def poll(cls, context):
        selected = [x for x in (context.selected_objects or []) if not is_preview(x)]
        if not selected and not preview_objects():
            cls.poll_message_set('Select the meshes to preview')
            return False
        return True

    def execute(self, context):
        # Refresh: remove an earlier preview first; that also shows and reselects its originals.
        clear_preview(context)
        selected = [x for x in (context.selected_objects or []) if not is_preview(x)]
        if not any(x.type == 'MESH' or (x.type == 'EMPTY' and x.instance_collection is not None) for x in selected):
            self.report({'ERROR'}, 'Select at least one mesh or instanced collection to preview')
            return {'CANCELLED'}
        pg = cast(AseExportMixin, context.scene.postal2.ase_export)
        options = ASEBuildOptions()
        _options_build(options, pg, [x for x in selected if x.type == 'MESH'])
        try:
            result = build_preview(context, options, dfs_objects_recursive(selected), self.hide_originals,
                                   self.deviation_colors, self.deviation_range)
        except (ASEBuildError, PreviewError) as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        for warning in result.warnings:
            self.report({'WARNING'}, warning)
        self.report({'INFO'}, result.summary())
        return {'FINISHED'}


class POSTAL2_OT_game_shading_preview_clear(Operator):
    bl_idname = 'postal2.game_shading_preview_clear'
    bl_label = 'Clear Game Shading Preview'
    bl_description = 'Remove the Game Shading Preview and show the original objects again'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        if not preview_objects():
            cls.poll_message_set('No Game Shading Preview to clear')
            return False
        return True

    def execute(self, context):
        removed = clear_preview(context)
        self.report({'INFO'}, f'Removed {removed} preview object(s)')
        return {'FINISHED'}


classes = (
    POSTAL2_OT_ase_export,
    POSTAL2_OT_ase_export_collection,

    POSTAL2_OT_ase_scene_material_mapping_add,
    POSTAL2_OT_ase_scene_material_mapping_remove,
    POSTAL2_OT_ase_scene_material_mapping_move_down,
    POSTAL2_OT_ase_scene_material_mapping_move_up,
    POSTAL2_OT_ase_scene_material_mapping_populate,

    POSTAL2_OT_ase_collection_material_mapping_add,
    POSTAL2_OT_ase_collection_material_mapping_remove,
    POSTAL2_OT_ase_collection_material_mapping_move_down,
    POSTAL2_OT_ase_collection_material_mapping_move_up,
    POSTAL2_OT_ase_collection_material_mapping_populate,

    POSTAL2_OT_ase_scene_vertex_color_attributes_populate,
    POSTAL2_OT_ase_collection_vertex_color_attributes_populate,

    POSTAL2_OT_ase_check,
    POSTAL2_OT_game_shading_preview,
    POSTAL2_OT_game_shading_preview_clear,
)
