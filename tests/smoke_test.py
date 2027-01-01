"""Smoke test for an installed AVL GeoViz extension. Run through
tests/run_smoke.sh, which installs a built zip into a throwaway Blender
profile first:

    tests/run_smoke.sh <blender> <zip> [--network]

Checks that every bundled dependency imports and that each tool runs once
on small inline data. --network also downloads Natural Earth boundaries.
"""

import importlib
import json
import os
import sys
import tempfile

import addon_utils
import bpy

PKG = "bl_ext.user_default.avl_geoviz"
NETWORK = "--network" in sys.argv
failures = []


def check(name, fn):
    try:
        detail = fn()
        print(f"ok    {name}" + (f": {detail}" if detail else ""))
    except Exception as exc:  # report every failure, not just the first
        import traceback

        traceback.print_exc()
        failures.append(name)
        print(f"FAIL  {name}: {exc}")


def enabled():
    loaded_default, loaded_state = addon_utils.check(PKG)
    assert loaded_state, f"{PKG} isn't enabled"


def imports():
    names = ["geopandas", "geonamescache", "matplotlib", "rasterio", "osmnx", "osm2geojson",
             "gpx", "PIL", "scipy", "databpy", "nodebpy", "d3blender"]
    versions = []
    for name in names:
        module = importlib.import_module(name)
        versions.append(f"{name} {getattr(module, '__version__', '?')}")
    return ", ".join(versions)


def write(suffix, text):
    fd, path = tempfile.mkstemp(suffix=suffix)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    return path


def geojson_import():
    path = write(".geojson", json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"name": "line"},
         "geometry": {"type": "LineString", "coordinates": [[-88.2, 40.1], [-87.6, 41.9], [-86.2, 39.8]]}},
        {"type": "Feature", "properties": {"name": "area"},
         "geometry": {"type": "Polygon", "coordinates": [[[-90, 38], [-88, 38], [-88, 40], [-90, 38]]]}},
        {"type": "Feature", "properties": {"name": "spot"},
         "geometry": {"type": "Point", "coordinates": [-88.2, 40.1]}},
    ]}))
    assert bpy.ops.object.import_geojson_wireframes(filepath=path) == {"FINISHED"}
    return f"{len(bpy.data.objects)} objects in the scene"


def gpx_import():
    path = write(".gpx", """<?xml version="1.0"?>
<gpx version="1.1" creator="smoke" xmlns="http://www.topografix.com/GPX/1/1">
  <wpt lat="40.11" lon="-88.24"><name>Start</name></wpt>
  <trk><name>Loop</name><trkseg>
    <trkpt lat="40.110" lon="-88.240"><ele>220</ele><time>2026-01-01T00:00:00Z</time></trkpt>
    <trkpt lat="40.115" lon="-88.230"><ele>222</ele><time>2026-01-01T00:01:00Z</time></trkpt>
    <trkpt lat="40.120" lon="-88.235"><ele>221</ele><time>2026-01-01T00:02:00Z</time></trkpt>
  </trkseg></trk>
</gpx>""")
    counts = []
    for _ in range(2):  # a rerun updates the same objects
        assert bpy.ops.object.import_gpx(filepath=path) == {"FINISHED"}
        counts.append(len(bpy.data.objects))
    assert counts[0] == counts[1], f"rerun changed the object count: {counts}"
    return f"{counts[0]} objects after each of two imports"


def emission_generator():
    import databpy as db
    import numpy as np

    x = np.linspace(0.0, 10.0, 50)
    source = db.create_object(np.zeros((50, 3)), name="SmokeSeries")
    db.store_named_attribute(source, x, "x")
    db.store_named_attribute(source, x ** 2, "y")
    result = bpy.ops.object.cmet_add(source_object_name=source.name, num_spheres=20, result_type="MESH")
    assert result == {"FINISHED"}, result
    obj = bpy.context.active_object
    status = obj.cmet_settings.last_status
    assert not status.startswith("ERROR"), status
    assert len(obj.data.vertices) > 0, f"no points generated ({status})"
    return f"{len(obj.data.vertices)} points, status: {status}"


def pair_names_node_group():
    module = sys.modules[PKG + ".country_pair_batch_emitter"]
    group = module._build_pair_names_node_group("Smoke Pair Names", ["USA-CAN", "CAN-USA"])
    group = group or bpy.data.node_groups["Smoke Pair Names"]
    return f"{len(group.nodes)} nodes"


