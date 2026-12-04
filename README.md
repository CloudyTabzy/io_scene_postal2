# POSTAL 2 Import-Export (`io_scene_postal2`)

Blender extension for getting assets in and out of **POSTAL 2** (Unreal Engine 2, engine version 5100). It targets what PostEd and the game actually support rather than generic UE1/UE2 behaviour.

| | |
|---|---|
| Blender | 5.2 LTS (the only version tested) |
| Import | Static meshes straight from POSTAL 2 packages: `File > Import > POSTAL 2 Static Meshes (.usx)` or drag and drop. Smoothing groups, up to 8 UV channels, vertex colors, material slots and `MCDCX_` collision hulls |
| Export | ASE static meshes for PostEd: `File > Export > POSTAL 2 Static Mesh (.ase)`, plus a per-collection exporter, and a **Game Shading Preview** of how the game will shade them. `MCDCX_` collision objects parented under the exported objects come along automatically (*Advanced > Include Collision Children*). Smoothing groups are built so the game shades the mesh like Blender does (see below), and meshes imported from packages keep their original smoothing exactly |
| License | GPL-3.0-or-later (see `LICENSE`) |

## Smoothing on Export

PostEd ignores normals in the ASE file. The game rebuilds them from each face's smoothing groups: a corner is averaged with every triangle of the mesh that touches it **at the same position** (within 0.008 units) and shares a smoothing group, whether or not the two are connected by an edge. Blender smooths across smooth edges only. The exporter bridges the two:

- **Auto** (default): meshes imported with this add-on carry their original smoothing masks (face attribute `postal2_smoothing`). While those masks still match the mesh's sharp edges and flat faces, they are written unchanged, so an import/export round trip is exact. Otherwise it falls back to Sharp Edges.
- **Sharp Edges**: groups are computed per triangle (as the game reads them) from sharp edges and flat faces. Smooth regions that touch anywhere (even at one vertex, or in another exported object) get different groups. A crease that ends inside a smooth surface gives the faces along it two groups, so it stays sharp. When more than 32 groups would meet at one point, the regions whose surfaces face the most similar way share a group, and the operator warns.

Several groups on one face are written as a quoted list (`*MESH_SMOOTHING "1,5"`), the only form in which PostEd keeps more than the first group. A face without groups gets an empty value.

### What to Expect in Game

Your usual workflow works: **Shade Auto Smooth** (the *Smooth by Angle* modifier, e.g. at 45°), **Shade Smooth by Angle**, marked sharp edges and flat faces. Keep *Data: Evaluated* (the default) so modifiers apply. The game smooths the same faces together as Blender does, except right at the tip of a crease: one face can't be smooth and sharp toward the same neighbour there.

The normals themselves can still differ a little. The game averages one normal per triangle with equal weight, while Blender weights by corner angle and shades a whole quad with one normal. Smoothing groups can't change that. Measured by rebuilding the game's normals from exported files (Auto Smooth 45°):

| Asset | Faces smoothed together | Normal difference vs Blender (mean / 95% of corners / max) |
|-------|-------------------------|------------------------------------------------------------|
| Hair cards, single- or double-sided | identical | 0.5° / 1.1° / 1.3° |
| Cylinder | identical | 1.3° / 2.5° / 2.5° |
| Bevelled box | identical | 3.5° / 5.4° / 5.4° |
| Subdivided organic mesh (Suzanne + Subdivision) | identical except 0.6% of corners (crease tips) | 1.8° / 5.0° / 30° |
| Low-poly organic mesh (Suzanne) | identical except 1.6% of corners (crease tips) | 4.6° / 12.9° / 40° |
| Same, with a Triangulate modifier last | identical except 2.6% of corners (crease tips) | 2.3° / 6.1° / 14° |

### Game Shading Preview

To see the game's shading before exporting, select the meshes and use **Preview Game Shading**: 3D View sidebar (`N`) > **POSTAL 2** > *Game Shading Preview*, or search for it with `F3`. It works on the scene export settings, builds the mesh exactly as the exporter would, rebuilds the normals the game will compute from it, and puts them on preview copies that temporarily replace the originals.

- **Difference from Blender:** the panel lists the mean and maximum per object. The preview also carries a color attribute: green means the same as Blender, red means *Deviation Range* (default 15°) or more. To see it, set Viewport Shading > Solid > Color to **Attribute** (the panel offers the setting). The exact value per corner is in the `postal2_shading_deviation` attribute (Spreadsheet).
- **Refresh Preview** after editing; **Clear Preview** removes the copies and shows and selects the originals again. Preview objects are never exported.
- **Imported meshes** show their real in-game shading, including smoothing at single-vertex contacts that Blender alone can't show.
- It is a measure, not the game's renderer. Only the normals are reproduced: lighting, materials and the editor's vertex welding are not.

