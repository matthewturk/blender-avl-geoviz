"""Build AVL GeoViz's look-dev example scene.

    blender --background --python examples/lookdev_example.py -- \
        [OUT.blend] [--height FILE --meters-per-value N] [--offline]

Needs AVL GeoViz (with Layers, Height and Look Dev Hooks) enabled. Writes
OUT.blend (default examples/lookdev_example.blend, next to this script) with
every image packed into it.

What it shows, and what's a GeoViz tool versus hand-made:

* GeoViz: the reference globe with NASA Blue Marble (Next Generation)
  imagery; a real elevation model in the Layers list used as Height (bump
  and a Geo Displace modifier, 30x exaggeration, oceans clamped flat); the
  Globe Anchor; and the Geo Sun, keyframed over one day so the terminator
  sweeps across the Himalaya.
* Hand-made, as an example only: the atmosphere shell (a child of the
  Globe Anchor, so it stays 3% of a radius above the surface) and its
  material, which reads geo_sun_direction to glow on the day side with a
  warmer twilight band. Replace it with your own.

Data, downloaded when the script runs: Blue Marble from NASA GIBS (the
same image Apply Blue Marble fetches from NASA's eoimages server), and
elevation in meters from the AWS Terrain Tiles (Terrarium) at zoom 4,
turned from Web Mercator into a lon/lat GeoTIFF (beyond 85 degrees the
last row is repeated). Pass your own elevation with --height: a lon/lat
GeoTIFF (a DEM in meters: --meters-per-value 1, the default for GeoTIFFs)
or a whole-world equirectangular image (--meters-per-value: meters per
0-1 unit). --offline skips the downloads: no imagery, no elevation.
"""

import argparse
import math
import os
import sys
import tempfile
import urllib.request

import bpy

HERE = os.path.dirname(os.path.abspath(__file__))
IMAGERY_URL = (
    "https://gibs.earthdata.nasa.gov/wms/epsg4326/best/wms.cgi?SERVICE=WMS&REQUEST=GetMap"
    "&VERSION=1.3.0&LAYERS=BlueMarble_NextGeneration&STYLES=&CRS=EPSG:4326&BBOX=-90,-180,90,180"
    "&WIDTH=5400&HEIGHT=2700&FORMAT=image/jpeg"
)
TERRARIUM_URL = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
TERRARIUM_ZOOM = 4
USER_AGENT = "avl-geoviz-example"

# Where the camera looks and when: the Himalaya, 2026-06-21, 03:00-14:00 UTC
# (about 09:00 to 20:00 local time, through sunset).
FOCUS_LAT, FOCUS_LON = 28.0, 86.0
DATE = (2026, 6, 21)
HOURS = (3.0, 14.0)
FRAMES = (1, 240)


def parse_args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(prog="lookdev_example.py")
    parser.add_argument("out", nargs="?", default=os.path.join(HERE, "lookdev_example.blend"))
    parser.add_argument("--height", help="elevation: lon/lat GeoTIFF or whole-world equirectangular image")
    parser.add_argument("--meters-per-value", type=float, default=None)
    parser.add_argument("--offline", action="store_true")
    return parser.parse_args(argv)


def geoviz():
    """The AVL GeoViz package, enabling the extension if needed."""
    for name, module in list(sys.modules.items()):
        if name.endswith(".avl_geoviz") and hasattr(module, "geo_lookdev"):
            return module
    import addon_utils

    for name in ("bl_ext.user_default.avl_geoviz", "bl_ext.blender_org.avl_geoviz"):
        try:
            addon_utils.enable(name, default_set=True)
        except Exception:
            continue
        if name in sys.modules:
            return sys.modules[name]
    raise SystemExit("AVL GeoViz isn't installed or enabled")


def download(url, suffix):
    fd, path = tempfile.mkstemp(suffix=suffix)
    os.close(fd)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=300) as response, open(path, "wb") as out:
        out.write(response.read())
    return path


def world_image_to_geotiff(path):
    """A whole-world equirectangular image as a one-band lon/lat GeoTIFF."""
    import numpy as np
    import rasterio
    from PIL import Image
    from rasterio.transform import from_bounds

    Image.MAX_IMAGE_PIXELS = None
    gray = np.asarray(Image.open(path).convert("L"), dtype=np.float32) / 255.0
    height, width = gray.shape
    fd, tif = tempfile.mkstemp(suffix=".tif")
    os.close(fd)
    with rasterio.open(tif, "w", driver="GTiff", width=width, height=height, count=1, dtype="float32",
                       crs="EPSG:4326", transform=from_bounds(-180, -90, 180, 90, width, height)) as dst:
        dst.write(gray[None])
    return tif