def globe_flat_node_groups():
    import math

    module = sys.modules[PKG + ".country_wireframes"]
    coll = bpy.data.collections.new("Smoke Globe")
    bpy.context.scene.collection.children.link(coll)
    module._create_reference_globe(coll, radius=10.0, resolution=16)
    to_flat = bpy.data.node_groups["Geo Globe To Flat"]
    to_globe = bpy.data.node_groups["Geo Flat To Globe"]

    def xyz(lat, lon, r=10.0):
        lat, lon = math.radians(lat), math.radians(lon)
        return (r * math.cos(lat) * math.cos(lon), r * math.cos(lat) * math.sin(lon), r * math.sin(lat))

    # A square on the globe, filled in flat space and put back on the globe.
    curve = bpy.data.curves.new("SmokeRing", "CURVE")
    curve.dimensions = "3D"
    spline = curve.splines.new("POLY")
    spline.points.add(3)
    for point, (lat, lon) in zip(spline.points, [(38, -90), (38, -88), (40, -88), (40, -90)]):
        point.co = (*xyz(lat, lon), 1.0)
    spline.use_cyclic_u = True
    obj = bpy.data.objects.new("SmokeRing", curve)
    coll.objects.link(obj)
    tree = bpy.data.node_groups.new("Smoke Fill On Globe", "GeometryNodeTree")
    tree.is_modifier = True
    tree.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    group_in, group_out = tree.nodes.new("NodeGroupInput"), tree.nodes.new("NodeGroupOutput")
    flat, fill, back = (tree.nodes.new(t) for t in ("GeometryNodeGroup", "GeometryNodeFillCurve", "GeometryNodeGroup"))
    flat.node_tree, back.node_tree = to_flat, to_globe
    for node in (flat, back):
        node.inputs["Center Latitude"].default_value = math.radians(39)
        node.inputs["Center Longitude"].default_value = math.radians(-89)
    for a, b in ((group_in, flat), (flat, fill), (fill, back), (back, group_out)):
        tree.links.new(a.outputs[0], b.inputs[0])
    obj.modifiers.new("Fill", "NODES").node_group = tree
    mesh = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
    radii = [v.co.length for v in mesh.vertices]
    assert len(mesh.polygons) > 0, "fill made no faces"
    assert max(abs(r - 10.0) for r in radii) < 1e-4, f"radius drifted: {min(radii)}..{max(radii)}"
    return f"{len(mesh.polygons)} faces, all on the globe"


def _stack_layer_names(obj):
    """Names of the raster layer groups shown on *obj* through the scene's
    Layers stack."""
    layers = sys.modules[PKG + ".geo_layers"]
    names = []
    for material in obj.data.materials:
        node = layers.stack_node(material)
        if node is not None:
            names += [n.node_tree.name for n in node.node_tree.nodes
                      if n.bl_idname == "ShaderNodeGroup" and n.node_tree is not None]
    return names


def geotiff_layer():
    import numpy as np
    import rasterio
    from rasterio.transform import from_bounds

    def tif(crs, bounds):
        fd, path = tempfile.mkstemp(suffix=".tif")
        os.close(fd)
        with rasterio.open(path, "w", driver="GTiff", width=8, height=8, count=3, dtype="uint8",
                           crs=crs, transform=from_bounds(*bounds, 8, 8)) as dst:
            dst.write(np.full((3, 8, 8), 200, np.uint8))
        return path

    for obj in bpy.context.selected_objects:
        obj.select_set(False)
    path = tif("EPSG:4326", (-100, 30, -80, 50))
    assert bpy.ops.object.add_geotiff_layer(filepath=path) == {"FINISHED"}
    name = os.path.splitext(os.path.basename(path))[0]
    image = bpy.data.images[name]
    assert image.packed_file is not None, "image isn't packed"
    assert tuple(image["geo_bounds"]) == (-100, 30, -80, 50), tuple(image["geo_bounds"])
    globe = bpy.data.objects["GeoReferenceGlobe"]
    assert "GeoTIFF: " + name in _stack_layer_names(globe), "layer not shown on the reference globe"
    assert any(layer.kind == "RASTER" and layer.name == name for layer in bpy.context.scene.geo_layers), \
        "layer not in the Layers list"
    # Projected rasters are refused unless reprojecting is turned on.
    utm = tif("EPSG:32616", (3e5, 4e6, 4e5, 4.1e6))
    try:
        bpy.ops.object.add_geotiff_layer(filepath=utm)
        raise AssertionError("projected raster was accepted")
    except RuntimeError as exc:
        assert "Reproject" in str(exc), exc
    assert bpy.ops.object.add_geotiff_layer(filepath=utm, reproject=True) == {"FINISHED"}
    warped = bpy.data.images[os.path.splitext(os.path.basename(utm))[0]]
    assert warped["geo_reprojected_from"] == "EPSG:32616", warped.get("geo_reprojected_from")
    return (f"{image.size[0]}x{image.size[1]} layer on the reference globe; projected raster "
            "refused, then reprojected when asked")


