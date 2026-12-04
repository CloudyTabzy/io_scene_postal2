"""Smoke test: registration cycles, "Reload Scripts" behaviour, and UI draw code.

Run:
    blender -b --factory-startup --python-exit-code 1 --python tests/smoke_test.py

Background Blender has no UI, so draw() methods run against a permissive stand-in
layout. That catches broken names and attribute access, not visual layout problems.
"""

import importlib
import sys
from types import SimpleNamespace
from pathlib import Path

import bpy

sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parent.parent
PACKAGE = REPO.name  # the repo folder is the package (io_scene_postal2)
sys.path.insert(0, str(REPO.parent))


class FakeLayout:
    """Accepts any layout call; panel()/panel_prop() return (header, body) pairs."""

    def panel(self, *_args, **_kwargs):
        return FakeLayout(), FakeLayout()

    panel_prop = panel

    def __getattr__(self, _name):
        return lambda *_args, **_kwargs: FakeLayout()


class FakeOperatorSelf:
    def __init__(self, props=None):
        self.layout = FakeLayout()
        self._props = props

    def __getattr__(self, name):
        return getattr(self._props, name)


def check_registration(addon):
    for cycle in range(2):
        addon.register()
        assert hasattr(bpy.types.Scene, 'postal2'), 'Scene.postal2 missing'
        assert hasattr(bpy.ops.postal2, 'ase_export'), 'export operator missing'
        assert hasattr(bpy.types, 'POSTAL2_FH_ase'), 'ASE file handler missing'
        assert hasattr(bpy.ops.postal2, 'usx_import'), 'import operator missing'
        assert hasattr(bpy.types, 'POSTAL2_FH_usx'), 'USX file handler missing'
        assert hasattr(bpy.ops.postal2, 'game_shading_preview'), 'preview operator missing'
        assert hasattr(bpy.ops.postal2, 'game_shading_preview_clear'), 'preview clear operator missing'
        assert hasattr(bpy.types, 'POSTAL2_PT_game_shading_preview'), 'preview panel missing'
        assert hasattr(bpy.ops.postal2, 'ase_check'), 'check operator missing'
        assert hasattr(bpy.types, 'POSTAL2_PT_ase_check'), 'check panel missing'
        assert hasattr(bpy.ops.postal2, 'utx_import'), 'texture import operator missing'
        assert hasattr(bpy.types, 'POSTAL2_FH_utx'), 'UTX file handler missing'
        assert hasattr(bpy.ops.postal2, 'dds_export'), 'DDS export operator missing'
        assert hasattr(bpy.ops.postal2, 'ukx_import'), 'skeletal import operator missing'
        assert hasattr(bpy.types, 'POSTAL2_FH_ukx'), 'UKX file handler missing'
        prefs_cls = sys.modules[f'{PACKAGE}.settings'].POSTAL2_AP_preferences
        assert prefs_cls.is_registered, 'add-on preferences missing'
        addon.unregister()
        assert not hasattr(bpy.types.Scene, 'postal2'), 'Scene.postal2 not removed'
        print(f'[PASS] register/unregister cycle {cycle}')


def check_reload(addon):
    addon.register()
    before = {n: m for n, m in sys.modules.items() if n.startswith(f'{PACKAGE}.')}
    addon.unregister()
    addon = importlib.reload(addon)  # what Blender's "Reload Scripts" does
    addon.register()
    after = {n: m for n, m in sys.modules.items() if n.startswith(f'{PACKAGE}.')}
    stale = sorted(n for n in after if after[n] is before.get(n))
    assert after and not stale, f'stale submodules after reload: {stale}'
    print(f'[PASS] reload ({len(after)} submodules re-imported)')
    return addon


def check_icons():
    """The stand-in layout accepts any icon name; real Blender rejects unknown ones at draw time."""
    import re
    known = set(bpy.types.UILayout.bl_rna.functions['label'].parameters['icon'].enum_items.keys())
    used = set()
    for path in REPO.rglob('*.py'):
        if 'tests' not in path.parts:
            used |= set(re.findall(r"icon=['\"]([A-Z0-9_]+)['\"]", path.read_text(encoding='utf-8')))
    unknown = sorted(used - known)
    assert used and not unknown, f'unknown icons: {unknown}'
    print(f'[PASS] icons ({len(used)} names used, all exist)')