Tips:
- **Preview with a Triangulate modifier** as the last modifier. Blender then shades the triangles the game gets, which is the biggest help on low-poly models.
- **Avoid strongly bent quads**, especially ones surrounded by sharp edges: the game shades their two triangles separately. The 40° outliers above are such quads.
- **Keep triangle sizes even around smooth vertices** on hard-surface models. A long thin bevel triangle counts as much as a big face triangle. Support loops, or sharp edges at the bevel borders, help.
- **One surface, one mesh:** parts that should shade as one surface must be one mesh with merged vertices. Separate objects and loose parts shade separately, as they do in Blender.
- **Double-sided faces** made by duplicating and flipping are fine: front and back get separate groups.
- **Custom normals** (Weighted Normal modifier, normal transfer for hair or faces) are ignored by PostEd. The exporter warns.
- **Static meshes only:** character (skeletal) meshes use a different format, which this add-on doesn't export yet.

## Vertex Colors

Paint them in Blender as usual. Face-corner or vertex colour attributes, byte or float, all work (the active attribute, or the one picked under *Vertex Colors > Explicit*). The exporter writes them so that PostEd stores **exactly the bytes Blender shows**. Objects without a colour attribute are exported white, and the other objects keep their own colours.

How POSTAL 2 uses them:
- They show only through a material that uses a **VertexColor** material. For example, a *Combiner* with *Mask* = VertexColor and *AlphaBlend_With_Mask* blends two textures, and a *Shader* with *Opacity* = VertexColor fades a texture out. The static mesh's *UseVertexColor* flag does nothing in the game.
- Those materials work from the colour's **alpha**, and PostEd **replaces alpha with the red channel**. So paint blend and opacity amounts in **red**. Alpha painted in Blender is lost (the exporter warns).

## PostEd Check

Exports are checked for things PostEd would get wrong. **Errors** cancel the export and nothing is written. **Warnings** and **notes** are reported, and the export goes ahead. To check without exporting, use 3D View sidebar (`N`) > **POSTAL 2** > *PostEd Check* > **Check Selection**. The panel also lists the results of the last export.

| Check | Severity | Why |
|-------|----------|-----|
| Material name with a backslash or a double quote | Error | PostEd keeps only the part after the last backslash; a quote breaks the line it reads |
| Material name with characters outside Latin-1 | Error | PostEd reads Latin-1 text |
| Empty material slot, or faces using a slot that doesn't exist | Error | Faces would get the wrong material |
| `MCDCX_` collision mesh not closed, or not convex | Error | Collision hulls must be closed and convex |
| More than 65,535 triangles in one material, a material starting past index 65,535 (more than 21,845 triangles in the materials before it), or more than 65,536 distinct vertex positions | Error | PostEd's mesh build stores these in 16 bits; the mesh would come out corrupted. Split it |
| About 65,536 game vertices or more (corners that differ in position, normal, UVs or colour) | Warning | Same 16-bit limit, estimated: split the mesh |
| Material name with a Blender duplicate suffix (`Brick.001`) or a package path (`Package.Name`) | Warning | PostEd matches the bare material name only, so it finds none. Rename the material, or map it under *Materials > Manual* |
| Objects without materials | Warning | Their faces get no material, or the first material of the export when other objects have materials |
| Some objects without the exported colour attribute | Warning | Exported white |
| Vertex alpha that differs from red | Warning | PostEd replaces alpha with red |
| Float colours outside 0–1 | Warning | Clamped |
| More than 32 smoothing groups meeting at one point; custom normals | Warning | See the smoothing sections above |
| Vertex colours exported | Note | How POSTAL 2 shows them (see above) |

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
                       smoothing (group assignment), game_shading (the game's normals),
                       preview (Game Shading Preview), validation (PostEd Check),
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
- `smoothing_test.py`: smoothing-group assignment on hand-built cases (vertex contacts, objects within the tolerance, more than 32 regions at a point, creases, stored masks, ASE values), and against Blender's own shading on real meshes: nothing Blender shows sharp may be smoothed in game, and smoothing may only be lost where one mask per face cannot express it. Also the game-normal rebuild, and the Game Shading Preview: exact results on cubes (flat, smooth, mirrored, custom export axes, inverted normals), collection instances, clearing, and that previews are never exported.
- `import_test.py`: imports a synthetic package written by `tests/usx_fixture.py` with every option, then round-trips it through the ASE exporter. With `--packages DIR` (or `POSTAL2_PACKAGES`), it also imports every `.usx` in a folder of your own game files and checks winding, collision hulls, round-trip positions, and that the smoothing masks of sampled meshes survive import and export bit for bit. Game files never belong in this repository.
- `export_regression.py`: exports nine fixed scenes and compares them **byte-for-byte** with `tests/golden/`. After an *intentional* output change, regenerate with `... export_regression.py -- --update` and review the diff before committing.
  It also runs checks: collision children, object-linked material slots, manual material order, the 16-bit size limits, and vertex colours landing on exactly the bytes Blender shows (every byte value, byte and float, corner and vertex domains), objects without colours don't shift the others, and the PostEd Check reports its errors and warnings (several at once). An export with errors writes no file.

Build an installable zip:

```
blender --command extension build --source-dir . --output-dir <out>
```