def clear_scene():
    bpy.ops.wm.read_homefile(use_empty=True)
    scene = bpy.context.scene
    scene.name = "GeoViz Look Dev Example"
    return scene


def imagery(scene, offline, gv):
    settings = scene.country_wireframe_settings
    settings.globe_segments = 256
    if offline:
        return "no imagery (offline)"
    path = download(IMAGERY_URL, ".jpg")
    # What Apply Blue Marble does with its download: the Geo Blue Marble
    # group in the globe material.
    gv.country_wireframes._apply_texture_to_reference_globe(bpy.context, settings, path)
    return "NASA Blue Marble Next Generation (via GIBS)"


def terrarium_geotiff(zoom=TERRARIUM_ZOOM):
    """Whole-world elevation (m) from Terrarium tiles, as a lon/lat GeoTIFF."""
    from concurrent.futures import ThreadPoolExecutor
    from io import BytesIO

    import numpy as np
    import rasterio
    from PIL import Image
    from rasterio.transform import from_bounds

    n = 2 ** zoom

    def tile(xy):
        x, y = xy
        url = TERRARIUM_URL.format(z=zoom, x=x, y=y)
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=120) as response:
            rgb = np.asarray(Image.open(BytesIO(response.read())).convert("RGB"), dtype=np.float32)
        return x, y, rgb[..., 0] * 256.0 + rgb[..., 1] + rgb[..., 2] / 256.0 - 32768.0

    mercator = np.zeros((256 * n, 256 * n), np.float32)
    with ThreadPoolExecutor(8) as pool:
        for x, y, meters in pool.map(tile, [(x, y) for x in range(n) for y in range(n)]):
            mercator[y * 256:(y + 1) * 256, x * 256:(x + 1) * 256] = meters
    # Web Mercator rows -> latitude rows (columns are already linear in lon).
    width = 256 * n
    height = width // 2
    lat = np.radians(90.0 - (np.arange(height) + 0.5) * 180.0 / height)
    merc_y = (1.0 - np.log(np.tan(np.pi / 4 + lat / 2)) / np.pi) / 2.0 * mercator.shape[0] - 0.5
    merc_y = np.clip(merc_y, 0, mercator.shape[0] - 1)
    lo = np.floor(merc_y).astype(int)
    hi = np.minimum(lo + 1, mercator.shape[0] - 1)
    t = (merc_y - lo)[:, None]
    lonlat = mercator[lo] * (1 - t) + mercator[hi] * t
    fd, tif = tempfile.mkstemp(suffix=".tif")
    os.close(fd)
    with rasterio.open(tif, "w", driver="GTiff", width=width, height=height, count=1, dtype="float32",
                       crs="EPSG:4326", transform=from_bounds(-180, -90, 180, 90, width, height)) as dst:
        dst.write(lonlat[None].astype(np.float32))
    return tif


def elevation(scene, args, gv):
    if args.offline and not args.height:
        return None
    source = args.height or terrarium_geotiff()
    meters = args.meters_per_value
    if source.lower().endswith((".tif", ".tiff")):
        tif = source
        meters = 1.0 if meters is None else meters
    else:
        tif = world_image_to_geotiff(source)
        if meters is None:
            raise SystemExit("--meters-per-value is needed for an image heightmap")
    bpy.ops.object.add_geotiff_layer(filepath=tif, use_as="HEIGHT", max_size=8192)
    layer = next(layer for layer in scene.geo_layers if layer.kind == "RASTER" and layer.role == "HEIGHT")
    layer.name = "Elevation"
    layer.height_scale = meters
    height = scene.geo_height_settings
    height.exaggeration = 30.0
    height.bump_strength = 1.0
    height.clamp_sea_level = True
    globe = bpy.data.objects["GeoReferenceGlobe"]
    with bpy.context.temp_override(active_object=globe, object=globe):
        bpy.ops.geo.surface_modifier_add(kind="GEO_DISPLACE")
    mod = next(m for m in globe.modifiers if gv.geo_height.is_displace_modifier(m))
    gv.geo_height.set_input(mod, gv.geo_height._socket_ids(mod.node_group)["Detail"], 1)
    return layer


