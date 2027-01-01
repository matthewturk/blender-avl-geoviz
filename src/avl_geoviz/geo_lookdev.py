"""Hooks for hand-made look development (atmosphere, clouds, night lights).

GeoViz places data; how the planet looks is up to the artist. This module
only publishes what a hand-made setup needs to stay in step with the data:

* Scene values, kept up to date once a second, readable by drivers
  (``scene["geo_globe_radius"]``) and by any shader through an Attribute
  node set to View Layer (which also finds scene properties). All are in
  world space:

  - geo_globe_radius: the reference globe's radius
  - geo_globe_center: its center
  - geo_units_per_meter: world units per real meter at true scale
  - geo_exaggeration: the Height panel's Exaggeration
  - geo_relief_scale: units per meter as height layers are drawn
    (units per meter times exaggeration)
  - geo_sun_direction (on the scene's World, driven by the Geo Sun's
    rotation, so it's right on every frame): unit vector toward the sun.
    Drivers read it as scene.world["geo_sun_direction"]

* The Globe Anchor: an empty at the globe's center, parented with the
  globe and scaled to its radius. Anything parented to it is in "globe
  radii": a sphere of radius 1.02 made as its child stays 2% above the
  surface whatever the globe's size. It carries the same values.

* The Geo Sun: a Sun light pointed from the date and time (UTC), at the
  subsolar point on the globe, or from the sky position at a chosen place
  on flat maps. Its rotation is driven (simple-expression drivers, no
  Python), so keyframing the time animates it in renders too.
"""

import datetime
import math

import bpy
from mathutils import Vector

from .country_wireframes import _AVLGISPanel

ANCHOR_NAME = "GeoGlobeAnchor"
SUN_NAME = "Geo Sun"
_ANCHOR_KEY = "avl_geoviz_globe_anchor"
EARTH_RADIUS_M = 6_371_000.0
VALUE_NAMES = ("geo_globe_radius", "geo_globe_center", "geo_units_per_meter", "geo_exaggeration",
               "geo_relief_scale", "geo_sun_direction")


# ---------------------------------------------------------------------------
#  Sun position
# ---------------------------------------------------------------------------

def _date(year, month, day):
    """A valid date, with the day clamped to the month's length."""
    import calendar

    month = min(max(month, 1), 12)
    last = calendar.monthrange(year, month)[1]
    return datetime.date(year, month, min(max(day, 1), last))


def subsolar_point(year, month, day, hour_utc):
    """(latitude, longitude) in degrees where the sun is overhead, from
    NOAA's low-precision solar equations (good to about 0.1 degree)."""
    n = _date(year, month, day).timetuple().tm_yday
    gamma = 2.0 * math.pi / 365.0 * (n - 1 + (hour_utc - 12.0) / 24.0)
    eqtime = 229.18 * (0.000075 + 0.001868 * math.cos(gamma) - 0.032077 * math.sin(gamma)
                       - 0.014615 * math.cos(2 * gamma) - 0.040849 * math.sin(2 * gamma))
    decl = (0.006918 - 0.399912 * math.cos(gamma) + 0.070257 * math.sin(gamma)
            - 0.006758 * math.cos(2 * gamma) + 0.000907 * math.sin(2 * gamma)
            - 0.002697 * math.cos(3 * gamma) + 0.00148 * math.sin(3 * gamma))
    lon = -15.0 * (hour_utc - 12.0 + eqtime / 60.0)
    lon = (lon + 180.0) % 360.0 - 180.0
    return math.degrees(decl), lon


def _unit(lat, lon):
    lat, lon = math.radians(lat), math.radians(lon)
    return Vector((math.cos(lat) * math.cos(lon), math.cos(lat) * math.sin(lon), math.sin(lat)))


def local_sun(lat, lon, sub_lat, sub_lon):
    """The sun's direction at (lat, lon) in local east/north/up axes, which
    are a flat map's X/Y/Z."""
    s = _unit(sub_lat, sub_lon)
    la, lo = math.radians(lat), math.radians(lon)
    east = Vector((-math.sin(lo), math.cos(lo), 0.0))
    north = Vector((-math.sin(la) * math.cos(lo), -math.sin(la) * math.sin(lo), math.cos(la)))
    up = _unit(lat, lon)
    return Vector((s.dot(east), s.dot(north), s.dot(up)))


