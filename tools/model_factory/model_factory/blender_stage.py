"""Runs inside Blender. Needs bpy and nothing of this package, because Blender brings its own Python.

    blender --background --factory-startup --disable-autoexec --python blender_stage.py -- build scene.json out.blend out.glb
    blender ... -- export in.blend out.glb

`scene.json` is plain data written by generate.py: numbers, names and file names. Nothing in it is ever executed.

The engine's space (Y up, front -Z) becomes Blender's (Z up, front -Y): (x, y, z) -> (-x, z, y).
"""
import json
import math
import os
import sys

import bpy  # first: the bpy module is what makes bmesh and mathutils importable

import bmesh
from mathutils import Matrix, Vector

P = Matrix(((-1, 0, 0, 0), (0, 0, 1, 0), (0, 1, 0, 0), (0, 0, 0, 1)))
# side -> corners in half sizes, in the order of the picture corners (0,0) (0,1) (1,1) (1,0), counter-clockwise outside
SIDES = {"north": ((1, 1, -1), (1, -1, -1), (-1, -1, -1), (-1, 1, -1)), "south": ((-1, 1, 1), (-1, -1, 1), (1, -1, 1), (1, 1, 1)),
         "east": ((1, 1, 1), (1, -1, 1), (1, -1, -1), (1, 1, -1)), "west": ((-1, 1, -1), (-1, -1, -1), (-1, -1, 1), (-1, 1, 1)),
         "up": ((-1, 1, -1), (-1, 1, 1), (1, 1, 1), (1, 1, -1)), "down": ((-1, -1, 1), (-1, -1, -1), (1, -1, -1), (1, -1, 1))}


def material(rec, folder):
    m = bpy.data.materials.new(rec["name"])
    m.use_nodes = True
    nodes, links = m.node_tree.nodes, m.node_tree.links
    shader = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
    shader.inputs["Roughness"].default_value = 1.0
    shader.inputs["Metallic"].default_value = 0.0

    def picture(name, x, y):
        t = nodes.new("ShaderNodeTexImage")
        t.image = bpy.data.images.get(name) or bpy.data.images.load(os.path.join(folder, name))
        t.image.name = name
        if not t.image.packed_file:
            t.image.pack()                  # the .blend stands on its own
        t.interpolation = "Closest"
        t.location = (x, y)
        return t

    base = picture(rec["base"], -700, 300)
    links.new(base.outputs["Color"], shader.inputs["Base Color"])
    if rec["alpha"] == "translucent":
        links.new(base.outputs["Alpha"], shader.inputs["Alpha"])
    if rec.get("glow"):
        g = picture(rec["glow"], -700, -100)
        links.new(g.outputs["Color"], shader.inputs["Emission Color"])
        shader.inputs["Emission Strength"].default_value = 1.0
    m["engine_material"] = rec["material"]
    return m


def box_mesh(rec, size):
    w, h = size
    half = [v / 2 for v in rec["size"]]
    index, verts, faces, uvs = {}, [], [], []
    for side, corners in SIDES.items():
        u0, v0, u1, v1 = rec["uv"][side]
        face = []
        for c in corners:
            if c not in index:
                index[c] = len(verts)
                verts.append(P @ Vector([a * b for a, b in zip(c, half)]))
            face.append(index[c])
        faces.append(face)
        uvs += [(u / w, 1 - v / h) for u, v in ((u0, v0), (u0, v1), (u1, v1), (u1, v0))]
    me = bpy.data.meshes.new(rec["name"])
    me.from_pydata(verts, [], faces)
    layer = me.uv_layers.new(name="UVMap")
    for i, uv in enumerate(uvs):
        layer.data[i].uv = uv
    return me