def layers_list():
    """The scene Layers list: one stack shared by surfaces, list order is
    draw order, visibility/opacity, patches as one layer, vector discovery,
    a legacy per-material chain below the stack, and the stack surviving a
    rebuilt globe material."""
    import numpy as np
    import rasterio
    from rasterio.transform import from_bounds

    layers = sys.modules[PKG + ".geo_layers"]
    geo_raster = sys.modules[PKG + ".geo_raster"]
    scene = bpy.context.scene

    def raster(bounds, value):
        fd, path = tempfile.mkstemp(suffix=".tif")
        os.close(fd)
        with rasterio.open(path, "w", driver="GTiff", width=4, height=4, count=3, dtype="uint8",
                           crs="EPSG:4326", transform=from_bounds(*bounds, 4, 4)) as dst:
            dst.write(np.full((3, 4, 4), value, np.uint8))
        return path, geo_raster.read_geotiff(path)

    for obj in bpy.context.selected_objects:
        obj.select_set(False)
    globe = bpy.data.objects["GeoReferenceGlobe"]
    path_a, ra = raster((0, 0, 10, 10), 10)
    path_b, rb = raster((5, 5, 15, 15), 250)
    _, _, _, a = geo_raster.drape_raster(bpy.context, "LayerA", path_a, ra, [globe])
    uid_a = a.uid
    _, _, _, b = geo_raster.drape_raster(bpy.context, "LayerB", path_b, rb, [globe])
    uid_b = b.uid
    stack = scene.geo_layer_stack

    def order():
        return [n.node_tree.name for n in sorted(
            (n for n in stack.nodes if n.bl_idname == "ShaderNodeGroup"), key=lambda n: n.location.x)]

    # Bottom first in the stack; the newest layer is on top of the list.
    assert scene.geo_layers[0].uid == uid_b, [l.name for l in scene.geo_layers]
    assert order()[-2:] == ["GeoTIFF: LayerA", "GeoTIFF: LayerB"], order()
    # The globe has one stack node, whatever the number of layers.
    material = globe.data.materials[0]
    assert sum(layers.is_stack_node(n) for n in material.node_tree.nodes) == 1
    # Moving B down puts it under A.
    scene.geo_layers_index = 0
    assert bpy.ops.geo.layer_move(direction="DOWN") == {"FINISHED"}
    assert order()[-2:] == ["GeoTIFF: LayerB", "GeoTIFF: LayerA"], order()
    # Hiding drops it from the stack; opacity edits the node in place.
    layer_a = layers.find_layer(scene, uid_a)
    layer_a.shown = False
    assert "GeoTIFF: LayerA" not in order(), order()
    layer_a.shown = True
    node = next(n for n in stack.nodes if n.name.startswith(uid_a))
    layer_a.opacity = 0.25
    assert abs(node.inputs["Opacity"].default_value - 0.25) < 1e-6
    # Patches of one request: one list entry, two groups in the stack.
    path_c, rc = raster((20, 0, 30, 10), 128)
    _, _, _, c1 = geo_raster.drape_raster(bpy.context, "Req 1-1", path_c, rc, [globe], layer_name="Req")
    path_d, rd = raster((30, 0, 40, 10), 128)
    _, _, _, c2 = geo_raster.drape_raster(bpy.context, "Req 1-2", path_d, rd, [globe],
                                          layer_uid=c1.uid, layer_name="Req")
    assert c1.uid == c2.uid and len([l for l in scene.geo_layers if l.name == "Req"]) == 1
    assert {"GeoTIFF: Req 1-1", "GeoTIFF: Req 1-2"} <= set(order()), order()

    # Vector imports are found and their eye hides the collection.
    root = bpy.data.collections.get("Geo Wireframes") or bpy.data.collections.new("Geo Wireframes")
    if root.name not in scene.collection.children:
        scene.collection.children.link(root)
    coll = bpy.data.collections.new("Layer Test Vectors")
    root.children.link(coll)
    coll.objects.link(bpy.data.objects.new("LayerTestEmpty", bpy.data.meshes.new("LayerTestMesh")))
    layers.sync(scene)
    entry = next(l for l in scene.geo_layers if l.kind == "COLLECTION" and l.collection is coll)
    entry.shown = False
    assert coll.hide_viewport and coll.hide_render
    entry.shown = True
    # Removing it from the list keeps it off after the next sync.
    scene.geo_layers_index = list(scene.geo_layers).index(entry)
    assert bpy.ops.geo.layer_remove() == {"FINISHED"}
    layers.sync(scene)
    assert not any(l.collection is coll for l in scene.geo_layers)

    # A legacy per-material chain goes under the stack, not around it.
    legacy = geo_raster.build_layer_group(bpy.data.images["LayerA"])
    assert geo_raster.add_layer_to_material(material, legacy)
    bsdf = geo_raster._principled(material)
    assert layers.is_stack_node(bsdf.inputs["Base Color"].links[0].from_node), "stack isn't on top"
    chain, _, _ = geo_raster.layer_chain(material)
    assert [n.node_tree for n in chain] == [legacy], chain

    # Rebuilding the globe material (Apply Blue Marble) keeps the layers.
    cw = sys.modules[PKG + ".country_wireframes"]
    png = os.path.join(tempfile.mkdtemp(), "bm.png")
    img = bpy.data.images.new("bm", 4, 2)
    img.filepath_raw = png
    img.file_format = "PNG"
    img.save()
    cw._apply_texture_to_reference_globe(bpy.context, scene.country_wireframe_settings, png)
    assert layers.stack_node(globe.data.materials[0]) is not None, "stack lost on a new globe material"
    return (f"{len(scene.geo_layers)} layers; order, visibility, opacity, patches, vector "
            "discovery, legacy chain and globe rebuild all right")