def _globe_root():
    return bpy.data.objects.get("GeoGlobeRoot")


def _reference_globe():
    globe = bpy.data.objects.get("GeoReferenceGlobe")
    return globe if globe is not None and globe.type == "MESH" else None


def sun_direction(scene):
    """World-space unit vector toward the sun for the scene's settings."""
    s = scene.geo_sun_settings
    sub_lat, sub_lon = subsolar_point(s.year, s.month, s.day, s.hour)
    if scene.geo_coord_settings.coordinate_space == "GLOBE":
        d = _unit(sub_lat, sub_lon)
        root = _globe_root()
        if root is not None:
            d = root.matrix_world.to_3x3() @ d
    else:
        d = local_sun(s.latitude, s.longitude, sub_lat, sub_lon)
    return d.normalized()


FRAME_NAME = "Geo Sun Frame"
_FRAME_KEY = "avl_geoviz_sun_frame"

# NOAA's solar equations as driver "simple expressions" (no Python needed,
# so they work with script auto-run off, in renders and on farms). d is the
# day of the year, h the hour (UTC); G is the fractional-year angle. The
# declination drops NOAA's two smallest terms (under 0.2 degree) to fit a
# driver expression's 256 characters.
_G = "((d+h/24-1.5)*.0172142)"
SUN_PITCH_EXPRESSION = (
    "pi/2-(.006918-.399912*cos(G)+.070257*sin(G)-.006758*cos(2*G)+.000907*sin(2*G))"
).replace("G", _G)
SUN_TURN_EXPRESSION = (
    "radians(-15*(h-12+3.81967*(.000075+.001868*cos(G)-.032077*sin(G)"
    "-.014615*cos(2*G)-.040849*sin(2*G))))"
).replace("G", _G)


def _sun_frame(scene):
    """The empty the Geo Sun is parented to: the globe's own frame (it
    follows the Globe Root) on the globe, or the local east/north/up frame
    at Latitude/Longitude on flat maps. The sun's driven rotation is
    subsolar latitude/longitude in that frame."""
    from .country_wireframes import _ensure_globe_root_empty, _parent_to_globe_root

    frame = next((o for o in bpy.data.objects if o.get(_FRAME_KEY)), None)
    if frame is None:
        frame = bpy.data.objects.new(FRAME_NAME, None)
        frame[_FRAME_KEY] = True
        frame.empty_display_type = "ARROWS"
        sun = scene.geo_sun_settings.sun
        collections = sun.users_collection if sun is not None else ()
        (collections[0] if collections else scene.collection).objects.link(frame)
    s = scene.geo_sun_settings
    from mathutils import Matrix

    if scene.geo_coord_settings.coordinate_space == "GLOBE":
        root = _ensure_globe_root_empty(bpy.context)
        if frame.parent is not root:
            _parent_to_globe_root(frame, root)
        if frame.matrix_basis != Matrix.Identity(4):
            frame.matrix_basis.identity()
    else:
        if frame.parent is not None:
            frame.parent = None
        la, lo = math.radians(s.latitude), math.radians(s.longitude)
        east = Vector((-math.sin(lo), math.cos(lo), 0.0))
        north = Vector((-math.sin(la) * math.cos(lo), -math.sin(la) * math.sin(lo), math.cos(la)))
        up = _unit(s.latitude, s.longitude)
        # Rows map globe (Earth-fixed) axes to the map's east/north/up.
        basis = Matrix((east, north, up)).to_4x4()
        if any(abs(a - b) > 1e-9 for row_a, row_b in zip(frame.matrix_basis, basis) for a, b in zip(row_a, row_b)):
            frame.matrix_basis = basis
    return frame


def _driver(owner, path, index, expression, variables):
    owner.driver_remove(path, index)
    driver = owner.driver_add(path, index).driver
    driver.type = "SCRIPTED"
    for name, id_type, target, data_path in variables:
        var = driver.variables.new()
        var.name = name
        var.type = "SINGLE_PROP"
        var.targets[0].id_type = id_type
        var.targets[0].id = target
        var.targets[0].data_path = data_path
    driver.expression = expression
    return driver