def atmosphere_material():
    """A hand-made example: a rim glow, brighter on the day side and warmer
    near the terminator, read from geo_sun_direction. Replace freely."""
    material = bpy.data.materials.new("Example Atmosphere (hand-made)")
    material.surface_render_method = "BLENDED"
    tree = material.node_tree
    nodes, links = tree.nodes, tree.links
    nodes.clear()

    def node(kind, x, y, **settings):
        n = nodes.new(kind)
        n.location = (x, y)
        for key, value in settings.items():
            setattr(n, key, value)
        return n

    def math_node(op, x, y, a=None, b=None):
        n = node("ShaderNodeMath", x, y, operation=op)
        if a is not None:
            n.inputs[0].default_value = a
        if b is not None:
            n.inputs[1].default_value = b
        return n

    frame = node("NodeFrame", -1400, 500, label="Reads GeoViz's geo_sun_direction (World)")
    geometry = node("ShaderNodeNewGeometry", -1300, 200)
    sun = node("ShaderNodeAttribute", -1300, 0, attribute_type="VIEW_LAYER", attribute_name="geo_sun_direction")
    sun.parent = frame
    dot = node("ShaderNodeVectorMath", -1050, 100, operation="DOT_PRODUCT")
    links.new(geometry.outputs["Normal"], dot.inputs[0])
    links.new(sun.outputs["Vector"], dot.inputs[1])
    # day: 0 on the night side, 1 in full sun, a soft band at the terminator
    day = node("ShaderNodeMapRange", -850, 100)
    day.inputs["From Min"].default_value, day.inputs["From Max"].default_value = -0.25, 0.35
    links.new(dot.outputs["Value"], day.inputs["Value"])
    # twilight: peaks at the terminator
    twilight = node("ShaderNodeMapRange", -850, -150)
    twilight.inputs["From Min"].default_value, twilight.inputs["From Max"].default_value = 0.35, 0.0
    links.new(dot.outputs["Value"], twilight.inputs["Value"])
    twilight_band = math_node("MULTIPLY", -650, -150)
    links.new(twilight.outputs["Result"], twilight_band.inputs[0])
    links.new(day.outputs["Result"], twilight_band.inputs[1])

    # rim: thin at the center of the disc, thick at the limb
    weight = node("ShaderNodeLayerWeight", -1050, 400)
    weight.inputs["Blend"].default_value = 0.3
    rim = math_node("POWER", -850, 400, b=2.5)
    links.new(weight.outputs["Facing"], rim.inputs[0])

    color = node("ShaderNodeMix", -450, 0, data_type="RGBA")
    color.inputs["A"].default_value = (0.18, 0.42, 1.0, 1.0)  # Rayleigh-ish blue
    color.inputs["B"].default_value = (1.0, 0.45, 0.15, 1.0)  # twilight orange
    links.new(twilight_band.outputs[0], color.inputs["Factor"])

    strength = math_node("MULTIPLY", -450, 300)
    links.new(rim.outputs[0], strength.inputs[0])
    links.new(day.outputs["Result"], strength.inputs[1])
    # Only the near side of the shell glows; the far side, seen through it,
    # would light up the night-side limb.
    front = math_node("SUBTRACT", -650, 550, a=1.0)
    links.new(geometry.outputs["Backfacing"], front.inputs[1])
    front_only = math_node("MULTIPLY", -300, 450)
    links.new(strength.outputs[0], front_only.inputs[0])
    links.new(front.outputs[0], front_only.inputs[1])
    strength = front_only
    glow = math_node("MULTIPLY", -250, 300, b=3.0)
    glow.label = "Glow Strength"
    links.new(strength.outputs[0], glow.inputs[0])

    emission = node("ShaderNodeEmission", -100, 100)
    links.new(color.outputs["Result"], emission.inputs["Color"])
    links.new(glow.outputs[0], emission.inputs["Strength"])
    transparent = node("ShaderNodeBsdfTransparent", -100, -100)
    add = node("ShaderNodeAddShader", 100, 0)
    links.new(emission.outputs[0], add.inputs[0])
    links.new(transparent.outputs[0], add.inputs[1])
    out = node("ShaderNodeOutputMaterial", 300, 0)
    links.new(add.outputs[0], out.inputs["Surface"])
    return material


