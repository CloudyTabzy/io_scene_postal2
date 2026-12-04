# Changelog

All notable changes to this extension. Versions follow [Semantic Versioning](https://semver.org/); the format follows [Keep a Changelog](https://keepachangelog.com/).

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
