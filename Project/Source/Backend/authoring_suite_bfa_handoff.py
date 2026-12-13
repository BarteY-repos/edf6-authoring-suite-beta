"""Explicit companion .blend handoff; run with Bforartists --python.

Publishes only the selected asset mesh when the author presses the button.
No IPC, map ownership, runtime serialization, or automatic export.
"""
from __future__ import annotations

import argparse
import hashlib
import math
import os
from pathlib import Path
import sys
import tempfile

# Bforartists --python does not promise to prepend this helper's directory to
# sys.path. Reuse the existing Map Source ownership check, including NTFS
# junction ancestors, before resolving a path that will later be overwritten.
BACKEND = Path(__file__).resolve().parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
from authoring_suite_map_source_inputs_k50 import _has_symlink_component


def parse_handoff(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--blend", type=Path, required=True)
    args = parser.parse_args(argv)
    # Do not canonicalize first: resolving erases the evidence of an aliased
    # parent. The Map build itself already refuses such source inputs (K50).
    declared_source = args.source if args.source.is_absolute() else Path.cwd() / args.source
    declared_blend = args.blend if args.blend.is_absolute() else Path.cwd() / args.blend
    if _has_symlink_component(declared_source) or _has_symlink_component(declared_blend):
        raise ValueError("Bforartists handoff refuses a symlink/junction source or companion path.")
    source, blend = declared_source.resolve(), declared_blend.resolve()
    if blend.suffix.lower() != ".blend" or not blend.is_file():
        raise ValueError("Choose an existing companion .blend file explicitly.")
    if source.suffix.lower() not in {".obj", ".fbx"} or not source.is_file():
        raise ValueError("Choose the existing OBJ/FBX source destination explicitly.")
    return source, blend


def _source_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _require_current_source(source: Path, pinned_source_sha: str) -> None:
    if _has_symlink_component(source):
        raise ValueError("Bforartists publish refuses a symlink/junction source destination.")
    if not source.is_file():
        raise ValueError("The original OBJ/FBX source is missing; reopen the handoff from Godot.")
    if _source_sha256(source) != pinned_source_sha:
        raise ValueError("The OBJ/FBX source changed since Bforartists handoff; reopen/refresh before publishing to avoid overwriting another edit.")


def _write_obj(context, obj, path):
    # Match frozen Map Studio's Blender Z-up -> EDF/Godot Y-up conversion.
    evaluated = obj.evaluated_get(context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh(preserve_all_data_layers=True, depsgraph=context.evaluated_depsgraph_get())
    try:
        mesh.calc_loop_triangles()
        if not mesh.vertices or not mesh.loop_triangles:
            raise ValueError("The selected mesh has no triangles to publish.")
        lines = ["# EDF6 Authoring Suite explicit asset publish", "o EDF6_Asset"]
        world = obj.matrix_world
        if world.determinant() <= 0:
            raise ValueError("Apply mirrored/negative transforms before publishing geometry.")
        for vertex in mesh.vertices:
            q = world @ vertex.co
            xyz = (float(q.x), float(q.z), -float(q.y))
            if not all(math.isfinite(x) for x in xyz):
                raise ValueError("Mesh contains a non-finite coordinate.")
            lines.append("v %.9g %.9g %.9g" % xyz)
        uv = mesh.uv_layers.active
        faces = []
        texture_index = 0
        for triangle in mesh.loop_triangles:
            corners = []
            for loop_index, vertex_index in zip(triangle.loops, triangle.vertices):
                if uv is not None:
                    co = uv.data[loop_index].uv
                    if not all(math.isfinite(float(x)) for x in co):
                        raise ValueError("Mesh contains a non-finite UV coordinate.")
                    lines.append("vt %.9g %.9g" % (co.x, co.y))
                    texture_index += 1
                    corners.append(f"{vertex_index + 1}/{texture_index}")
                else:
                    corners.append(str(vertex_index + 1))
            faces.append("f " + " ".join(corners))
        lines.extend(faces)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    finally:
        evaluated.to_mesh_clear()


def install(source: Path, blend: Path):
    import bpy

    if not bpy.data.filepath or Path(bpy.data.filepath).resolve() != blend:
        raise ValueError("Bforartists has not opened the exact companion .blend.")
    if _has_symlink_component(source) or _has_symlink_component(blend):
        raise ValueError("Bforartists handoff refuses a symlink/junction source or companion path.")
    pinned_source_sha = _source_sha256(source)

    class EDF6_SUITE_OT_publish_geometry(bpy.types.Operator):
        bl_idname = "edf6_suite.publish_geometry_back"
        bl_label = "Publish Geometry Back"
        bl_description = "Replace the explicitly linked source with this selected asset mesh"

        def execute(self, context):
            nonlocal pinned_source_sha
            temporary = None
            try:
                if not bpy.data.filepath or Path(bpy.data.filepath).resolve() != blend:
                    raise ValueError("Return to the exact companion .blend before publishing.")
                _require_current_source(source, pinned_source_sha)
                selected = list(context.selected_objects)
                if len(selected) != 1 or selected[0].type != "MESH":
                    raise ValueError("Select exactly one asset mesh to publish.")
                if context.mode != "OBJECT":
                    raise ValueError("Switch to Object Mode before publishing.")
                handle, name = tempfile.mkstemp(prefix=".edf6-publish-", suffix=source.suffix, dir=source.parent)
                os.close(handle)
                temporary = Path(name)
                if source.suffix.lower() == ".obj":
                    _write_obj(context, selected[0], temporary)
                else:
                    result = bpy.ops.export_scene.fbx(
                        filepath=str(temporary), use_selection=True, object_types={"MESH"},
                        global_scale=1.0, apply_unit_scale=True, apply_scale_options="FBX_SCALE_UNITS",
                        use_space_transform=True, axis_forward="-Z", axis_up="Y",
                        bake_space_transform=False, use_mesh_modifiers=True,
                        mesh_smooth_type="OFF", use_tspace=True, add_leaf_bones=False,
                        bake_anim=False, path_mode="AUTO", embed_textures=False,
                    )
                    if "FINISHED" not in result:
                        raise ValueError("FBX export did not finish.")
                if temporary.stat().st_size == 0:
                    raise ValueError("Export produced an empty source file.")
                # Recheck after the (possibly slow) Blender geometry export:
                # another editor must not lose a concurrent source update.
                _require_current_source(source, pinned_source_sha)
                new_source_sha = _source_sha256(temporary)
                os.replace(temporary, source)
                pinned_source_sha = new_source_sha
                self.report({"INFO"}, "Geometry published. Refresh the asset in Authoring Suite.")
                return {"FINISHED"}
            except Exception as error:
                self.report({"ERROR"}, str(error))
                return {"CANCELLED"}
            finally:
                if temporary is not None and temporary.exists():
                    temporary.unlink()

    class EDF6_SUITE_PT_asset_handoff(bpy.types.Panel):
        bl_label = "EDF6 Authoring Suite"
        bl_idname = "EDF6_SUITE_PT_asset_handoff"
        bl_space_type = "VIEW_3D"
        bl_region_type = "UI"
        bl_category = "EDF6 Suite"

        def draw(self, context):
            self.layout.label(text="External asset geometry / UV / modifiers")
            self.layout.label(text=source.name)
            self.layout.label(text="Select one mesh, then publish explicitly.")
            self.layout.operator("edf6_suite.publish_geometry_back")

    for cls in (EDF6_SUITE_OT_publish_geometry, EDF6_SUITE_PT_asset_handoff):
        previous = getattr(bpy.types, cls.__name__, None)
        if previous is not None:
            bpy.utils.unregister_class(previous)
        bpy.utils.register_class(cls)


if __name__ == "__main__":
    if "--" not in sys.argv:
        raise SystemExit("Use -- --source exact.obj --blend exact.blend")
    install(*parse_handoff(sys.argv[sys.argv.index("--") + 1:]))
