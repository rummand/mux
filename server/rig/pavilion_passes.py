# The passes a take in the real pavilion leaves beside its frames, for the AI pass and the plate comp (ai_pass.py):
#   room.png        the empty room from the camera at frame 1 (her hidden): what the plate is checked against
#   mask_NNNN.png   her alone, white on transparent (alpha = her, with the same motion blur): the person ID pass
#   shadow_NNNN.png the room as a shadow catcher with her unseen: alpha = how much light she takes off the room
#   camera.json     the camera (Thread's name, lens, sensor, place) and each frame's handheld drift, in degrees and as
#                   the picture's approximate shift in pixels, so a still plate can follow the camera
import json, math
import bpy


def write_camera(path, cam, base_p, base_q, drift, w, h, name, root, pre):
    fpx = cam.data.lens / cam.data.sensor_height * h          # focal length in pixels (vertical fit)
    frames = []
    for f, (pan, tilt, roll, dx, dy, dz) in enumerate(drift, 1):
        # a pan to the left (+ about the camera's up) moves the far room right; a tilt up moves it down
        frames.append({"frame": f, "pan": round(pan, 4), "tilt": round(tilt, 4), "roll": round(roll, 4),
                       "shift_px": [round(math.radians(pan) * fpx, 2), round(math.radians(tilt) * fpx, 2)],
                       "move_mm": [round(dx * 1000, 1), round(dy * 1000, 1), round(dz * 1000, 1)]})
    json.dump({"camera": name, "lens_mm": cam.data.lens, "sensor_mm": [cam.data.sensor_width, cam.data.sensor_height],
               "size": [w, h], "focal_px": round(fpx, 2), "location": list(base_p), "rotation_wxyz": list(base_q),
               "house_to_world": [list(r) for r in root], "fstop": cam.data.dof.aperture_fstop, "shutter": 0.5,
               "preroll": pre, "frames": frames}, open(path, "w"), indent=1)


def passes(out, room_objs, sequence, scn, pre):
    r = scn.render; vl = scn.view_layers[0]
    room = set(o.name for o in room_objs)
    hers = [o for o in bpy.data.objects if o.type == "MESH" and o.name not in room]
    print("MUX passes", len(hers), "of hers,", len(room), "room parts", flush=True)
    # the empty room at frame 1
    for o in hers: o.hide_render = True
    scn.frame_set(pre + 1); r.filepath = out.rstrip("/") + "/room.png"; bpy.ops.render.render(write_still=True)
    for o in hers: o.hide_render = False
    # her alone, white, on transparent
    keep = (scn.cycles.samples, scn.cycles.use_denoising, scn.view_settings.view_transform, scn.view_settings.look,
            scn.view_settings.exposure)
    white = bpy.data.materials.new("id white"); white.use_nodes = True
    nt = white.node_tree; nt.nodes.remove(nt.nodes["Principled BSDF"])
    em = nt.nodes.new("ShaderNodeEmission"); em.inputs["Strength"].default_value = 1.0
    nt.links.new(em.outputs[0], nt.nodes["Material Output"].inputs["Surface"])
    for o in room_objs: o.hide_render = True
    vl.material_override = white
    r.film_transparent = True; r.image_settings.color_mode = "RGBA"
    scn.cycles.samples = 8; scn.cycles.use_denoising = False
    scn.view_settings.view_transform = "Standard"; scn.view_settings.look = "None"; scn.view_settings.exposure = 0.0
    sequence("mask_")
    # her shadow on the room
    vl.material_override = None
    for o in room_objs:
        o.hide_render = False; o.is_shadow_catcher = True
    for o in hers: o.visible_camera = False
    scn.cycles.samples = 24
    sequence("shadow_")
    for o in hers: o.visible_camera = True
    for o in room_objs: o.is_shadow_catcher = False
    r.film_transparent = False; r.image_settings.color_mode = "RGB"
    (scn.cycles.samples, scn.cycles.use_denoising, scn.view_settings.view_transform, scn.view_settings.look,
     scn.view_settings.exposure) = keep


def write_follow(path, rigs, scn, w, h, pre, window):
    """camera.json for a take with follow cameras: per frame the camera in use, its place, turn and lens (no made-real
    plate exists for these cameras, so the AI pass for such a take is layout-only: ai_pass.py prepare without a plate)."""
    frames = []
    for f in range(window[0], window[1] + 1):
        scn.frame_set(f + pre)
        k = rigs["active"][f - 1]; c = rigs["cams"][k]
        frames.append({"frame": f, "camera": rigs["rigs"][k]["name"], "lens_mm": round(c.data.lens, 2),
                       "location": [round(x, 4) for x in c.matrix_world.translation],
                       "rotation_wxyz": [round(x, 5) for x in c.matrix_world.to_quaternion()]})
    json.dump({"kind": "follow", "size": [w, h], "sensor_mm": [rigs["cams"][0].data.sensor_width, rigs["cams"][0].data.sensor_height],
               "rigs": rigs["rigs"], "cuts": rigs["notes"]["cuts"], "preroll": pre, "frames": frames}, open(path, "w"), indent=1)