def fill_extent_segments():
    import numpy as np
    import rasterio
    from rasterio.transform import from_bounds

    path = write(".geojson", json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"name": "fill_me"},
         "geometry": {"type": "Polygon", "coordinates": [[[-90, 38], [-80, 38], [-80, 45], [-85, 41], [-90, 45], [-90, 38]]]}}]}))
    before = set(bpy.data.objects)
    assert bpy.ops.object.import_geojson_wireframes(filepath=path) == {"FINISHED"}
    outline = next(o for o in bpy.data.objects if o not in before and o.get("geo_name") == "fill_me")
    for obj in bpy.context.selected_objects:
        obj.select_set(False)
    outline.select_set(True)
    assert bpy.ops.object.fill_geo_polygons() == {"FINISHED"}
    filled = outline.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
    faces = len(filled.polygons)
    assert faces > 0, "Fill Polygons made no faces"

    fd, tif = tempfile.mkstemp(suffix=".tif")
    os.close(fd)
    with rasterio.open(tif, "w", driver="GTiff", width=4, height=4, count=1, dtype="float32",
                       crs="EPSG:4326", transform=from_bounds(-90, 38, -80, 45, 4, 4)) as dst:
        dst.write(np.arange(16, dtype="float32").reshape(1, 4, 4))
    assert bpy.ops.object.import_geotiff_extent(filepath=tif) == {"FINISHED"}
    extent = bpy.context.active_object
    assert extent.get("geo_kind") == "geotiff_extent" and len(extent.data.polygons) > 0

    settings = bpy.context.scene.country_wireframe_settings
    globe = bpy.data.objects["GeoReferenceGlobe"]
    settings.globe_segments = 32
    assert len(globe.data.vertices) == 32 * 15 + 2, len(globe.data.vertices)
    settings.globe_segments = 256
    return (f"{faces} filled faces; extent object {extent.name}; globe rebuilt at 32 then "
            f"{len(globe.data.vertices)} vertices")


def area_imagery():
    """Fetch Area Imagery with tiles faked locally: one web-map (USGS) and
    one GIBS source, as an object and as a layer; a missing tile comes out
    transparent."""
    import io

    import numpy as np
    from PIL import Image

    tiles = sys.modules[PKG + ".geo_tiles"]
    requested = []

    def fake_get(url):
        requested.append(url)
        if url.endswith("/0.jpeg") or "missing" in url:
            return None
        size = 512 if "gibs" in url else 256
        out = io.BytesIO()
        Image.new("RGB", (size, size), (40, 160, 90)).save(out, "JPEG")
        return out.getvalue()

    real_get, real_online, real_cache = tiles._http_get, tiles.online_access, tiles.cache_dir
    cache = tempfile.mkdtemp()  # not the real tile cache
    tiles._http_get, tiles.online_access, tiles.cache_dir = fake_get, lambda: True, lambda: cache
    try:
        source = tiles.SOURCES_BY_KEY["USGS_IMAGERY"]
        plan = tiles.plan(source, (40.10, -88.24, 40.12, -88.22), 16)
        assert abs(plan.resolution_m - 1.83) < 0.05, plan.resolution_m
        assert tiles.level_for(source, 2.0, 40.11) == 16
        assert tiles.level_for(source, 0.1, 40.11) == 16  # finest it has
        mosaic = tiles.fetch(source, plan.bbox, plan.level)
        assert mosaic.rgba.shape[:2] == (plan.size[1], plan.size[0]), (mosaic.rgba.shape, plan.size)
        assert mosaic.bounds == (-88.24, 40.10, -88.22, 40.12), mosaic.bounds
        assert (mosaic.rgba[..., 3] == 255).all(), "gaps in a fully covered USGS mosaic"

        osm = bpy.context.scene.avl_osm_settings
        osm.bbox = "40.10, -88.24, 40.12, -88.22"
        settings = bpy.context.scene.geo_imagery_settings
        settings.source, settings.resolution = "USGS_IMAGERY", 2.0
        assert bpy.ops.object.fetch_area_imagery(target="OBJECT") == {"FINISHED"}
        obj = bpy.context.active_object
        image = next(i for i in bpy.data.images if i.name.startswith("USGS L16"))
        assert "USGS" in image["geo_attribution"], dict(image)
        bounds = tuple(round(v, 6) for v in image["geo_bounds"])
        assert bounds == (-88.24, 40.10, -88.22, 40.12), bounds
        objects = len(bpy.data.objects)
        assert bpy.ops.object.fetch_area_imagery(target="OBJECT") == {"FINISHED"}
        assert len(bpy.data.objects) == objects, "fetching again made a new object"

        # GIBS: a column 0 tile is missing, so that part is transparent.
        osm.bbox = "-10, -179.9, 10, -100"
        settings.source, settings.resolution = "BLUE_MARBLE", 20000.0
        source, split = sys.modules[PKG + ".area_imagery"].current_split(bpy.context)
        plan = split.whole
        assert split.count == 1 and plan.cols.start == 0 and len(plan.cols) > 1, plan.cols
        mosaic = tiles.fetch(source, plan.bbox, plan.level)
        alpha = mosaic.rgba[..., 3]
        assert mosaic.missing > 0 and alpha[:, 0].max() == 0 and alpha[:, -1].min() == 255, mosaic.missing
        for o in bpy.context.selected_objects:
            o.select_set(False)
        obj.select_set(True)
        assert bpy.ops.object.fetch_area_imagery(target="LAYER") == {"FINISHED"}
        names = [n for n in _stack_layer_names(obj) if n.startswith("GeoTIFF: BlueMarble")]
        assert names, "Blue Marble layer not on the selected object"
    finally:
        tiles._http_get, tiles.online_access, tiles.cache_dir = real_get, real_online, real_cache
    return f"{len(requested)} fake tile requests; USGS object, then Blue Marble layer on it"