def apply_sun(scene):
    """Parent the Geo Sun to its frame and drive its rotation from the
    scene's date and time, and geo_sun_direction from the sun."""
    s = scene.geo_sun_settings
    sun = s.sun
    if sun is None:
        return
    s.day_of_year = _date(s.year, s.month, s.day).timetuple().tm_yday
    frame = _sun_frame(scene)
    if sun.parent is not frame:
        sun.parent = frame
        sun.matrix_parent_inverse.identity()
    sun.location = (0.0, 0.0, 0.0)
    sun.rotation_mode = "XYZ"
    variables = (("d", "SCENE", scene, "geo_sun_settings.day_of_year"),
                 ("h", "SCENE", scene, "geo_sun_settings.hour"))
    # A Sun light shines down its -Z. Turning +Z by (90 deg - latitude)
    # about Y, then by longitude about Z, points it at the subsolar point.
    rotation = sun.rotation_euler
    rotation[0] = 0.0
    _driver(sun, "rotation_euler", 1, SUN_PITCH_EXPRESSION, variables)
    _driver(sun, "rotation_euler", 2, SUN_TURN_EXPRESSION, variables)
    # The direction is driven on the World, not the scene: the sun's own
    # drivers read the scene, so scene drivers reading the sun would make a
    # dependency cycle. Shaders still find it (View Layer attributes look in
    # the view layer, the scene, then the world), as long as the scene has
    # no value of its own to hide it.
    world = _world(scene)
    if "geo_sun_direction" in scene:
        del scene["geo_sun_direction"]
    if "geo_sun_direction" not in world:
        world["geo_sun_direction"] = (0.0, 0.0, 1.0)
    for index in range(3):
        _driver(world, '["geo_sun_direction"]', index, "z",
                # RNA paths index matrices column first: [2][i] is
                # component i of the sun's Z axis.
                (("z", "OBJECT", sun, f"matrix_world[2][{index}]"),))
    sun.update_tag(refresh={"OBJECT"})


def _world(scene):
    if scene.world is None:
        scene.world = bpy.data.worlds.new("World")
    return scene.world


def _remove_sun_drivers(scene, sun):
    if sun is not None:
        for index in (1, 2):
            sun.driver_remove("rotation_euler", index)
    world = scene.world
    if world is not None and "geo_sun_direction" in world:
        for index in range(3):
            world.driver_remove('["geo_sun_direction"]', index)
        del world["geo_sun_direction"]


def _sun_changed(self, context):
    scene = context.scene
    previous = bpy.data.objects.get(self.get("_previous_sun", ""))
    if previous is not None and previous is not self.sun:
        _remove_sun_drivers(scene, previous)
    self["_previous_sun"] = self.sun.name if self.sun is not None else ""
    if self.sun is None:
        _remove_sun_drivers(scene, None)
    apply_sun(scene)


class GeoSunSettings(bpy.types.PropertyGroup):
    sun: bpy.props.PointerProperty(
        name="Sun", type=bpy.types.Object,
        description="The Sun light pointed by date and time",
        poll=lambda _self, obj: obj.type == "LIGHT",
        update=_sun_changed,
    )
    year: bpy.props.IntProperty(name="Year", default=2026, min=1900, max=2200, update=_sun_changed)
    month: bpy.props.IntProperty(name="Month", default=3, min=1, max=12, update=_sun_changed)
    day: bpy.props.IntProperty(name="Day", default=20, min=1, max=31, update=_sun_changed)
    day_of_year: bpy.props.IntProperty(
        name="Day of Year", description="Set from the date; read by the sun's drivers",
        default=79, min=1, max=366, options={"HIDDEN"},
    )
    hour: bpy.props.FloatProperty(
        name="Time (UTC)", description="Hours after midnight UTC; keyframe it to move the sun",
        default=12.0, min=0.0, max=24.0, update=_sun_changed,
    )
    latitude: bpy.props.FloatProperty(
        name="Latitude", description="Flat maps: where the sky position is taken",
        default=40.11, min=-90.0, max=90.0, update=_sun_changed,
    )
    longitude: bpy.props.FloatProperty(
        name="Longitude", description="Flat maps: where the sky position is taken",
        default=-88.24, min=-180.0, max=180.0, update=_sun_changed,
    )


