# POSTAL 2 Import-Export (`io_scene_postal2`)

Blender extension for getting assets in and out of **POSTAL 2** (Unreal Engine 2, engine version 5100). It targets what PostEd and the game actually support rather than generic UE1/UE2 behaviour.

| | |
|---|---|
| Blender | 5.2 LTS (the only version tested) |
| Import | Static meshes straight from POSTAL 2 packages: `File > Import > POSTAL 2 Static Meshes (.usx)` or drag and drop. Smoothing groups, up to 8 UV channels, vertex colors, `MCDCX_` collision hulls, and **textured node materials** built from the game's materials. Texture packages as images: `File > Import > POSTAL 2 Textures (.utx)`. **Characters and other skeletal meshes** with their skeleton, weights, head and animations: `File > Import > POSTAL 2 Skeletal Meshes (.ukx)` |
| Export | ASE static meshes for PostEd: `File > Export > POSTAL 2 Static Mesh (.ase)`, plus a per-collection exporter, and a **Game Shading Preview** of how the game will shade them. `MCDCX_` collision objects parented under the exported objects come along automatically (*Advanced > Include Collision Children*). Smoothing groups are built so the game shades the mesh like Blender does (see below), and meshes imported from packages keep their original smoothing exactly |
| Textures | DDS textures PostEd imports: `File > Export > POSTAL 2 Texture (.dds)`, or *Image > Export as POSTAL 2 Texture* in the Image Editor. DXT1/DXT3/DXT5 with a full mipmap chain |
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
- **Static meshes only:** character (skeletal) meshes can be imported, but this add-on doesn't export them yet.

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

## Textures and Materials on Import

With *Materials & Colors > Textures* on (the default), the importer reads the materials each mesh uses and builds Blender node materials with their textures. Textures are decoded from the packages (DXT1, DXT3, DXT5, P8, RGBA8, G16) and packed into the .blend file (*Pack Images*).

Texture packages are found the way the game finds them: in the mesh package itself (some packages carry their own textures), next to the `.usx`, and in the sibling `Textures`, `StaticMeshes`, `System` and `Animations` folders. When importing a copy from somewhere else, set the game folder under *Edit > Preferences > Add-ons > POSTAL 2 Import-Export > POSTAL 2 Folder*. Materials whose textures can't be found keep a preview colour, the import warns, and the next import fills them in.

| Game material | In Blender |
|---------------|------------|
| Texture | Image Texture (clamped textures extend instead of repeating). *bMasked*: alpha clip; *bAlphaTexture*: alpha blend |
| Shader | *Diffuse* → Base Color, *Opacity* → Alpha, *SelfIllumination* (and its mask) → Emission; *TwoSided* turns off backface culling. *OutputBlending*: Masked clips; Translucent and Brighten without *Opacity* are additive (see below); Normal blends with *Opacity*, otherwise keeps the Diffuse texture's own masking or alpha |
| Combiner | Mix and Math nodes for its colour and alpha operations (*Mask*, *InvertMask*, *Modulate2X/4X* included) |
| FinalBlend | Alpha blending; Translucent and Brighten are additive (see below); *AlphaTest* with *AlphaRef* (alpha clip); *TwoSided* |
| TexScaler, TexCoordSource | Mapping and UV Map nodes |
| ConstantColor, VertexColor | An RGB colour; the mesh's `Col` colour attribute |
| MaterialSwitch | The material it currently shows |
| TexPanner, TexRotator, TexOscillator, TexEnvMap | Their material, without the animation or environment mapping |
| Cubemap | Its first face, unprojected |
| Procedural textures (WetTexture and similar, drawn by the game at run time) | Their source texture |

Additive blending (glows, light cones) has no exact Blender equivalent: it is approximated with alpha from the colour's brightness plus emission. The game lights and blends materials with its own renderer, so treat the result as a close, editable preview. Materials you created yourself are never changed: the importer only fills in materials it made.