def area_imagery_patches():
    """A request bigger than Patch Size is split into patches that tile the
    area exactly, each georeferenced right: fake tile colors encode their
    column and row, checked at tile centers across every patch."""
    import io
    import math
    import re

    import numpy as np
    from PIL import Image

    tiles = sys.modules[PKG + ".geo_tiles"]

    def fake_get(url):
        z, row, col = map(int, re.search(r"/tile/(\d+)/(\d+)/(\d+)$", url).groups())
        out = io.BytesIO()
        Image.new("RGB", (256, 256), (col % 256, row % 256, 128)).save(out, "PNG")
        return out.getvalue()

    real_get, real_online, real_cache = tiles._http_get, tiles.online_access, tiles.cache_dir
    cache = tempfile.mkdtemp()  # not the real tile cache
    tiles._http_get, tiles.online_access, tiles.cache_dir = fake_get, lambda: True, lambda: cache
    try:
        bbox = (40.10, -88.24, 40.12, -88.22)
        bpy.context.scene.avl_osm_settings.bbox = ", ".join(map(str, bbox))
        settings = bpy.context.scene.geo_imagery_settings
        settings.source, settings.resolution, settings.patch_size = "USGS_IMAGERY", 2.0, 512
        source, split = sys.modules[PKG + ".area_imagery"].current_split(bpy.context)
        assert split.count > 1 and split.problem() is None, (split.nx, split.ny, split.problem())
        for obj in bpy.context.selected_objects:
            obj.select_set(False)
        assert bpy.ops.object.fetch_area_imagery(target="OBJECT") == {"FINISHED"}
        made = [o for o in bpy.context.selected_objects if o.get("geo_kind") == "geotiff_extent"]
        assert len(made) == split.count, (len(made), split.count)
        assert len({o.users_collection[0].name for o in made}) == 1, "patches not in one collection"

        # Extents tile the area: total area matches, and the outer edges match the bbox.
        extents = [p.extent for p in split.patches]
        area = sum((e - w) * (n - s) for w, s, e, n in extents)
        assert abs(area - (bbox[3] - bbox[1]) * (bbox[2] - bbox[0])) < 1e-12, area
        assert min(e[0] for e in extents) == bbox[1] and max(e[2] for e in extents) == bbox[3]

        z = split.whole.level
        n = 2 ** z
        checked = 0
        for patch, obj in zip(split.patches, sorted(made, key=lambda o: o.name)):
            name = obj.name[len("GeoTIFF_"):]
            image = bpy.data.images[name]
            w, h = image.size
            assert max(w, h) <= 512, (w, h)
            gw, gs, ge, gn = image["geo_bounds"]
            pw, ps, pe, pn = patch.extent
            assert gw <= pw and gs <= ps and ge >= pe and gn >= pn, "image doesn't cover its patch"
            px = np.array(image.pixels[:]).reshape(h, w, 4)
            for col in range(math.floor((pw + 180) / 360 * n), math.floor((pe + 180) / 360 * n) + 1):
                for row in range(n):
                    lon = (col + 0.5) / n * 360 - 180
                    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (row + 0.5) / n))))
                    if not (pw < lon < pe and ps < lat < pn):
                        continue
                    x = int((lon - gw) / (ge - gw) * w)
                    y = int((lat - gs) / (gn - gs) * h)
                    r, g = (px[y, x, :2] * 255).round()
                    assert (r, g) == (col % 256, row % 256), (patch.row, patch.col, lat, lon, r, g, col, row)
                    checked += 1
        assert checked >= split.count, checked
    finally:
        tiles._http_get, tiles.online_access, tiles.cache_dir = real_get, real_online, real_cache
    return f"{split.nx}x{split.ny} patches, {checked} tile centers in the right place"