# ---------------------------------------------------------------------------
#  Published values and the anchor
# ---------------------------------------------------------------------------

def _local_radius(globe, scene):
    radius = globe.get("geo_radius")
    if radius is None:
        vertices = globe.data.vertices
        radius = max((v.co.length for v in vertices[:64]), default=0.0) or scene.geo_coord_settings.globe_radius
    return float(radius)


def _globe_radius_center(scene=None):
    """World-space radius and center of the reference globe (0, origin
    without one)."""
    scene = scene or bpy.context.scene
    globe = _reference_globe()
    if globe is None:
        return 0.0, Vector()
    local = _local_radius(globe, scene)
    scale = max(globe.matrix_world.to_scale())
    return local * scale, globe.matrix_world.translation.copy()


def _set(owner, key, value):
    current = owner.get(key)
    if current is not None and (tuple(current) if hasattr(current, "__len__") else current) == value:
        return False
    owner[key] = value
    return True


def publish_values(scene):
    """Write the scene values (and the anchor's) if they changed."""
    radius, center = _globe_radius_center(scene)
    height = getattr(scene, "geo_height_settings", None)
    exaggeration = height.exaggeration if height is not None else 1.0
    upm = radius / EARTH_RADIUS_M
    values = {
        "geo_globe_radius": radius,
        "geo_globe_center": tuple(center),
        "geo_units_per_meter": upm,
        "geo_exaggeration": exaggeration,
        "geo_relief_scale": upm * exaggeration,
    }
    changed = False
    for key, value in values.items():
        changed |= _set(scene, key, value)
    if scene.geo_sun_settings.sun is not None:
        _sun_frame(scene)  # follows the globe/flat switch
    anchor = find_anchor()
    if anchor is not None:
        for key, value in values.items():
            _set(anchor, key, value)
        globe = _reference_globe()
        if globe is not None:
            local = _local_radius(globe, scene)
            if tuple(anchor.scale) != (local, local, local):
                anchor.scale = (local, local, local)
    if changed:
        scene.update_tag()
    return changed


def find_anchor():
    return next((o for o in bpy.data.objects if o.get(_ANCHOR_KEY)), None)


def _poll():
    try:
        for scene in bpy.data.scenes:
            if hasattr(scene, "geo_sun_settings"):
                publish_values(scene)
    except (AttributeError, ReferenceError):
        pass  # mid-load or unregistered
    return 1.0


# ---------------------------------------------------------------------------
#  Operators
# ---------------------------------------------------------------------------

def _reference_collection(context):
    from .country_wireframes import _get_or_create_collection

    root = _get_or_create_collection(context.scene.collection, "Geo Wireframes")
    return _get_or_create_collection(root, "Geo Reference")


