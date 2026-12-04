"""Checks for what PostEd will make of an exported ASE file.

Errors block the export (the file would be broken, or would certainly import wrong); warnings and
notes are reported but the export goes ahead. The builder collects them in the ASEScene, so one
export (or a check without exporting) lists every problem at once.

No Blender dependency.
"""

import math
import re
from dataclasses import dataclass, field

# Blender's suffix for duplicated datablocks: 'Brick.001'.
_DUPLICATE_SUFFIX = re.compile(r'^(?P<base>.+)\.\d{3,}$')


def srgb_to_byte(value: float) -> int:
    """A colour channel as the byte Blender shows (sRGB), clamped to 0..255. Halves round up, as
    Blender converts float colours to bytes (Python's round() would round 42.5 down to 42)."""
    return max(0, min(255, math.floor(value * 255.0 + 0.5)))


def byte_to_ase(byte: int) -> float:
    """The *MESH_VERTCOL value PostEd turns back into exactly `byte`: it stores floor(value * 255),
    and the half-step margin survives the 4-decimal rounding of the file."""
    return (byte + 0.5) / 255.0


def check_material_name(name: str) -> tuple[list, list]:
    """(errors, warnings) for one material name as written to *BITMAP."""
    errors, warnings = [], []
    if name == '':
        warnings.append('Objects without materials: PostEd will give their faces no material')
        return errors, warnings
    try:
        name.encode('latin-1')
    except UnicodeEncodeError:
        errors.append(f'Material \'{name}\': PostEd reads names as Latin-1; this name has other characters')
    if '"' in name:
        errors.append(f'Material \'{name}\': a double quote breaks the ASE line PostEd reads')
    if '\\' in name:
        errors.append(f'Material \'{name}\': PostEd keeps only the part after the last backslash '
                      f'(\'{name.rsplit(chr(92), 1)[-1]}\'), so it would look for the wrong material')
    if errors:
        return errors, warnings
    duplicate = _DUPLICATE_SUFFIX.match(name)
    if duplicate:
        warnings.append(f'Material \'{name}\': looks like a Blender duplicate; PostEd looks for a material named '
                        f'exactly \'{name}\' and finds none. Rename it (e.g. \'{duplicate["base"]}\') or map it '
                        f'under Materials > Manual')
    elif '.' in name:
        warnings.append(f'Material \'{name}\': looks like a package path; PostEd matches only the bare material '
                        f'name (\'{name.rsplit(".", 1)[-1]}\'), so this finds none. Rename it or map it under '
                        f'Materials > Manual')
    return errors, warnings


INDEX_LIMIT = 65536     # PostEd's mesh build keeps vertex indices and section fields in 16 bits


def check_mesh_size(section_triangles: list, unique_positions: int, render_vertices: int | None) -> tuple[list, list]:
    """(errors, warnings) for the 16-bit limits of a built static mesh.

    section_triangles: triangles per material, in material order (one section each).
    unique_positions: distinct vertex positions, a lower bound for the render vertices.
    render_vertices: estimated render vertices after PostEd merges identical corners, or None when the
    corner count is already within the limit."""
    errors, warnings = [], []
    first_index = 0
    for number, triangles in enumerate(section_triangles, start=1):
        if triangles > INDEX_LIMIT - 1:
            errors.append(f'Material #{number} has {triangles:,} triangles; PostEd counts at most 65,535 per '
                          f'material. Split the mesh or the material')
        if first_index > INDEX_LIMIT - 1:
            errors.append(f'Material #{number} would start at index {first_index:,}; PostEd stores where each '
                          f'material starts in 16 bits, so the triangles of the materials before it must stay '
                          f'under 21,845. Split the mesh')
        first_index += 3 * triangles
    if unique_positions > INDEX_LIMIT:
        errors.append(f'The mesh has {unique_positions:,} distinct vertex positions; PostEd\'s vertex indices are '
                      f'16-bit (at most 65,536 vertices). Split the mesh')
    elif render_vertices is not None and render_vertices > INDEX_LIMIT:
        warnings.append(f'The mesh needs about {render_vertices:,} vertices in the game (corners differing in '
                        f'position, normal, UVs or colour), over the 16-bit limit of 65,536: it will most likely '
                        f'import corrupted. Split the mesh')
    return errors, warnings


@dataclass
class CheckResult:
    """What a check (or an export) found, for display."""
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    objects: list = field(default_factory=list)    # names of the checked objects

    @property
    def ok(self) -> bool:
        return not self.errors

    def summary(self) -> str:
        if not (self.errors or self.warnings):
            return f'PostEd check: no problems found ({len(self.objects)} object(s))'
        return (f'PostEd check: {len(self.errors)} error(s), {len(self.warnings)} warning(s) '
                f'({len(self.objects)} object(s))')


# Result of the last check, shown in the sidebar panel (not saved with the file).
last_check: CheckResult | None = None