def soft_mesh(rec):
    s, bm = rec["data"], bmesh.new()
    if s["type"] == "ellipsoid":
        n = 6 * s.get("detail", 2)
        bmesh.ops.create_uvsphere(bm, u_segments=2 * n, v_segments=n, radius=0.5)
        bmesh.ops.transform(bm, matrix=Matrix.Diagonal((s["size"][0], s["size"][2], s["size"][1], 1)), verts=bm.verts)
    elif s["type"] == "tube":
        path, radius, n = [P @ Vector(p) for p in s["path"]], s["radius"], s.get("sides", 12)
        loops, turn = [], None
        for i, (p, r) in enumerate(zip(path, radius)):
            a, b = path[max(i - 1, 0)], path[min(i + 1, len(path) - 1)]
            d = (b - a).normalized()
            if turn is None:
                turn = Vector((0, 0, 1)).rotation_difference(d).to_matrix()
            else:
                turn = (turn.col[2].rotation_difference(d)).to_matrix() @ turn
            if r < 1e-6:
                loops.append([bm.verts.new(p)])
            else:
                loops.append([bm.verts.new(p + turn @ Vector((math.cos(t) * r, math.sin(t) * r, 0)))
                              for t in (2 * math.pi * k / n for k in range(n))])
        for a, b in zip(loops, loops[1:]):
            for k in range(n):
                c = [a[k % len(a)], a[(k + 1) % len(a)], b[(k + 1) % len(b)], b[k % len(b)]]
                c = [v for i, v in enumerate(c) if v not in c[:i]]
                if len(c) > 2:
                    bm.faces.new(c)
        for end in (loops[0], loops[-1]):
            if len(end) > 2:
                bm.faces.new(end)
    else:
        z = s["depth"] / 2
        ring = [bm.verts.new(P @ Vector((x, y, -z))) for x, y in s["outline"]]
        face = bm.faces.new(ring)
        more = bmesh.ops.extrude_face_region(bm, geom=[face])["geom"]
        bmesh.ops.translate(bm, vec=P.to_3x3() @ Vector((0, 0, 2 * z)), verts=[g for g in more if isinstance(g, bmesh.types.BMVert)])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    layer = bm.loops.layers.uv.new("UVMap")
    for f in bm.faces:                      # the material repeats over the surface, seen along the main axis
        ax = max(range(3), key=lambda i: abs(f.normal[i]))
        u, v = ((1, 2), (0, 2), (0, 1))[ax]
        for l in f.loops:
            l[layer].uv = (l.vert.co[u] / rec["tile"], l.vert.co[v] / rec["tile"])
    me = bpy.data.meshes.new(rec["name"])
    bm.to_mesh(me)
    bm.free()
    return me


def armature(bones):
    data = bpy.data.armatures.new("rig")
    rig = bpy.data.objects.new("rig", data)
    bpy.context.scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    for b in bones:
        e = data.edit_bones.new(b["id"])
        e.head = P @ Vector(b["pivot"])
        e.tail = e.head + Vector((0, 0, b["length"]))
        e.align_roll(Vector((0, 1, 0)))     # at rest every bone is straight in the engine's axes
        if b["parent"]:
            e.parent = data.edit_bones[b["parent"]]
    bpy.ops.object.mode_set(mode="OBJECT")
    rig.show_in_front = True
    data.display_type = "STICK"
    return rig


def build(scene, folder):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.name = scene["id"].split(":")[1].split("/")[-1]
    for k in ("id", "design_sha256"):
        bpy.context.scene["engine_" + k] = scene[k]
    mats = {m["name"]: material(m, folder) for m in scene["materials"]}
    rig = armature(scene["bones"])
    rooms = {}
    for p in scene["parts"]:
        c = rooms[p["id"]] = bpy.data.collections.new(p["id"])
        for k in ("role", "label", "importance", "evidence"):
            if p.get(k):
                c["engine_" + k] = p[k]
    for p in scene["parts"]:
        (rooms[p["parent"]] if p.get("parent") else bpy.context.scene.collection).children.link(rooms[p["id"]])
    for o in scene["objects"]:
        me = soft_mesh(o) if "data" in o else box_mesh(o, scene["textureSize"])
        me.materials.append(mats[o["material"]])
        ob = bpy.data.objects.new(o["name"], me)
        rooms[o["part"]].objects.link(ob)
        ob.parent = rig
        ob.matrix_world = P @ Matrix(o["matrix"]) @ P.inverted()
        ob.vertex_groups.new(name=o["bone"]).add(range(len(me.vertices)), 1.0, "REPLACE")
        if o.get("data", {}).get("bevel"):
            b = ob.modifiers.new("Bevel", "BEVEL")
            b.width, b.segments, b.limit_method = o["data"]["bevel"], 2, "ANGLE"
        ob.modifiers.new("Armature", "ARMATURE").object = rig
        ob["engine_part"] = o["part"]
    hooks = bpy.data.collections.new("sockets")
    if scene["sockets"]:
        bpy.context.scene.collection.children.link(hooks)
    for s in scene["sockets"]:
        e = bpy.data.objects.new("socket_" + s["id"], None)
        e.empty_display_type, e.empty_display_size = "ARROWS", 0.25
        hooks.objects.link(e)
        e.parent, e.parent_type, e.parent_bone = rig, "BONE", s["bone"]
        bpy.context.view_layer.update()
        e.matrix_world = P @ Matrix(s["matrix"]) @ P.inverted()
    bpy.context.view_layer.update()


def export(path):
    bpy.ops.export_scene.gltf(filepath=path, export_format="GLB", export_apply=True, export_yup=True)


def main(argv):
    if argv[0] == "build":
        src, blend, glb = argv[1:4]
        with open(src, encoding="utf-8") as f:
            build(json.load(f), os.path.dirname(os.path.abspath(src)))
        bpy.ops.wm.save_as_mainfile(filepath=blend, compress=True)
    else:
        blend, glb = argv[1:3]
        bpy.ops.wm.open_mainfile(filepath=blend, use_scripts=False)
    export(glb)


if __name__ == "__main__":
    main(sys.argv[sys.argv.index("--") + 1:])