def area_imagery_background():
    """The threaded fetch: placing patches as they arrive, then cancelling
    one partway through, which keeps the patches already made."""
    import io
    import threading
    import time

    from PIL import Image

    tiles = sys.modules[PKG + ".geo_tiles"]
    area = sys.modules[PKG + ".area_imagery"]
    count = [0]

    def fake_get(url):
        count[0] += 1
        time.sleep(0.01)
        out = io.BytesIO()
        Image.new("RGB", (256, 256), (90, 90, 90)).save(out, "PNG")
        return out.getvalue()

    class Reports:
        def __init__(self):
            self.messages = []

        def report(self, level, message):
            self.messages.append((set(level), message))

    real_get, real_online, real_cache = tiles._http_get, tiles.online_access, tiles.cache_dir
    cache = tempfile.mkdtemp()
    tiles._http_get, tiles.online_access, tiles.cache_dir = fake_get, lambda: True, lambda: cache
    try:
        # fetch() itself stops when cancelled.
        source = tiles.SOURCES_BY_KEY["USGS_IMAGERY"]
        cancel = threading.Event()
        try:
            tiles.fetch(source, (40.0, -88.4, 40.2, -88.2), 15,
                        progress=lambda done, _t: done >= 3 and cancel.set(), cancel=cancel)
            raise AssertionError("fetch wasn't cancelled")
        except tiles.Cancelled:
            pass

        bpy.context.scene.avl_osm_settings.bbox = "40.10, -88.24, 40.12, -88.22"
        settings = bpy.context.scene.geo_imagery_settings
        settings.source, settings.resolution, settings.patch_size = "USGS_IMAGERY", 2.0, 512
        source, split = area.current_split(bpy.context)

        def run_to_end(cancel_after=None):
            run = area.FetchRun(bpy.context, source, split, "", "OBJECT")
            run.start(threaded=True)
            deadline = time.time() + 120
            while not run.drain(bpy.context):
                if cancel_after is not None and run.patches_done >= cancel_after:
                    run.cancel.set()
                assert time.time() < deadline, "background fetch never ended"
                time.sleep(0.02)
            reports = Reports()
            return run, run.finish(bpy.context, reports), reports.messages

        run, result, messages = run_to_end()
        assert result == {"FINISHED"} and len(run.made) == split.count, (result, run.made, messages)

        tiles.cache_dir = lambda: tempfile.mkdtemp()  # so the second run downloads again
        run, result, messages = run_to_end(cancel_after=1)
        assert run.cancel.is_set() and 1 <= len(run.made) < split.count, (len(run.made), split.count)
        assert result == {"FINISHED"} and "Cancelled" in messages[-1][1], messages
    finally:
        tiles._http_get, tiles.online_access, tiles.cache_dir = real_get, real_online, real_cache
    return f"{split.count} patches in the background; cancelled after {len(run.made)}"


def area_tools():
    """Area from Camera on a rotated globe, the box maths at the
    antimeridian and poles, the outline, offline place search, and globe
    imagery objects sitting just above the sphere."""
    import math

    from mathutils import Euler, Vector

    tools = sys.modules[PKG + ".area_tools"]
    geo = sys.modules[PKG + ".geo_coord"]
    cs = bpy.context.scene.geo_coord_settings
    cs.coordinate_space = "GLOBE"
    R = cs.globe_radius

    # Box maths.
    assert tools.bbox_of_lonlats([(-88, 40), (-87, 41)]) == (40, -88, 41, -87)
    try:
        tools.bbox_of_lonlats([(179, 0), (-179, 1)])
        raise AssertionError("antimeridian box accepted")
    except RuntimeError as exc:
        assert "antimeridian" in str(exc)
    pole = tools.bbox_of_lonlats([(lon, 80) for lon in range(-180, 180, 10)])
    assert pole == (80, -180, 90, 180), pole

    # A camera looking straight down at 40N 88W, on a globe turned 30
    # degrees: the box is centered there either way.
    bpy.ops.object.apply_texture_from_raster.poll()  # globe module loaded
    root_mod = sys.modules[PKG + ".country_wireframes"]
    root = root_mod._ensure_globe_root_empty(bpy.context)
    cam = bpy.data.objects.new("SmokeCam", bpy.data.cameras.new("SmokeCam"))
    bpy.context.scene.collection.objects.link(cam)
    bpy.context.scene.camera = cam
    centers = []
    for turn in (0.0, 30.0):
        root.rotation_euler = Euler((0.0, 0.0, math.radians(turn)))
        bpy.context.view_layer.update()
        surface = root.matrix_world @ Vector(geo.latlon_to_xyz(40.0, -88.0, R))
        up = (surface - root.matrix_world.translation).normalized()
        cam.location = surface + up * (R * 0.05)
        cam.rotation_euler = up.to_track_quat("Z", "Y").to_euler()
        bpy.context.view_layer.update()
        assert bpy.ops.object.area_from_view(source="CAMERA") == {"FINISHED"}
        s, w, n, e = sys.modules[PKG + "._osm_safety_shared"].parse_bbox_text(
            bpy.context.scene.avl_osm_settings.bbox)
        centers.append(((s + n) / 2, (w + e) / 2))
        assert abs((s + n) / 2 - 40) < 0.5 and abs((w + e) / 2 + 88) < 0.5, (turn, s, w, n, e)
        # 320 km up, 50 mm lens, 16:9: about 130 km (1.2 degrees) north-south.
        assert 1.0 < n - s < 1.4 and 2.0 < e - w < 3.5, (s, w, n, e)
    root.rotation_euler = Euler((0.0, 0.0, 0.0))
    bpy.context.view_layer.update()

    # The outline runs along the box's edges, just above the globe.
    pts = tools.outline_points((40, -90, 42, -87), R, root.matrix_world)
    radii = [Vector(p).length / R - 1 for p in pts]
    lats = [math.degrees(math.asin(p[2] / Vector(p).length)) for p in pts]
    assert all(0 < r < 1e-3 for r in radii) and abs(min(lats) - 40) < 1e-4 and abs(max(lats) - 42) < 1e-4

    places = tools.search_offline("Champaign")
    assert places and abs(places[0][2][0] - 40.1) < 0.5, places[:1]

    # Globe imagery objects: just above the sphere everywhere (face centers
    # included), parented to the globe root, not GeoOverlayRoot.
    import numpy as np
    import rasterio
    from rasterio.transform import from_bounds

    fd, tif = tempfile.mkstemp(suffix=".tif")
    os.close(fd)
    with rasterio.open(tif, "w", driver="GTiff", width=4, height=4, count=3, dtype="uint8",
                       crs="EPSG:4326", transform=from_bounds(-95, 35, -85, 42, 4, 4)) as dst:
        dst.write(np.full((3, 4, 4), 100, np.uint8))
    assert bpy.ops.object.import_geotiff_extent(filepath=tif) == {"FINISHED"}
    obj = bpy.context.active_object
    assert obj.parent is root, obj.parent
    mesh = obj.data
    centers_r = [p.center.length / R - 1 for p in mesh.polygons]
    lift = max(v.co.length / R - 1 for v in mesh.vertices)
    assert min(centers_r) > 0 and lift < 2e-5, (min(centers_r), lift)
    return (f"camera box centered right on a turned globe; imagery {lift * 6371e3:.0f} m above "
            f"the globe (Overlay Offset is {cs.overlay_offset * 6371e3:.0f} m); "
            f"offline search found {places[0][0]}")


