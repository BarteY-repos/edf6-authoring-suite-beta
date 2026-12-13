from __future__ import annotations
import math

def blender_xyz_to_edf(v):
    """Pure-vector contract matching Blender FBX export axis_forward=-Z, axis_up=Y."""
    x,y,z=map(float,v)
    return (x,z,-y)

def degrees3(rad): return tuple(math.degrees(float(x)) for x in rad)