## Skeletal Meshes (.ukx)

`File > Import > POSTAL 2 Skeletal Meshes (.ukx)` (or drag and drop) imports characters, animals and other skeletal meshes from animation packages. Each mesh becomes an **armature** with a **skinned mesh** (vertex groups and an Armature modifier), textured like static meshes, and its animation sequences become **actions**.

- **Facing:** *Front View (-Y)* (default) turns characters to face -Y, Blender's front: press Numpad 1 and you see their face. *As in Game (+X)* keeps the orientation the game gives the mesh, so characters face +X and line up with static meshes imported from `.usx` packages.
- **Game Origin** (off): offsets the mesh by its stored origin, as the game does, so the object origin is where the actor's location would be (for characters, the middle of the collision cylinder). Off, the origin is the mesh's own, usually between the feet.
- **Head:** in the game a character's head is a separate skeletal mesh, attached to the body's head bone. Give the head mesh as `Package.Name` and it is attached the way the game does it: parented to the head bone (*Head Bone*, by default the bone whose name ends in "head"), so it follows the animations.
- **Skins / Head Skins:** the game picks a character's materials per character, not per mesh. Give material paths (`Package.Group.Name`, comma-separated per material slot) to replace the mesh's own.
- **Animations** (on): the mesh's animation set, or *Animation Set* (`Package.Name`). Without either, a set in the same package whose name matches the mesh's is used. *Sequences* filters them by name. Each sequence becomes an action named `Mesh.Sequence`, kept with a fake user; the armature stays in its rest pose. Keys are the stored keys with linear interpolation, frame 1 being the sequence start; the sequence's playback rate is stored in the action as `postal2_rate`. A whole character set (several hundred sequences) takes a few seconds.
- **Bones** point along the game's bone axis toward their children, so they follow the limbs.
- Meshes stored with only their game-ready render data (no editable base mesh) are rebuilt from that data, with the same result.

Not imported: attachment sockets, the head's facial animations, and mesh LODs.

## Texture Packages (.utx)

