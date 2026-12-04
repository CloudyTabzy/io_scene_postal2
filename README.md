# POSTAL 2 Import-Export (`io_scene_postal2`)

Blender extension for getting assets in and out of **POSTAL 2** (Unreal Engine 2, engine version 5100). It targets what PostEd and the game actually support rather than generic UE1/UE2 behaviour.

| | |
|---|---|
| Blender | 5.2 LTS (the only version tested) |
| Import | Static meshes straight from POSTAL 2 packages: `File > Import > POSTAL 2 Static Meshes (.usx)` or drag and drop. Smoothing groups, up to 8 UV channels, vertex colors, material slots and `MCDCX_` collision hulls |
| Export | ASE static meshes for PostEd: `File > Export > POSTAL 2 Static Mesh (.ase)`, plus a per-collection exporter. Smoothing groups are built so the game shades the mesh like Blender does (see below), and meshes imported from packages keep their original smoothing exactly |
| License | GPL-3.0-or-later (see `LICENSE`) |

## Smoothing on Export

PostEd ignores normals in the ASE file. The game rebuilds them from each face's smoothing groups: a corner is averaged with every triangle of the mesh that touches it **at the same position** (within 0.008 units) and shares a smoothing group, whether or not the two are connected by an edge. Blender smooths across smooth edges only. The exporter bridges the two:

- **Auto** (default): meshes imported with this add-on carry their original smoothing masks (face attribute `postal2_smoothing`). While those masks still match the mesh's sharp edges and flat faces, they are written unchanged, so an import/export round trip is exact. Otherwise it falls back to Sharp Edges.
- **Sharp Edges**: groups are computed from sharp edges and flat faces. Smooth regions that touch anywhere (even at one vertex, or in another exported object) get different groups. A crease that ends inside a smooth surface gives the faces along it two groups, so it stays sharp. When more than 32 groups would meet at one point, the regions whose surfaces face the most similar way share a group, and the operator warns.

Several groups on one face are written as a quoted list (`*MESH_SMOOTHING "1,5"`), the only form in which PostEd keeps more than the first group. A face without groups gets an empty value. Known limits: at the tip of a crease, one face cannot be both smooth and sharp toward the same neighbour. Custom normals are ignored by PostEd (the exporter warns). The game also averages face normals without Blender's angle weighting.

## Changes

See `CHANGELOG.md`. Versions follow [Semantic Versioning](https://semver.org/).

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
blender -b --factory-startup --python-exit-code 1 --python tests/smoothing_test.py
blender -b --factory-startup --python-exit-code 1 --python tests/export_regression.py
blender -b --factory-startup --python-exit-code 1 --python tests/import_test.py [-- --packages DIR]
```

- `smoke_test.py`: register/unregister cycles, Reload Scripts, and all UI draw paths.
- `smoothing_test.py`: smoothing-group assignment on hand-built cases (vertex contacts, objects within the tolerance, more than 32 regions at a point, creases, stored masks, ASE values), and against Blender's own shading on real meshes: nothing Blender shows sharp may be smoothed in game, and smoothing may only be lost where one mask per face cannot express it.
- `import_test.py`: imports a synthetic package written by `tests/usx_fixture.py` with every option, then round-trips it through the ASE exporter. With `--packages DIR` (or `POSTAL2_PACKAGES`), it also imports every `.usx` in a folder of your own game files and checks winding, collision hulls, round-trip positions, and that the smoothing masks of sampled meshes survive import and export bit for bit. Game files never belong in this repository.
- `export_regression.py`: exports nine fixed scenes and compares them **byte-for-byte** with `tests/golden/`. After an *intentional* output change, regenerate with `... export_regression.py -- --update` and review the diff before committing.

Build an installable zip:

```
blender --command extension build --source-dir . --output-dir <out>
```
