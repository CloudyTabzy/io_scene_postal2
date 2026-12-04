# POSTAL 2 Import-Export (`io_scene_postal2`)

Blender extension for getting assets in and out of **POSTAL 2** (Unreal Engine 2, engine version 5100). It targets what PostEd and the game actually support rather than generic UE1/UE2 behaviour.

| | |
|---|---|
| Blender | 5.2 LTS (the only version tested) |
| Import | Static meshes straight from POSTAL 2 packages: `File > Import > POSTAL 2 Static Meshes (.usx)` or drag and drop. Smoothing groups, up to 8 UV channels, vertex colors, material slots and `MCDCX_` collision hulls |
| Export | ASE static meshes for PostEd: `File > Export > POSTAL 2 Static Mesh (.ase)`, plus a per-collection exporter |
| License | GPL-3.0-or-later (see `LICENSE`) |

## Credits

Forked from [DarklightGames/io_scene_ase](https://github.com/DarklightGames/io_scene_ase) v2.3.2 by Colin Basnett (GPL-3.0-or-later). The first commit of this repository is that release, unmodified.

## Layout

```
__init__.py            entry point: register/unregister, Reload Scripts support
blender_manifest.toml  extension manifest
settings.py            Scene.postal2 root settings + Scene Properties panel
core/                  format-independent helpers
  transform.py         axes, coordinate conversion, transform settings
  traversal.py         depth-first object / collection-instance traversal
  materials.py         material helpers
formats/               one subpackage per file format
  ue2/                 plain-data package readers (no Blender): package container, StaticMesh
  usx/                 .usx importer: importer (package data to Blender), properties, operators, menus
  ase/                 model -> builder (Blender to model) -> writer (model to text),
                       plus properties, operators, ui, menus
tests/                 background-Blender tests (excluded from builds)
```

Scene data lives under `scene.postal2.*`, operators under `bpy.ops.postal2.*`, and classes use the `POSTAL2_` prefix.

## Development

Run the tests (Blender 5.2, from the repo root):

```
blender -b --factory-startup --python-exit-code 1 --python tests/smoke_test.py
blender -b --factory-startup --python-exit-code 1 --python tests/export_regression.py
blender -b --factory-startup --python-exit-code 1 --python tests/import_test.py [-- --packages DIR]
```

- `smoke_test.py`: register/unregister cycles, Reload Scripts, and all UI draw paths.
- `import_test.py`: imports a synthetic package written by `tests/usx_fixture.py` with every option, then round-trips it through the ASE exporter. With `--packages DIR` (or `POSTAL2_PACKAGES`), it also imports every `.usx` in a folder of your own game files and checks winding, collision hulls and round-trip positions. Game files never belong in this repository.
- `export_regression.py`: exports nine fixed scenes and compares them **byte-for-byte** with `tests/golden/`. After an *intentional* output change, regenerate with `... export_regression.py -- --update` and review the diff before committing.

Build an installable zip:

```
blender --command extension build --source-dir . --output-dir <out>
```