def lookdev(scene, gv):
    bpy.ops.geo.add_globe_anchor()
    anchor = gv.geo_lookdev.find_anchor()
    mesh = bpy.data.meshes.new("Example Atmosphere")
    import bmesh

    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=128, v_segments=64, radius=1.03)
    bm.to_mesh(mesh)
    bm.free()
    mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
    mesh.materials.append(atmosphere_material())
    shell = bpy.data.objects.new("Example Atmosphere (hand-made)", mesh)
    anchor.users_collection[0].objects.link(shell)
    shell.parent = anchor  # radius 1.03 = 3% of a globe radius up
    shell.matrix_parent_inverse.identity()
    shell.visible_shadow = False

    bpy.ops.geo.add_sun()
    sun_settings = scene.geo_sun_settings
    sun_settings.year, sun_settings.month, sun_settings.day = DATE
    sun_settings.latitude, sun_settings.longitude = FOCUS_LAT, FOCUS_LON
    for frame, hour in zip(FRAMES, HOURS):
        sun_settings.hour = hour
        sun_settings.keyframe_insert("hour", frame=frame)
    action = scene.animation_data.action
    from bpy_extras import anim_utils

    channelbag = anim_utils.action_get_channelbag_for_slot(action, scene.animation_data.action_slot)
    for fcurve in channelbag.fcurves:
        for key in fcurve.keyframe_points:
            key.interpolation = "LINEAR"
    sun_settings.sun.data.energy = 4.0
    sun_settings.sun.data.angle = math.radians(0.53)


def camera_and_render(scene, gv):
    from mathutils import Vector

    radius = scene.geo_coord_settings.globe_radius
    target = gv.geo_lookdev._unit(FOCUS_LAT, FOCUS_LON)
    camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    scene.collection.objects.link(camera)
    camera.data.lens = 35.0
    camera.data.clip_end = radius * 20
    camera.location = target * radius * 4.0
    camera.rotation_euler = (-camera.location).to_track_quat("-Z", "Y").to_euler()
    scene.camera = camera

    world = scene.world or bpy.data.worlds.new("World")
    scene.world = world
    if world.node_tree is None:
        world.use_nodes = True
    background = world.node_tree.nodes.get("Background")
    if background is not None:
        background.inputs["Color"].default_value = (0.0005, 0.0006, 0.001, 1.0)

    scene.frame_start, scene.frame_end = FRAMES
    scene.frame_set(120)
    scene.render.engine = "BLENDER_EEVEE"
    scene.render.resolution_x, scene.render.resolution_y = 1920, 1080
    scene.cycles.samples = 128
    return Vector(target)


def notes(summary):
    text = bpy.data.texts.new("README (GeoViz look dev example)")
    text.write(__doc__.split("By default")[0])
    text.write("\nThis file:\n" + "\n".join(f"  - {line}" for line in summary) + "\n")
    text.write(
        "\nHooks to build your own on (AVL GIS > Look Dev Hooks):\n"
        "  - Parent look-dev objects to GeoGlobeAnchor: 1.0 = globe radius.\n"
        "  - Shaders: Attribute node, type View Layer: geo_globe_radius,\n"
        "    geo_relief_scale, geo_sun_direction (unit vector to the sun).\n"
        '  - Drivers: scene["geo_globe_radius"], scene.world["geo_sun_direction"].\n'
        "  - Keyframe Geo Sun's Time (UTC) to move the sun; it's driven, no Python.\n"
        "  - Reapplying Blue Marble or changing Globe Segments keeps hand edits.\n"
    )


def main():
    args = parse_args()
    scene = clear_scene()
    gv = geoviz()
    summary = [imagery(scene, args.offline, gv)]
    layer = elevation(scene, args, gv)
    summary.append(
        f"height layer '{layer.name}', {layer.height_scale:g} m per value, 30x exaggeration, "
        "Geo Displace (Detail 1) + bump" if layer else "no height layer (offline)"
    )
    lookdev(scene, gv)
    summary.append("Globe Anchor; hand-made atmosphere shell; Geo Sun keyframed over 2026-06-21")
    camera_and_render(scene, gv)
    notes(summary)
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(args.out), compress=True)
    print("Saved", os.path.abspath(args.out))
    for line in summary:
        print("  -", line)


if __name__ == "__main__":
    main()