class GEO_OT_add_globe_anchor(bpy.types.Operator):
    bl_idname = "geo.add_globe_anchor"
    bl_label = "Add Globe Anchor"
    bl_description = (
        "Add an empty at the globe's center, scaled to its radius. Parent an "
        "atmosphere shell or cloud layer to it: a child sphere of radius 1.02 "
        "stays 2% above the surface"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _reference_globe() is not None and find_anchor() is None

    def execute(self, context):
        from .country_wireframes import _ensure_globe_root_empty, _parent_to_globe_root

        anchor = bpy.data.objects.new(ANCHOR_NAME, None)
        anchor[_ANCHOR_KEY] = True
        anchor.empty_display_type = "SPHERE"
        anchor.empty_display_size = 1.0
        _reference_collection(context).objects.link(anchor)
        _parent_to_globe_root(anchor, _ensure_globe_root_empty(context))
        anchor.location = _reference_globe().location
        anchor.lock_scale = (True, True, True)
        publish_values(context.scene)
        self.report({"INFO"}, f"Added {anchor.name}; parent look-dev objects to it")
        return {"FINISHED"}


class GEO_OT_add_sun(bpy.types.Operator):
    bl_idname = "geo.add_sun"
    bl_label = "Add Geo Sun"
    bl_description = "Add a Sun light pointed from the date and time, set to now (UTC)"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        scene = context.scene
        settings = scene.geo_sun_settings
        light = bpy.data.lights.new(SUN_NAME, "SUN")
        sun = bpy.data.objects.new(SUN_NAME, light)
        _reference_collection(context).objects.link(sun)
        now = datetime.datetime.now(datetime.timezone.utc)
        settings.year, settings.month, settings.day = now.year, now.month, now.day
        settings.hour = round(now.hour + now.minute / 60.0, 2)
        settings.sun = sun  # points it
        publish_values(scene)
        return {"FINISHED"}


class GEO_OT_sun_now(bpy.types.Operator):
    bl_idname = "geo.sun_now"
    bl_label = "Now"
    bl_description = "Set the date and time to now (UTC)"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        s = context.scene.geo_sun_settings
        now = datetime.datetime.now(datetime.timezone.utc)
        s.year, s.month, s.day = now.year, now.month, now.day
        s.hour = round(now.hour + now.minute / 60.0, 2)
        return {"FINISHED"}


# ---------------------------------------------------------------------------
#  UI
# ---------------------------------------------------------------------------

class VIEW3D_PT_geo_lookdev(_AVLGISPanel, bpy.types.Panel):
    bl_label = "Look Dev Hooks"
    bl_idname = "VIEW3D_PT_geo_lookdev"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        scene = context.scene

        box = layout.box()
        box.label(text="Scene values (world space)", icon="DRIVER")
        col = box.column(align=True)
        for key in VALUE_NAMES:
            value = scene.get(key)
            if value is None and scene.world is not None:
                value = scene.world.get(key)
            if value is None:
                continue
            if hasattr(value, "__len__"):
                text = ", ".join(f"{v:.3g}" for v in value)
            else:
                text = f"{value:.6g}"
            row = col.row()
            row.label(text=key)
            row.label(text=text)
        box.label(text='Drivers: scene["geo_globe_radius"]')
        box.label(text="Shaders: Attribute node, type View Layer")

        anchor = find_anchor()
        if anchor is None:
            layout.operator("geo.add_globe_anchor", icon="EMPTY_DATA")
        else:
            layout.label(text=f"Anchor: {anchor.name} (1 = globe radius)", icon="EMPTY_DATA")

        box = layout.box()
        settings = scene.geo_sun_settings
        if settings.sun is None:
            row = box.row(align=True)
            row.operator("geo.add_sun", icon="LIGHT_SUN")
            row.prop(settings, "sun", text="")
            return
        box.prop(settings, "sun")
        row = box.row(align=True)
        row.prop(settings, "year", text="")
        row.prop(settings, "month", text="")
        row.prop(settings, "day", text="")
        row = box.row(align=True)
        row.prop(settings, "hour")
        row.operator("geo.sun_now", text="", icon="TIME")
        col = box.column(align=True)
        if scene.geo_coord_settings.coordinate_space != "GLOBE":
            col.label(text="Sky position at:")
        else:
            col.label(text="Sun elevation at:")
        row = col.row(align=True)
        row.prop(settings, "latitude")
        row.prop(settings, "longitude")
        sub_lat, sub_lon = subsolar_point(settings.year, settings.month, settings.day, settings.hour)
        elevation = math.degrees(math.asin(max(-1.0, min(1.0, local_sun(
            settings.latitude, settings.longitude, sub_lat, sub_lon).z))))
        box.label(text=f"Overhead at {sub_lat:.1f}, {sub_lon:.1f}; {elevation:.1f} deg up there")


CLASSES = (
    GeoSunSettings,
    GEO_OT_add_globe_anchor,
    GEO_OT_add_sun,
    GEO_OT_sun_now,
    VIEW3D_PT_geo_lookdev,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.geo_sun_settings = bpy.props.PointerProperty(type=GeoSunSettings)
    if not bpy.app.timers.is_registered(_poll):
        bpy.app.timers.register(_poll, first_interval=1.0, persistent=True)


def unregister():
    if bpy.app.timers.is_registered(_poll):
        bpy.app.timers.unregister(_poll)
    del bpy.types.Scene.geo_sun_settings
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
