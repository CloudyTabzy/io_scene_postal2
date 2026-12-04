"""Format-independent building blocks: transforms, object traversal, material helpers."""

import bpy

from . import transform

register, unregister = bpy.utils.register_classes_factory(transform.classes)
