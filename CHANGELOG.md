# Changelog

All notable changes to this extension. Versions follow [Semantic Versioning](https://semver.org/); the format follows [Keep a Changelog](https://keepachangelog.com/).

## [0.8.0] - 2026-12-05

### Added
- **Skeletal mesh import** (`File > Import > POSTAL 2 Skeletal Meshes (.ukx)`, or drag and drop): characters, animals and other skeletal meshes from animation packages.
  - Each mesh becomes an armature with a skinned mesh (vertex groups, Armature modifier, UVs, smooth shading), with textured materials like static meshes.
  - **Facing** option: *Front View (-Y)* (default) turns characters to face Blender's front, so the Front view shows their face; *As in Game (+X)* keeps the game's orientation, lined up with imported static meshes.
  - **Head** option: attaches a head mesh to the head bone the way the game attaches character heads, so it follows the animations. **Skins** and **Head Skins** replace the meshes' materials, as the game does per character.
  - **Animations** become actions (`Mesh.Sequence`, kept with a fake user), from the mesh's animation set, a chosen one, or a matching set in the same package; *Sequences* filters them. The stored keys are imported as they are, with linear interpolation.
  - Meshes saved with only their game-ready render data are rebuilt from it.
  - Damaged rotation keys found in a few game sequences are repaired, with a warning; sets that list a bone twice use its first track.
  - *Game Origin*, *Collections*, *Arrange in Row*, material naming and reuse, and the scene transform settings work as for static meshes.

### Fixed
- Two game materials with the same name from different packages no longer share one Blender material on import; the second one gets its own.
- *Material Names: Full Path* now includes the package name for materials stored inside the mesh's own package.

## [0.7.0] - 2026-12-04

### Added
- **Textures and materials on import:** imported static meshes get node materials built from the game's materials, with their textures decoded from the packages (DXT1, DXT3, DXT5, P8 with palette and masking, RGBA8, G16).
  - Shaders, Combiners, FinalBlends, TexScalers, ConstantColors, VertexColors and MaterialSwitches map to Blender nodes. Alpha clip and blend, two-sided materials and clamped textures are set up as in the game.
  - Animated modifiers show their material unanimated, Cubemaps their first face, and procedural textures (such as water) their source texture.
  - Texture packages are found inside the mesh package, next to it, and in the sibling `Textures`/`StaticMeshes`/`System`/`Animations` folders.
  - New options: *Textures* (on) and *Pack Images* (on).
  - Materials whose textures can't be found keep a preview colour, and the import warns. Re-importing fills them in later.
- **POSTAL 2 Folder** in the add-on preferences, searched for texture packages when importing meshes from elsewhere.
- **Texture package import** (`File > Import > POSTAL 2 Textures (.utx)`, the Image Editor's *Image* menu, drag and drop): textures as Blender images, with a name filter.
- **DDS texture export** (`File > Export > POSTAL 2 Texture (.dds)`, or *Image > Export as POSTAL 2 Texture* in the Image Editor).
  - Writes the DXT1/DXT3/DXT5 files PostEd imports, with a full mipmap chain built in linear light. PostEd keeps a DDS file's mipmaps as they are.
  - *Auto* picks DXT1 for opaque and cut-out images and DXT5 for smooth alpha.
  - Options: *Mipmaps*, *Power of Two* resizing, *Cut-out Threshold*, and *Selected Objects* to export every image their materials use.
  - Checks for sizes, names and alpha. Notes say which PostEd import option to tick (Masked, Alpha Texture).
  - Float images are converted to the 8-bit sRGB colours the texture needs.

## [0.6.0] - 2026-12-04

### Added
- **Include Collision Children** (export *Advanced*, on by default): `MCDCX_` collision objects parented under the exported objects are exported without being selected, as the importer creates them. Works for selection and collection exports, and is reported in a note.
- PostEd Check, mesh size: errors for more than 65,535 triangles in one material, a material starting past index 65,535, or more than 65,536 distinct vertex positions (PostEd's mesh build stores these in 16 bits). A warning when the estimated number of game vertices exceeds 65,536.
- PostEd Check: a warning when an object without materials gets the first material of the export.

### Fixed
- Object-linked material slots were ignored (the mesh's own materials were used), which could export the wrong material or fail.
- Manual material mapping exported the materials in a random order between runs. It now follows the list.
- Manual material mapping failed with an empty material slot.
- The collection exporter's active-exporter bounds check never caught an invalid index.

### Changed
- The Game Shading Preview button has a normals icon instead of one that looked like an unticked toggle.

## [0.5.0] - 2026-12-04

### Added
- **PostEd Check:** exports are checked for problems PostEd would have. Errors cancel the export and write nothing, warnings and notes are reported, and every problem is listed at once instead of stopping at the first. **Check Selection** (3D View sidebar > POSTAL 2 > PostEd Check) runs the same checks without exporting; the panel also shows the last export's results.
- Material name checks:
  - errors for names with a backslash, a double quote, or characters outside Latin-1;
  - warnings for Blender duplicate suffixes (`Brick.001`) and package paths (`Package.Name`), which PostEd can't match.
- Vertex colour checks: warnings when alpha differs from red (PostEd replaces alpha with red), when float colours are clamped, and when some objects have no colour attribute. A note explains how POSTAL 2 shows vertex colours (through VertexColor materials, by alpha = red).
- Vertex colours from vertex-domain and float colour attributes are exported (face-corner byte colours only before).

### Fixed
- **Vertex colours came out much darker in PostEd:** they were written as Blender's linear values. They are now written so PostEd stores exactly the bytes Blender shows; for example, (40, 75, 135) had become (5, 17, 61).
- Exporting objects with and without vertex colours together shifted colours onto the wrong faces, and could point PostEd past the end of the colour list. Objects without colours are now exported white.
- Empty material slots, faces using missing slots, and bad collision hulls no longer stop at the first problem: all of them are reported together.

## [0.4.0] - 2026-12-04

### Added
- **Game Shading Preview** (3D View sidebar > POSTAL 2, or `F3`): shows how the game will shade the selected meshes once exported. The mesh is built exactly as the exporter would build it (scene export settings, smoothing groups, all selected objects merged), the normals the game computes from it are rebuilt, and preview copies carrying them as custom normals temporarily replace the originals. Works with modifiers, collection instances, mirrored objects and imported meshes.
- Difference from Blender per corner: a green-to-red color attribute (adjustable *Deviation Range*), an exact value attribute, and the mean and maximum per object in the panel and the operator report.
- **Clear Preview** restores and reselects the originals. Preview objects are skipped by the exporter, with a warning.

## [0.3.1] - 2026-12-04

### Fixed
- Near the tip of a crease (a sharp edge ending inside a smooth surface), far fewer faces lose their smoothing in game: smoothing groups are now assigned per triangle, the way the game reads them, instead of per polygon. On a test model with sharp edges by angle, the triangle pairs losing smoothing dropped from 257 to 43, and every remaining one is unavoidable.
- A smooth face whose edges are all sharp keeps one group across its triangles, so a bent quad shades closer to Blender's single averaged normal.

### Added
- README section "What to Expect in Game": measured differences between Blender and in-game shading, with modeling tips.

## [0.3.0] - 2026-12-04

### Added
- Export option **Smoothing** (Advanced): *Auto* writes the smoothing masks kept by the `.usx` importer unchanged while they still match the mesh, so an import/export round trip is exact; *Sharp Edges* always computes groups from sharp edges and flat faces.
- Faces can carry several smoothing groups, written as a quoted list (`"1,5"`), the only form PostEd reads in full.
- Export warnings for custom normals (PostEd ignores them) and for places where more than 32 smoothing groups meet.

### Changed
- Smoothing groups are now assigned the way the game builds normals: by position, across edges, single vertices and separate objects. Touching smooth regions always get different groups; a crease that ends inside a smooth surface stays sharp.
- Flat-shaded faces are written without a smoothing group (empty value) instead of a group number.

### Fixed
- Unrelated smooth regions could share a group (group numbers wrapped at 32), so the game smoothed across edges that are sharp in Blender.
- Regions touching only at a vertex, or touching another exported object, were smoothed together in game.
- Flat faces next to each other could end up in the same group and be smoothed in game.

## [0.2.0] - 2026-12-04

### Added
- POSTAL 2 static mesh importer (`.usx` packages, several at once, drag and drop): original or render geometry, smoothing groups as sharp edges and flat faces, stored smoothing masks, up to 8 UV channels, vertex colors, materials, `MCDCX_` collision hulls, collections per package and group, grid layout. Uses the same transform settings as the exporter.

### Fixed
- Collision meshes with nearly flat edges (float noise) were rejected as not convex.

## [0.1.0] - 2026-12-04

First release of the fork of `io_scene_ase` 2.3.2.

### Changed
- Restructured into `core/`, `formats/` and `settings.py`; renamed for POSTAL 2 (operators `postal2.*`, scene data `scene.postal2`).
- ASE files are written as Latin-1 with LF line endings; names that cannot be encoded cancel the export.
- Updated mesh access to the Blender 5.2 API.

### Fixed
- Each export leaked a temporary mesh and object.
- A crash when reading normals of evaluated meshes.
