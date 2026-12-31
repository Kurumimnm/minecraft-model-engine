"""Turns a clean model into what an AI generator typically hands out: one skinless shell with one baked texture.

    python fuse.py in.glb out.glb [triangles] [texture size]

Needs `pip install bpy`. The parts are merged by a voxel remesh, reduced, unwrapped automatically, and the colours are
baked into a picture. Bones, clips, materials and part names are gone. This imitates the structure of such files; it is
not output of a generator.
"""
import sys

import bpy

src, dst = sys.argv[1:3]
count = int(sys.argv[3]) if len(sys.argv) > 3 else 30_000
size = int(sys.argv[4]) if len(sys.argv) > 4 else 1024

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=src)
for a in [o for o in bpy.data.objects if o.type == "ARMATURE"]:
    a.data.pose_position = "REST"
meshes = [o for o in bpy.data.objects if o.type == "MESH" and o.visible_get() and len(o.data.polygons) > 0
          and not any(c.name.startswith("glTF_not_exported") for c in o.users_collection)]
bpy.context.view_layer.update()
deps = bpy.context.evaluated_depsgraph_get()
flat = []
for o in meshes:
    m = bpy.data.meshes.new_from_object(o.evaluated_get(deps), preserve_all_data_layers=True, depsgraph=deps)
    n = bpy.data.objects.new(o.name + "_flat", m)
    n.matrix_world = o.matrix_world
    bpy.context.scene.collection.objects.link(n)
    flat.append(n)
bpy.ops.object.select_all(action="DESELECT")
for o in flat:
    o.select_set(True)
bpy.context.view_layer.objects.active = flat[0]
bpy.ops.object.join()
high = bpy.context.view_layer.objects.active
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
for o in list(bpy.data.objects):
    if o is not high:
        bpy.data.objects.remove(o)

low = high.copy()
low.data = high.data.copy()
low.name = "geometry_0"
bpy.context.scene.collection.objects.link(low)
bpy.ops.object.select_all(action="DESELECT")
low.select_set(True)
bpy.context.view_layer.objects.active = low
longest = max(low.dimensions)
for kind, values in (("SOLIDIFY", {"thickness": longest / 220, "offset": 0}),
                     ("REMESH", {"mode": "VOXEL", "voxel_size": longest / 300}),):
    x = low.modifiers.new(kind, kind)
    for k, v in values.items():
        setattr(x, k, v)
    bpy.ops.object.modifier_apply(modifier=x.name)
x = low.modifiers.new("d", "DECIMATE")
x.ratio = min(1.0, count / (2 * len(low.data.polygons)))
bpy.ops.object.modifier_apply(modifier=x.name)
low.data.materials.clear()
while low.data.uv_layers:
    low.data.uv_layers.remove(low.data.uv_layers[0])
low.data.uv_layers.new(name="UVMap")
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.uv.smart_project(island_margin=0.003)
bpy.ops.object.mode_set(mode="OBJECT")

mat = bpy.data.materials.new("material_0")
mat.use_nodes = True
img = bpy.data.images.new("base", size, size)
node = mat.node_tree.nodes.new("ShaderNodeTexImage")
node.image = img
mat.node_tree.nodes.active = node
low.data.materials.append(mat)
sc = bpy.context.scene
sc.render.engine = "CYCLES"
sc.cycles.samples = 1
sc.cycles.device = "CPU"
high.select_set(True)
low.select_set(True)
bpy.context.view_layer.objects.active = low
bpy.ops.object.bake(type="DIFFUSE", pass_filter={"COLOR"}, use_selected_to_active=True, cage_extrusion=longest / 60,
                    max_ray_distance=longest / 25, margin=4)
bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
mat.node_tree.links.new(node.outputs["Color"], bsdf.inputs["Base Color"])
img.pack()
bpy.data.objects.remove(high)
bpy.ops.export_scene.gltf(filepath=dst, export_format="GLB", export_animations=False)
print("triangles", len(low.data.polygons))