def place_search_network():
    tools = sys.modules[PKG + ".area_tools"]
    results = tools.search_nominatim("Champaign, Illinois")
    s, w, n, e = results[0][2]
    assert s < 40.11 < n and w < -88.24 < e, results[0]
    return f"{results[0][0][:50]}..."


def area_imagery_network():
    tiles = sys.modules[PKG + ".geo_tiles"]
    usgs = tiles.SOURCES_BY_KEY["USGS_IMAGERY"]
    assert tiles.has_tile_at(usgs, 40.1075, -88.2272, 16), "no USGS tile at UIUC"
    assert not tiles.has_tile_at(usgs, 48.8584, 2.2945, 16), "USGS tile in Paris"
    landsat = tiles.SOURCES_BY_KEY["LANDSAT_2000"]
    mosaic = tiles.fetch(landsat, (48.85, 2.28, 48.87, 2.31), 11)
    assert mosaic.missing == 0 and mosaic.rgba[..., :3].std() > 5, "blank Landsat imagery"
    return f"USGS covers UIUC, not Paris; Landsat 2000 over Paris {mosaic.rgba.shape[1]}x{mosaic.rgba.shape[0]}"


def height_layers():
    """A DEM used as Height: bump in the material, Geo Displace raising the
    globe at true scale times Exaggeration, the field following opacity
    and visibility, and the surface modifier operators."""
    import numpy as np
    import rasterio
    from rasterio.transform import from_bounds

    layers = sys.modules[PKG + ".geo_layers"]
    height = sys.modules[PKG + ".geo_height"]
    geo_raster = sys.modules[PKG + ".geo_raster"]
    scene = bpy.context.scene
    globe = bpy.data.objects["GeoReferenceGlobe"]
    for layer in scene.geo_layers:  # earlier checks' layers
        if layer.kind == "RASTER":
            layer.shown = False

    fd, path = tempfile.mkstemp(suffix=".tif")
    os.close(fd)
    with rasterio.open(path, "w", driver="GTiff", width=8, height=8, count=1, dtype="float32",
                       crs="EPSG:4326", transform=from_bounds(-50, -10, -30, 10, 8, 8)) as dst:
        dst.write(np.full((1, 8, 8), 2000.0, np.float32))
    _, _, _, entry = geo_raster.drape_raster(bpy.context, "SmokeDEM", path, geo_raster.read_geotiff(path),
                                             [globe], role="HEIGHT")
    uid = entry.uid
    material = globe.data.materials[0]
    bump = material.node_tree.nodes.get(layers.BUMP_NODE_NAME)
    assert bump is not None and bump.inputs["Height"].is_linked, "no bump from the stack's Height"

    scene.geo_height_settings.exaggeration = 100.0
    with bpy.context.temp_override(active_object=globe, object=globe):
        assert bpy.ops.geo.surface_modifier_add(kind="GEO_DISPLACE") == {"FINISHED"}
    radius = scene.geo_coord_settings.globe_radius
    lift = 2000.0 * 100.0 * radius / height.EARTH_RADIUS_M

    def radius_at(lon):
        import math

        mesh = globe.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
        target = (math.cos(math.radians(lon)), math.sin(math.radians(lon)), 0.0)
        best = max(mesh.vertices, key=lambda v: v.co.normalized().dot(target))
        value = best.co.length
        globe.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh_clear()
        return value

    assert abs(radius_at(-40) - (radius + lift)) < 1e-3, radius_at(-40)
    assert abs(radius_at(40) - radius) < 1e-4, radius_at(40)
    layers.find_layer(scene, uid).opacity = 0.5
    assert abs(radius_at(-40) - (radius + lift / 2)) < 1e-3, radius_at(-40)
    layers.find_layer(scene, uid).shown = False
    assert abs(radius_at(-40) - radius) < 1e-4, radius_at(-40)
    layers.find_layer(scene, uid).shown = True
    layers.find_layer(scene, uid).opacity = 1.0

    with bpy.context.temp_override(active_object=globe, object=globe):
        assert bpy.ops.geo.surface_modifier_add(kind="SMOOTH") == {"FINISHED"}
        assert bpy.ops.geo.surface_modifier_move(modifier="Smooth", direction="UP") == {"FINISHED"}
        assert globe.modifiers[0].name == "Smooth", [m.name for m in globe.modifiers]
        assert bpy.ops.geo.surface_modifier_remove(modifier="Smooth") == {"FINISHED"}
        assert bpy.ops.geo.surface_modifier_remove(modifier="Geo Displace") == {"FINISHED"}
    assert not globe.modifiers, [m.name for m in globe.modifiers]
    return f"globe raised {lift:.3f} units over the DEM at 100x; opacity, hiding and modifier ops right"