def check_draw(addon):
    # Addon is registered at this point (by check_reload).
    ops = sys.modules[f'{PACKAGE}.formats.ase.operators']
    settings = sys.modules[f'{PACKAGE}.settings']
    context = bpy.context
    scene_props = context.scene.postal2.ase_export

    for mode in ('AUTOMATIC', 'MANUAL'):
        for source in ('SCENE', 'CUSTOM'):
            scene_props.material_mode = mode
            scene_props.transform_source = source
            scene_props.vertex_color_mode = 'EXPLICIT'
            ops.POSTAL2_OT_ase_export.draw(FakeOperatorSelf(), context)
    print('[PASS] draw: scene export operator')

    collection_props = scene_props  # same mixin fields; export_space comes from the stand-in
    fake = FakeOperatorSelf(collection_props)
    fake.export_space = 'INSTANCE'
    ops.POSTAL2_OT_ase_export_collection.draw(fake, context)
    print('[PASS] draw: collection export operator')

    class PanelSelf:
        layout = FakeLayout()

    settings.POSTAL2_PT_scene_settings.draw(PanelSelf(), context)
    print('[PASS] draw: scene settings panel')

    usx_ops = sys.modules[f'{PACKAGE}.formats.usx.operators']
    for source in ('RAW', 'RENDER'):
        for transform_source in ('SCENE', 'CUSTOM'):
            options = SimpleNamespace(geometry_source=source, import_collision=source == 'RAW', import_textures=True,
                                      transform_source=transform_source, scale=1.0, forward_axis='X', up_axis='Z')
            usx_ops.POSTAL2_OT_usx_import.draw(FakeOperatorSelf(options), context)
    print('[PASS] draw: USX import operator')

    utx_ops = sys.modules[f'{PACKAGE}.formats.utx.operators']
    utx_ops.POSTAL2_OT_utx_import.draw(FakeOperatorSelf(), context)
    dds_ops = sys.modules[f'{PACKAGE}.formats.dds.operators']
    for source in ('IMAGE', 'SELECTED'):
        for fmt in ('AUTO', 'DXT5'):
            dds_ops.POSTAL2_OT_dds_export.draw(FakeOperatorSelf(SimpleNamespace(source=source, dxt_format=fmt)), context)
    print('[PASS] draw: UTX import and DDS export operators')

    ukx_ops = sys.modules[f'{PACKAGE}.formats.ukx.operators']
    for head in ('', 'Pkg.Head'):
        for transform_source in ('SCENE', 'CUSTOM'):
            options = SimpleNamespace(head_mesh=head, import_animations=bool(head), import_textures=not head,
                                      transform_source=transform_source, scale=1.0, forward_axis='X', up_axis='Z')
            ukx_ops.POSTAL2_OT_ukx_import.draw(FakeOperatorSelf(options), context)
    ukx_menus = sys.modules[f'{PACKAGE}.formats.ukx.menus']
    ukx_menus._menu_func_import(FakeOperatorSelf(), context)
    print('[PASS] draw: UKX import operator and menu')

    for name in ('formats.utx.menus', 'formats.dds.menus'):
        menus = sys.modules[f'{PACKAGE}.{name}']
        for func in [getattr(menus, f) for f in dir(menus) if f.startswith('_menu_func')]:
            func(FakeOperatorSelf(), SimpleNamespace(space_data=SimpleNamespace(image=None)))
    prefs_self = SimpleNamespace(layout=FakeLayout())
    settings.POSTAL2_AP_preferences.draw(prefs_self, context)
    assert settings.game_folder_paths(context) == [], 'no game folder outside an installed add-on'
    print('[PASS] draw: texture menus and add-on preferences')

    # The panel shows Solid mode's colour setting; its Attribute mode is the 'VERTEX' identifier.
    color_types = [i.identifier for i in bpy.types.View3DShading.bl_rna.properties['color_type'].enum_items]
    assert 'VERTEX' in color_types, color_types
    ase_ui = sys.modules[f'{PACKAGE}.formats.ase.ui']
    ase_ui.POSTAL2_PT_game_shading_preview.draw(PanelSelf(), context)
    cube = bpy.data.objects.get('Cube')
    assert cube is not None, 'factory scene cube missing'
    for obj in context.view_layer.objects:
        obj.select_set(obj == cube)
    assert 'FINISHED' in bpy.ops.postal2.game_shading_preview()
    ase_ui.POSTAL2_PT_game_shading_preview.draw(PanelSelf(), context)
    assert 'FINISHED' in bpy.ops.postal2.game_shading_preview_clear()
    print('[PASS] draw: game shading preview panel (with and without a preview)')

    validation = sys.modules[f'{PACKAGE}.formats.ase.validation']
    validation.last_check = None
    ase_ui.POSTAL2_PT_ase_check.draw(PanelSelf(), context)
    assert 'FINISHED' in bpy.ops.postal2.ase_check()
    assert validation.last_check is not None
    ase_ui.POSTAL2_PT_ase_check.draw(PanelSelf(), context)
    validation.last_check = validation.CheckResult(['an error ' * 12], ['a warning'], ['a note'], ['Cube'])
    ase_ui.POSTAL2_PT_ase_check.draw(PanelSelf(), context)
    print('[PASS] draw: PostEd check panel (no result, clean result, errors/warnings/notes)')
    addon.unregister()


def main():
    addon = importlib.import_module(PACKAGE)
    check_registration(addon)
    addon = check_reload(addon)
    check_icons()
    check_draw(addon)
    print('Smoke test OK')


main()
