"""Material helpers shared by every format."""

from typing import Iterable, List

from bpy.types import Depsgraph, Material, Object


def get_unique_materials(depsgraph: Depsgraph, mesh_objects: Iterable[Object]) -> List[Material]:
    """Materials used by the evaluated objects' slots, in first-seen order (may contain None)."""
    materials = []
    for mesh_object in mesh_objects:
        evaluated_object = mesh_object.evaluated_get(depsgraph)
        for material_slot in evaluated_object.material_slots:
            material = material_slot.material
            if material not in materials:
                materials.append(material)
    return materials