def lookdev_hooks():
    """Hand edits survive Apply Blue Marble and Globe Segments; scene values,
    the Globe Anchor and the driven Geo Sun."""
    import numpy as np
    from mathutils import Vector

    cw = sys.modules[PKG + ".country_wireframes"]
    lookdev = sys.modules[PKG + ".geo_lookdev"]
    scene = bpy.context.scene
    settings = scene.country_wireframe_settings

    image = bpy.data.images.new("smoke_globe", 8, 4)
    image.pixels.foreach_set(np.tile((0.2, 0.4, 0.8, 1.0), 32).astype(np.float32))
    path = os.path.join(tempfile.mkdtemp(), "globe.png")
    image.filepath_raw, image.file_format = path, "PNG"
    image.save()
    globe = cw._apply_texture_to_reference_globe(bpy.context, settings, path)
    material = globe.data.materials[0]
    bsdf = cw._principled_node(material)
    bsdf.inputs["Roughness"].default_value = 0.123
    note = material.node_tree.nodes.new("ShaderNodeRGB")
    note.name = "SmokeArtistNode"
    material.node_tree.links.new(note.outputs[0], bsdf.inputs["Emission Color"])
    cw._apply_texture_to_reference_globe(bpy.context, settings, path, clouds_image_path=path)
    assert globe.data.materials[0] is material
    assert abs(bsdf.inputs["Roughness"].default_value - 0.123) < 1e-6, "Blue Marble reset the material"
    assert material.node_tree.nodes.get("SmokeArtistNode") is not None, "Blue Marble removed a hand-made node"

    mesh = globe.data
    mesh["smoke_note"] = "kept"
    segments = settings.globe_segments
    settings.globe_segments = 24
    assert globe.data is mesh and mesh.get("smoke_note") == "kept", "Globe Segments replaced the mesh"
    settings.globe_segments = segments

    lookdev.publish_values(scene)
    radius = scene["geo_globe_radius"]
    assert radius > 0 and abs(scene["geo_units_per_meter"] - radius / 6_371_000.0) < 1e-12
    assert bpy.ops.geo.add_globe_anchor() == {"FINISHED"}
    assert abs(lookdev.find_anchor().scale[0] * max(globe.matrix_world.to_scale()) - radius) < 1e-6

    assert bpy.ops.geo.add_sun() == {"FINISHED"}
    sun_settings = scene.geo_sun_settings
    sun_settings.year, sun_settings.month, sun_settings.day, sun_settings.hour = 2026, 6, 21, 18.0
    depsgraph = bpy.context.evaluated_depsgraph_get()
    depsgraph.update()
    sun = sun_settings.sun.evaluated_get(depsgraph)
    toward = (sun.matrix_world.to_3x3() @ Vector((0, 0, 1))).normalized()
    expected = lookdev._unit(*lookdev.subsolar_point(2026, 6, 21, 18.0))
    root = bpy.data.objects.get("GeoGlobeRoot")
    if root is not None:
        expected = root.matrix_world.to_3x3() @ expected
    assert toward.dot(expected.normalized()) > 0.9999, toward
    published = Vector(scene.world.evaluated_get(depsgraph)["geo_sun_direction"])
    assert published.dot(toward) > 0.9999, published
    return f"hand edits kept; globe radius {radius:g}; sun overhead at 23.4N 89.7W on 2026-06-21 18:00 UTC"


def natural_earth():
    assert bpy.ops.object.refresh_geo_country_list() == {"FINISHED"}
    return f"{len(bpy.context.scene.country_wireframe_settings.country_items)} countries"


check("extension enabled", enabled)
check("bundled dependencies import", imports)
check("GeoJSON import", geojson_import)
check("GPX import", gpx_import)
check("constant-mass emission generator", emission_generator)
check("pair-names node group (nodebpy)", pair_names_node_group)
check("globe/flat node groups", globe_flat_node_groups)
check("GeoTIFF layer", geotiff_layer)
check("Layers list", layers_list)
check("Height layers and surface modifiers", height_layers)
check("Look dev hooks: hand edits kept, anchor, Geo Sun", lookdev_hooks)
check("Fill Polygons, GeoTIFF extent, Globe Segments", fill_extent_segments)
check("Area Imagery (fake tiles)", area_imagery)
check("Area Imagery patches (fake tiles)", area_imagery_patches)
check("Area Imagery in the background, cancelled (fake tiles)", area_imagery_background)
check("Area tools: from camera, outline, offline search, globe imagery lift", area_tools)
if NETWORK:
    check("Natural Earth country list (network)", natural_earth)
    check("Area Imagery sources (network)", area_imagery_network)
    check("Place search (network)", place_search_network)

print(f"\n{len(failures)} failure(s)" + (f": {', '.join(failures)}" if failures else ""))
sys.exit(1 if failures else 0)