`File > Import > POSTAL 2 Textures (.utx)` (also in the Image Editor's *Image* menu, or drag and drop) imports the textures of a texture package as Blender images, for viewing, editing or re-exporting. *Textures* filters by name (`*` and `?` wildcards, comma-separated, matched against names and `Group.Name`).

## DDS Textures for PostEd

`File > Export > POSTAL 2 Texture (.dds)`, or *Image > Export as POSTAL 2 Texture* in the Image Editor, writes images as DDS files that PostEd's texture import accepts:

- **DXT1, DXT3 or DXT5 only.** PostEd imports no other DDS format.
  - *Auto* (default) picks DXT1 for opaque images and on/off (cut-out) alpha, DXT5 for smooth alpha.
  - DXT3 keeps 16 sharp alpha levels.
- **Mipmaps are stored in the file** (*Mipmaps*, on by default). PostEd keeps a DDS file's mipmaps as they are and never builds its own, so a file without them gives a texture that shimmers in the distance. Turn them off only for HUD and menu textures. They are averaged in linear light, and transparent pixels don't darken cut-out edges.
- **Power-of-two sizes** (256, 512, 1024, …) in both directions. PostEd refuses other sizes. *Power of Two* can scale such images to the nearest, next or previous power of two; by default they are an error.
- *Source > Selected Objects* exports every image the selected objects' materials use, each as `<image name>.dds` in the chosen folder.

When importing the file in PostEd:
- Tick **Masked** in the import dialog for cut-out textures. It can't be changed after import.
- Tick **Alpha Texture** for smooth transparency.
- PostEd names the texture after the file name, up to its first `.`, and assigns an imported mesh's materials **by name**. Name the image like the Blender material it belongs to, or the mesh won't find it.

| Check | Severity |
|-------|----------|
| Size not a power of two (with *Power of Two: Keep*), image without pixels | Error |
| Name with characters outside Latin-1, or not allowed in file names; two images that would write the same file | Error |
| Name with a `.` (PostEd would cut it) | Warning |
| DXT1 chosen for smooth alpha (it becomes a cut-out) | Warning |
| Larger than 4096 (the largest stock texture) | Warning |
| Image has alpha | Note: which import option to tick in PostEd |

Errors cancel the export and write nothing.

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
  bcn.py               DXT1/DXT3/DXT5 encoder and decoder, uncompressed texture formats (numpy)
  ue2/                 plain-data package readers (no Blender): package container, library (finds
                       packages, resolves references), StaticMesh, SkeletalMesh, MeshAnimation,
                       texture, material graphs
  usx/                 .usx importer: importer (package data to Blender), properties, operators, menus
  ukx/                 .ukx importer: skeleton (bone maths, numpy), importer (armatures, skinned
                       meshes, heads, actions), properties, operators, menus
  utx/                 Blender images and node materials from game materials; .utx import
  dds/                 DDS export: writer (mips, PostEd rules, file), images (Blender pixels),
                       operators, menus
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
blender -b --factory-startup --python-exit-code 1 --python tests/texture_test.py [-- --packages DIR]
blender -b --factory-startup --python-exit-code 1 --python tests/skeletal_test.py [-- --packages DIR]
```

- `smoke_test.py`: register/unregister cycles, Reload Scripts, and all UI draw paths.
- `smoothing_test.py`: smoothing-group assignment on hand-built cases (vertex contacts, objects within the tolerance, more than 32 regions at a point, creases, stored masks, ASE values), and against Blender's own shading on real meshes: nothing Blender shows sharp may be smoothed in game, and smoothing may only be lost where one mask per face cannot express it. Also the game-normal rebuild, and the Game Shading Preview: exact results on cubes (flat, smooth, mirrored, custom export axes, inverted normals), collection instances, clearing, and that previews are never exported.
- `import_test.py`: imports a synthetic package written by `tests/usx_fixture.py` with every option, then round-trips it through the ASE exporter. With `--packages DIR` (or `POSTAL2_PACKAGES`), it also imports every `.usx` in a folder of your own game files and checks winding, collision hulls, round-trip positions, and that the smoothing masks of sampled meshes survive import and export bit for bit. Game files never belong in this repository.
- `texture_test.py`: decoder blocks with known values, encoder invariants and quality (cut-outs exact, flat colours, both DXT5 alpha modes), DDS files checked against a model of PostEd's DDS reader for every format and size, mip filtering, and the import of a synthetic texture and mesh package written by `tests/utx_fixture.py` (every material type, packages found through folders and the preferences, reuse). Also the DDS export, compared with Blender's own DDS reader. With `--packages DIR` (or `POSTAL2_TEXTURES`), it reads and decodes every texture in a folder of your own `.utx` files.
- `skeletal_test.py`: reads and imports a synthetic animation package written by `tests/ukx_fixture.py`: an asymmetric character, the same mesh stored as render data only, a head and an animation set with a damaged key. Checks facing, that vertices on the joints sit on their bones, outward normals, weights, materials (including two materials with the same name from different packages), the head attachment, the actions, every option, and that the deformed mesh matches an independent skinning of the same keys. With `--packages DIR` (or `POSTAL2_ANIMATIONS`), it imports every skeletal mesh in a folder of your own `.ukx` files and plays every animation set against the same reference.
- `export_regression.py`: exports nine fixed scenes and compares them **byte-for-byte** with `tests/golden/`. After an *intentional* output change, regenerate with `... export_regression.py -- --update` and review the diff before committing.
  It also runs checks: collision children, object-linked material slots, manual material order, the 16-bit size limits, and vertex colours landing on exactly the bytes Blender shows (every byte value, byte and float, corner and vertex domains), objects without colours don't shift the others, and the PostEd Check reports its errors and warnings (several at once). An export with errors writes no file.

Build an installable zip:

```
blender --command extension build --source-dir . --output-dir <out>
```
