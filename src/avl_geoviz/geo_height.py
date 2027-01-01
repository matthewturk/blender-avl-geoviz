"""Height layers and the layer surfaces' modifier stack.

A raster layer used as Height (geo_layers.GeoLayer.role) raises the layer
surfaces in two ways that share one Exaggeration:

* Bump: the "Geo Layers" stack's Height output drives a Bump node in front
  of each surface material's Normal, so relief shades everywhere, EEVEE
  and the viewport included, with no geometry change.
* Displacement: a "Geo Displace" Geometry Nodes modifier moves the
  surface's points. Geometry Nodes can't run shader groups, so the visible
  height layers are mirrored into the "Geo Height Field" Geometry Nodes
  group (rebuilt with the stack). Geo Displace stores how far it moved each
  point (geo_height_applied), and the stack subtracts that from the bump
  height: on a displaced surface the bump only adds detail finer than the
  mesh, so relief isn't shaded twice.

Heights are true scale: 1 m of elevation is radius / 6,371 km on the globe
and the flat map's own meters per degree of latitude on flat objects, so
an Exaggeration of 1 is the real relief.

The Surface Modifiers panel edits the modifier stack of the layer surfaces
(all of them at once, or just one): Geo Displace, Subdivision, Smooth,
Displace and any Geometry Nodes modifier group.
"""

import bpy

from . import geo_layers, geo_raster
from .country_wireframes import _AVLGISPanel

FIELD_GROUP_NAME = "Geo Height Field"
DISPLACE_GROUP_NAME = "Geo Displace"
APPLIED_ATTRIBUTE = "geo_height_applied"
_FIELD_KEY = "avl_geoviz_height_field"
_DISPLACE_KEY = "avl_geoviz_displace"
_DISPLACE_VERSION = 1

EARTH_RADIUS_M = 6_371_000.0
METERS_PER_DEGREE_LAT = 111_320.0


# ---------------------------------------------------------------------------
#  Settings
# ---------------------------------------------------------------------------

def _set_value_node(group, name, value):
    if group is None:
        return
    node = group.nodes.get(name)
    if node is not None:
        node.outputs[0].default_value = value


def _exaggeration_changed(self, context):
    scene = context.scene
    _set_value_node(geo_layers.stack_group(scene, create=False), "Exaggeration", self.exaggeration)
    _set_value_node(field_group(create=False), "Exaggeration", self.exaggeration)


def _bump_changed(self, context):
    for obj in geo_layers.surfaces(context.scene):
        for material in geo_layers._surface_materials(obj):
            bump = material.node_tree.nodes.get(geo_layers.BUMP_NODE_NAME) if material.node_tree else None
            if bump is not None:
                bump.inputs["Strength"].default_value = self.bump_strength


def _clamp_changed(_self, context):
    geo_layers.rebuild_stack(context.scene)


class GeoHeightSettings(bpy.types.PropertyGroup):
    exaggeration: bpy.props.FloatProperty(
        name="Exaggeration",
        description=(
            "Vertical exaggeration of every height layer, for bump and "
            "displacement alike. 1 is true scale"
        ),
        default=1.0,
        min=0.0,
        soft_max=200.0,
        update=_exaggeration_changed,
    )
    bump_strength: bpy.props.FloatProperty(
        name="Bump",
        description="Strength of the shaded relief (0 turns bump off; displacement isn't affected)",
        default=1.0,
        min=0.0,
        max=1.0,
        subtype="FACTOR",
        update=_bump_changed,
    )
    clamp_sea_level: bpy.props.BoolProperty(
        name="Clamp at Sea Level",
        description="Treat heights below 0 m as 0 (flat oceans)",
        default=False,
        update=_clamp_changed,
    )
    all_surfaces: bpy.props.BoolProperty(
        name="All Surfaces",
        description="Add, remove, reorder and toggle modifiers on every layer surface at once",
        default=True,
    )


# ---------------------------------------------------------------------------
#  Units
# ---------------------------------------------------------------------------

def units_per_meter(obj, scene):
    """Blender units (in *obj*'s own space) per meter of elevation."""
    if obj.get("geo_lonlat_flat"):
        scale = obj.get("geo_lonlat_scale")
        return abs(scale[1]) / METERS_PER_DEGREE_LAT if scale is not None else 0.0
    return scene.geo_coord_settings.globe_radius / EARTH_RADIUS_M


def _set_if_changed(owner, key, value):
    current = owner.get(key)
    if current is None:
        changed = True
    elif hasattr(current, "__len__"):
        changed = tuple(current) != tuple(value)
    else:
        changed = current != value
    if changed:
        owner[key] = value
    return changed


def stamp_units(obj, scene):
    """The geo_units_per_meter the stack's Attribute node reads."""
    if _set_if_changed(obj, "geo_units_per_meter", units_per_meter(obj, scene)):
        obj.update_tag()


# ---------------------------------------------------------------------------
#  Node-building helpers (Math and Vector Math work in both tree types)
# ---------------------------------------------------------------------------

_link_or_set = geo_layers._link_or_set
_op = geo_layers._op
_mix = geo_layers._mix


def _vop(nodes, links, operation, location, *args):
    node = nodes.new("ShaderNodeVectorMath")
    node.operation = operation
    node.location = location
    inputs = [s for s in node.inputs if s.enabled]
    for socket, value in zip(inputs, args):
        _link_or_set(links, value, socket)
    return node.outputs["Value"] if operation in {"LENGTH", "DOT_PRODUCT", "DISTANCE"} else node.outputs["Vector"]


def _vmix(nodes, links, location, factor, a, b):
    node = nodes.new("ShaderNodeMix")
    node.data_type = "VECTOR"
    node.location = location
    _link_or_set(links, factor, geo_raster._socket(node.inputs, "Factor_Float"))
    _link_or_set(links, a, geo_raster._socket(node.inputs, "A_Vector"))
    _link_or_set(links, b, geo_raster._socket(node.inputs, "B_Vector"))
    return geo_raster._socket(node.outputs, "Result_Vector")


def _raster_uv(nodes, links, lonlat, bounds, x, y):
    """Geo Raster UV's math, inline: (uv, inside) for *bounds*."""
    west, south, east, north = bounds
    sep = nodes.new("ShaderNodeSeparateXYZ")
    sep.location = (x, y)
    links.new(lonlat, sep.inputs[0])
    d_lon = _op(nodes, links, "SUBTRACT", (x + 150, y), sep.outputs["X"], west)
    wrapped = _op(nodes, links, "WRAP", (x + 300, y), d_lon, 360.0, 0.0)
    u = _op(nodes, links, "DIVIDE", (x + 450, y), wrapped, (east - west) or 1.0)
    d_lat = _op(nodes, links, "SUBTRACT", (x + 150, y - 150), sep.outputs["Y"], south)
    v = _op(nodes, links, "DIVIDE", (x + 300, y - 150), d_lat, (north - south) or 1.0)
    uv = nodes.new("ShaderNodeCombineXYZ")
    uv.location = (x + 600, y)
    links.new(u, uv.inputs["X"])
    links.new(v, uv.inputs["Y"])
    u_in = _op(nodes, links, "LESS_THAN", (x + 600, y - 150), u, 1.0)
    v_lo = _op(nodes, links, "GREATER_THAN", (x + 450, y - 300), v, 0.0)
    v_hi = _op(nodes, links, "LESS_THAN", (x + 450, y - 450), v, 1.0)
    inside = _op(nodes, links, "MULTIPLY", (x + 750, y - 300),
                 _op(nodes, links, "MULTIPLY", (x + 600, y - 300), v_lo, v_hi), u_in)
    return uv.outputs[0], inside


# ---------------------------------------------------------------------------
#  Geo Height Field (Geometry Nodes copy of the height layers)
# ---------------------------------------------------------------------------

def field_group(create=True):
    group = next((g for g in bpy.data.node_groups if g.get(_FIELD_KEY)), None)
    if group is None and create:
        group = bpy.data.node_groups.new(FIELD_GROUP_NAME, "GeometryNodeTree")
        group[_FIELD_KEY] = True
        group.description = (
            "Elevation in meters (exaggerated) at a longitude/latitude, from the "
            "visible height layers in AVL GeoViz's Layers list. Rebuilt with the list"
        )
        group.interface.new_socket(name="Lon Lat", in_out="INPUT", socket_type="NodeSocketVector")
        group.interface.new_socket(name="Height", in_out="OUTPUT", socket_type="NodeSocketFloat")
    return group


def rebuild_field(scene):
    """Mirror the visible height layers (bottom first) into Geo Height
    Field. Made only once a height layer exists."""
    group = field_group(create=geo_layers.has_height_layers(scene))
    if group is None:
        return
    settings = scene.geo_height_settings
    nodes, links = group.nodes, group.links
    nodes.clear()
    gin = nodes.new("NodeGroupInput")
    gin.location = (-400, 0)
    height = 0.0
    y = 0
    for layer in reversed(geo_layers._raster_layers(scene)):
        if layer.role != "HEIGHT" or not layer.raster_visible:
            continue
        for index, member in enumerate(layer.members):
            image = bpy.data.images.get(member.group.name[len(geo_raster.LAYER_GROUP_PREFIX):]) \
                if member.group else None
            if image is None or "geo_bounds" not in image:
                continue
            uv, inside = _raster_uv(nodes, links, gin.outputs["Lon Lat"], tuple(image["geo_bounds"]), 0, y)
            tex = nodes.new("GeometryNodeImageTexture")
            tex.location = (900, y)
            tex.interpolation = "Linear"
            tex.extension = "CLIP"
            tex.inputs["Image"].default_value = image
            links.new(uv, tex.inputs["Vector"])
            sep = nodes.new("FunctionNodeSeparateColor")
            sep.location = (1100, y)
            links.new(tex.outputs["Color"], sep.inputs["Color"])
            value = _op(nodes, links, "MULTIPLY_ADD", (1300, y), sep.outputs["Red"],
                        layer.height_scale, layer.height_offset)
            mask = _op(nodes, links, "MULTIPLY", (1100, y - 200), inside, tex.outputs["Alpha"])
            factor = _op(nodes, links, "MULTIPLY", (1300, y - 200), mask, layer.opacity,
                         name=f"{geo_layers._member_node_name(layer, index)}:op")
            height = _mix(nodes, links, "FLOAT", (1500, y), factor, height, value)
            y -= 700

    if settings.clamp_sea_level:
        height = _op(nodes, links, "MAXIMUM", (1700, 0), height, 0.0)
    exaggeration = nodes.new("ShaderNodeValue")
    exaggeration.name = exaggeration.label = "Exaggeration"
    exaggeration.location = (1700, -200)
    exaggeration.outputs[0].default_value = settings.exaggeration
    out = _op(nodes, links, "MULTIPLY", (1900, 0), height, exaggeration.outputs[0])
    gout = nodes.new("NodeGroupOutput")
    gout.location = (2100, 0)
    links.new(out, gout.inputs["Height"])


def set_field_opacity(scene, layer):
    group = field_group(create=False)
    if group is None:
        return
    for index in range(len(layer.members)):
        node = group.nodes.get(f"{geo_layers._member_node_name(layer, index)}:op")
        if node is not None:
            node.inputs[1].default_value = layer.opacity


# ---------------------------------------------------------------------------
#  Geo Displace (the modifier group)
# ---------------------------------------------------------------------------

def displace_group():
    group = next((g for g in bpy.data.node_groups if g.get(_DISPLACE_KEY) == _DISPLACE_VERSION), None)
    if group is not None:
        return group
    group = bpy.data.node_groups.new(DISPLACE_GROUP_NAME, "GeometryNodeTree")
    group[_DISPLACE_KEY] = _DISPLACE_VERSION
    group.is_modifier = True
    group.description = (
        "Raise a layer surface by AVL GeoViz's height layers: along the "
        "radius on the globe, along Z on flat maps"
    )
    iface = group.interface
    iface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    detail = iface.new_socket(name="Detail", in_out="INPUT", socket_type="NodeSocketInt")
    detail.default_value, detail.min_value, detail.max_value = 0, 0, 6
    detail.description = "Subdivide before displacing, keeping globe surfaces round"
    hidden = (
        ("Units per Meter", "NodeSocketFloat", 0.0),
        ("Flat", "NodeSocketBool", False),
        ("LonLat Scale", "NodeSocketVector", (1.0, 1.0, 1.0)),
        ("LonLat Offset", "NodeSocketVector", (0.0, 0.0, 0.0)),
    )
    for name, socket_type, default in hidden:
        socket = iface.new_socket(name=name, in_out="INPUT", socket_type=socket_type)
        socket.default_value = default
        socket.description = "Set by AVL GeoViz from the object; don't edit"
    iface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    nodes, links = group.nodes, group.links
    gin = nodes.new("NodeGroupInput")
    gin.location = (-1200, 0)

    # Keep each point's distance from the center through the subdivision,
    # so a subdivided globe stays round.
    position = nodes.new("GeometryNodeInputPosition")
    position.location = (-1200, -300)
    store = nodes.new("GeometryNodeStoreNamedAttribute")
    store.data_type = "FLOAT"
    store.domain = "POINT"
    store.location = (-900, 0)
    store.inputs["Name"].default_value = "geo_base_radius"
    links.new(gin.outputs["Geometry"], store.inputs["Geometry"])
    links.new(_vop(nodes, links, "LENGTH", (-1050, -300), position.outputs["Position"]), store.inputs["Value"])
    subdivide = nodes.new("GeometryNodeSubdivideMesh")
    subdivide.location = (-700, 0)
    links.new(store.outputs["Geometry"], subdivide.inputs["Mesh"])
    links.new(gin.outputs["Detail"], subdivide.inputs["Level"])

    pos = nodes.new("GeometryNodeInputPosition")
    pos.location = (-900, -500)
    p = pos.outputs["Position"]
    radius = nodes.new("GeometryNodeInputNamedAttribute")
    radius.data_type = "FLOAT"
    radius.location = (-900, -650)
    radius.inputs["Name"].default_value = "geo_base_radius"
    radial = _vop(nodes, links, "NORMALIZE", (-700, -500), p)
    globe_base = _vop(nodes, links, "SCALE", (-500, -500), radial, radius.outputs["Attribute"])

    # Lon/lat of the point, like the Geo LonLat shader group.
    sep = nodes.new("ShaderNodeSeparateXYZ")
    sep.location = (-700, -800)
    links.new(p, sep.inputs[0])
    lon = _op(nodes, links, "DEGREES", (-350, -750), _op(nodes, links, "ARCTAN2", (-500, -750),
                                                          sep.outputs["Y"], sep.outputs["X"]))
    xy = nodes.new("ShaderNodeCombineXYZ")
    xy.location = (-500, -900)
    links.new(sep.outputs["X"], xy.inputs["X"])
    links.new(sep.outputs["Y"], xy.inputs["Y"])
    xy_len = _vop(nodes, links, "LENGTH", (-350, -900), xy.outputs[0])
    lat = _op(nodes, links, "DEGREES", (-200, -850),
              _op(nodes, links, "ARCTAN2", (-250, -850), sep.outputs["Z"], xy_len))
    globe_ll = nodes.new("ShaderNodeCombineXYZ")
    globe_ll.location = (-50, -800)
    links.new(lon, globe_ll.inputs["X"])
    links.new(lat, globe_ll.inputs["Y"])
    flat_ll = _vop(nodes, links, "MULTIPLY", (-50, -1050),
                   _vop(nodes, links, "DIVIDE", (-200, -1050),
                        _vop(nodes, links, "SUBTRACT", (-350, -1050), p, gin.outputs["LonLat Offset"]),
                        gin.outputs["LonLat Scale"]),
                   (1.0, 1.0, 0.0))
    lonlat = _vmix(nodes, links, (150, -900), gin.outputs["Flat"], globe_ll.outputs[0], flat_ll)

    field = nodes.new("GeometryNodeGroup")
    field.node_tree = field_group()
    field.location = (350, -900)
    links.new(lonlat, field.inputs["Lon Lat"])
    lift = _op(nodes, links, "MULTIPLY", (550, -900), field.outputs["Height"], gin.outputs["Units per Meter"])

    direction = _vmix(nodes, links, (350, -500), gin.outputs["Flat"], radial, (0.0, 0.0, 1.0))
    base = _vmix(nodes, links, (350, -300), gin.outputs["Flat"], globe_base, p)
    moved = _vop(nodes, links, "ADD", (750, -400), base,
                 _vop(nodes, links, "SCALE", (600, -500), direction, lift))

    set_pos = nodes.new("GeometryNodeSetPosition")
    set_pos.location = (900, 0)
    links.new(subdivide.outputs["Mesh"], set_pos.inputs["Geometry"])
    links.new(moved, set_pos.inputs["Position"])

    # How far each point moved, for the stack to take out of the bump.
    # Captured before Set Position, so it's evaluated at the old position.
    applied = nodes.new("GeometryNodeStoreNamedAttribute")
    applied.data_type = "FLOAT"
    applied.domain = "POINT"
    applied.location = (700, 0)
    applied.inputs["Name"].default_value = APPLIED_ATTRIBUTE
    links.new(subdivide.outputs["Mesh"], applied.inputs["Geometry"])
    links.new(lift, applied.inputs["Value"])
    links.new(applied.outputs["Geometry"], set_pos.inputs["Geometry"])

    cleanup = nodes.new("GeometryNodeRemoveAttribute")
    cleanup.location = (1100, 0)
    cleanup.inputs["Name"].default_value = "geo_base_radius"
    links.new(set_pos.outputs["Geometry"], cleanup.inputs["Geometry"])
    gout = nodes.new("NodeGroupOutput")
    gout.location = (1300, 0)
    links.new(cleanup.outputs["Geometry"], gout.inputs["Geometry"])
    return group


def is_displace_modifier(mod):
    return mod.type == "NODES" and mod.node_group is not None and mod.node_group.get(_DISPLACE_KEY)


def _socket_ids(group):
    return {
        item.name: item.identifier for item in group.interface.items_tree
        if item.item_type == "SOCKET" and item.in_out == "INPUT"
    }


def _input_slot(mod, identifier):
    """A Geometry Nodes modifier input: Blender 5.2+ keeps them as
    mod.properties.inputs.<identifier>.value, older versions as ID
    properties mod[identifier]. Returns (owner, key) for get/set."""
    props = getattr(mod, "properties", None)
    inputs = getattr(props, "inputs", None)
    if inputs is not None:
        slot = getattr(inputs, identifier, None)  # Geometry inputs have no value
        return (slot, "value") if hasattr(slot, "value") else (None, None)
    try:
        return (mod, identifier) if identifier in mod.keys() else (None, None)
    except TypeError:
        return None, None


def get_input(mod, identifier):
    owner, key = _input_slot(mod, identifier)
    if owner is None:
        return None
    return owner[key] if isinstance(owner, bpy.types.Modifier) else getattr(owner, key)


def set_input(mod, identifier, value):
    """Set a modifier input if it differs. Returns True if it changed."""
    owner, key = _input_slot(mod, identifier)
    if owner is None:
        return False
    current = get_input(mod, identifier)
    if current is not None:
        same = tuple(current) == tuple(value) if hasattr(value, "__len__") else current == value
        if same:
            return False
    if isinstance(owner, bpy.types.Modifier):
        owner[key] = value
    else:
        setattr(owner, key, value)
    return True


def draw_input(layout, mod, identifier, text):
    owner, key = _input_slot(mod, identifier)
    if owner is None:
        return
    layout.prop(owner, key if not isinstance(owner, bpy.types.Modifier) else f'["{key}"]', text=text)


def refresh_modifier(obj, mod, scene):
    """Write the object's mapping into a Geo Displace modifier's inputs."""
    ids = _socket_ids(mod.node_group)
    flat = bool(obj.get("geo_lonlat_flat"))
    values = {
        "Units per Meter": units_per_meter(obj, scene),
        "Flat": flat,
        "LonLat Scale": tuple(obj.get("geo_lonlat_scale", (1.0, 1.0, 1.0))),
        "LonLat Offset": tuple(obj.get("geo_lonlat_offset", (0.0, 0.0, 0.0))),
    }
    changed = False
    for name, value in values.items():
        if name in ids:
            changed |= set_input(mod, ids[name], value)
    if changed:
        obj.update_tag()


def refresh_surfaces(scene):
    for obj in geo_layers.surfaces(scene):
        stamp_units(obj, scene)
        for mod in obj.modifiers:
            if is_displace_modifier(mod):
                refresh_modifier(obj, mod, scene)


# ---------------------------------------------------------------------------
#  Surface modifier stack
# ---------------------------------------------------------------------------

_KINDS = [
    ("GEO_DISPLACE", "Height Displacement", "Raise the surface by the height layers (Geo Displace)", "MOD_DISPLACE"),
    ("SUBSURF", "Subdivision Surface", "Smooth subdivision", "MOD_SUBSURF"),
    ("SMOOTH", "Smooth", "Smooth the surface", "MOD_SMOOTH"),
    ("DISPLACE", "Displace (Texture)", "Blender's Displace modifier, driven by a texture you pick", "MOD_DISPLACE"),
    ("NODES", "Geometry Nodes", "A Geometry Nodes modifier group", "GEOMETRY_NODES"),
]
_KIND_NAMES = {"GEO_DISPLACE": "Geo Displace", "SUBSURF": "Subdivision", "SMOOTH": "Smooth",
               "DISPLACE": "Displace"}


def reference_surface(context):
    """The surface the Surface Modifiers panel shows: the active object if
    it's a layer surface, otherwise the first one (usually the globe)."""
    found = geo_layers.surfaces(context.scene)
    obj = context.active_object
    if obj is not None and obj in found:
        return obj
    return found[0] if found else None


def _targets(context):
    ref = reference_surface(context)
    if ref is None:
        return []
    if context.scene.geo_height_settings.all_surfaces:
        return geo_layers.surfaces(context.scene)
    return [ref]


class GEO_OT_surface_modifier_add(bpy.types.Operator):
    bl_idname = "geo.surface_modifier_add"
    bl_label = "Add Surface Modifier"
    bl_description = "Add a modifier to the layer surfaces"
    bl_options = {"REGISTER", "UNDO"}

    kind: bpy.props.EnumProperty(items=[k[:3] for k in _KINDS])
    node_group: bpy.props.StringProperty(name="Node Group")

    @classmethod
    def poll(cls, context):
        return reference_surface(context) is not None

    def execute(self, context):
        scene = context.scene
        group = None
        if self.kind == "GEO_DISPLACE":
            group = displace_group()
            rebuild_field(scene)
        elif self.kind == "NODES":
            group = bpy.data.node_groups.get(self.node_group)
            if group is None or group.bl_idname != "GeometryNodeTree":
                self.report({"ERROR"}, f"No Geometry Nodes group {self.node_group!r}")
                return {"CANCELLED"}
        name = group.name if self.kind == "NODES" else _KIND_NAMES[self.kind]
        added, skipped = 0, []
        for obj in _targets(context):
            if self.kind == "GEO_DISPLACE":
                if obj.type != "MESH":
                    skipped.append(obj.name)
                    continue
                if any(is_displace_modifier(m) for m in obj.modifiers):
                    continue
            try:
                mod = obj.modifiers.new(name, "NODES" if group is not None else self.kind)
            except (RuntimeError, TypeError):
                mod = None
            if mod is None:
                skipped.append(obj.name)
                continue
            if group is not None:
                mod.node_group = group
            if self.kind == "GEO_DISPLACE":
                refresh_modifier(obj, mod, scene)
                stamp_units(obj, scene)
            added += 1
        msg = f"Added {name} to {added} surface(s)"
        if skipped:
            msg += f"; not possible on {', '.join(skipped[:3])}" + (" ..." if len(skipped) > 3 else "")
        if self.kind == "GEO_DISPLACE" and not geo_layers.has_height_layers(scene):
            msg += "; it does nothing until a raster layer is set to Height"
        self.report({"WARNING"} if skipped else {"INFO"}, msg)
        return {"FINISHED"}


class _NamedModifierOperator:
    bl_options = {"REGISTER", "UNDO"}
    modifier: bpy.props.StringProperty()

    @classmethod
    def poll(cls, context):
        return reference_surface(context) is not None

    def targets(self, context):
        for obj in _targets(context):
            mod = obj.modifiers.get(self.modifier)
            if mod is not None:
                yield obj, mod


class GEO_OT_surface_modifier_remove(_NamedModifierOperator, bpy.types.Operator):
    bl_idname = "geo.surface_modifier_remove"
    bl_label = "Remove Surface Modifier"
    bl_description = "Remove the modifier from the layer surfaces"

    def execute(self, context):
        for obj, mod in list(self.targets(context)):
            obj.modifiers.remove(mod)
        return {"FINISHED"}


class GEO_OT_surface_modifier_move(_NamedModifierOperator, bpy.types.Operator):
    bl_idname = "geo.surface_modifier_move"
    bl_label = "Move Surface Modifier"
    bl_description = "Move the modifier up (earlier) or down (later) in the stack"
    direction: bpy.props.EnumProperty(items=[("UP", "Up", ""), ("DOWN", "Down", "")])

    def execute(self, context):
        for obj, mod in list(self.targets(context)):
            index = list(obj.modifiers).index(mod)
            other = index - 1 if self.direction == "UP" else index + 1
            if 0 <= other < len(obj.modifiers):
                obj.modifiers.move(index, other)
        return {"FINISHED"}


class GEO_OT_surface_modifier_toggle(_NamedModifierOperator, bpy.types.Operator):
    bl_idname = "geo.surface_modifier_toggle"
    bl_label = "Toggle Surface Modifier"
    bl_description = "Turn the modifier on or off in the viewport or in renders"
    which: bpy.props.EnumProperty(items=[("VIEWPORT", "Viewport", ""), ("RENDER", "Render", "")])

    def execute(self, context):
        attr = "show_viewport" if self.which == "VIEWPORT" else "show_render"
        ref = reference_surface(context).modifiers.get(self.modifier)
        value = not getattr(ref, attr) if ref is not None else True
        for _obj, mod in self.targets(context):
            setattr(mod, attr, value)
        return {"FINISHED"}


_SKIP_PROPS = {"rna_type", "name", "type", "is_override_data", "persistent_uid", "is_active",
               "is_pin_to_last", "show_expanded", "execution_time"}


def _copy_modifier(src, dst):
    for prop in src.bl_rna.properties:
        key = prop.identifier
        if prop.is_readonly or key in _SKIP_PROPS:
            continue
        try:
            setattr(dst, key, getattr(src, key))
        except (AttributeError, TypeError, ValueError, RuntimeError):
            pass
    if src.type == "NODES" and src.node_group is not None:
        for identifier in _socket_ids(src.node_group).values():
            value = get_input(src, identifier)
            if value is not None:
                try:
                    set_input(dst, identifier, value)
                except (TypeError, ValueError, AttributeError):
                    pass


class GEO_OT_surface_modifier_sync(bpy.types.Operator):
    bl_idname = "geo.surface_modifier_sync"
    bl_label = "Copy to All Surfaces"
    bl_description = (
        "Give every layer surface this surface's modifiers, with the same "
        "settings and order (modifiers only they have are kept)"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return len(geo_layers.surfaces(context.scene)) > 1

    def execute(self, context):
        scene = context.scene
        ref = reference_surface(context)
        count = 0
        for obj in geo_layers.surfaces(scene):
            if obj is ref:
                continue
            for position, src in enumerate(ref.modifiers):
                if is_displace_modifier(src) and obj.type != "MESH":
                    continue
                dst = obj.modifiers.get(src.name)
                if dst is None or dst.type != src.type:
                    try:
                        dst = obj.modifiers.new(src.name, src.type)
                    except (RuntimeError, TypeError):
                        dst = None
                    if dst is None:
                        continue
                _copy_modifier(src, dst)
                if is_displace_modifier(dst):
                    refresh_modifier(obj, dst, scene)
                index = list(obj.modifiers).index(dst)
                target = min(position, len(obj.modifiers) - 1)
                if index != target:
                    obj.modifiers.move(index, target)
            count += 1
        self.report({"INFO"}, f"Copied {len(ref.modifiers)} modifier(s) to {count} surface(s)")
        return {"FINISHED"}


class GEO_MT_surface_modifier_add(bpy.types.Menu):
    bl_idname = "GEO_MT_surface_modifier_add"
    bl_label = "Add Surface Modifier"

    def draw(self, _context):
        layout = self.layout
        for kind, label, _desc, icon in _KINDS[:-1]:
            layout.operator("geo.surface_modifier_add", text=label, icon=icon).kind = kind
        groups = [
            g for g in bpy.data.node_groups
            if g.bl_idname == "GeometryNodeTree" and getattr(g, "is_modifier", False)
            and not g.get(_DISPLACE_KEY)
        ]
        if groups:
            layout.separator()
            layout.label(text="Geometry Nodes")
            for group in sorted(groups, key=lambda g: g.name.lower()):
                op = layout.operator("geo.surface_modifier_add", text=group.name, icon="GEOMETRY_NODES")
                op.kind = "NODES"
                op.node_group = group.name


# ---------------------------------------------------------------------------
#  UI
# ---------------------------------------------------------------------------

class VIEW3D_PT_geo_height(_AVLGISPanel, bpy.types.Panel):
    bl_label = "Height"
    bl_idname = "VIEW3D_PT_geo_height"
    bl_parent_id = "VIEW3D_PT_geo_layers"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        settings = scene.geo_height_settings
        col = layout.column()
        col.prop(settings, "exaggeration")
        col.prop(settings, "bump_strength", slider=True)
        col.prop(settings, "clamp_sea_level")
        count = sum(1 for layer in geo_layers._raster_layers(scene) if layer.role == "HEIGHT")
        if not count:
            col.label(text="Set a raster layer's Use As to Height", icon="INFO")
        elif not any(is_displace_modifier(m) for o in geo_layers.surfaces(scene) for m in o.modifiers):
            col.label(text="Shaded as bump; add Height Displacement", icon="INFO")
            col.label(text="under Surface Modifiers to raise the mesh")


def _draw_modifier_settings(layout, mod):
    if mod.type == "SUBSURF":
        row = layout.row(align=True)
        row.prop(mod, "levels", text="Viewport")
        row.prop(mod, "render_levels", text="Render")
    elif mod.type == "SMOOTH":
        row = layout.row(align=True)
        row.prop(mod, "factor")
        row.prop(mod, "iterations")
    elif mod.type == "DISPLACE":
        layout.template_ID(mod, "texture", new="texture.new")
        row = layout.row(align=True)
        row.prop(mod, "strength")
        row.prop(mod, "mid_level")
        layout.prop(mod, "direction")
    elif mod.type == "NODES" and mod.node_group is not None:
        group = mod.node_group
        for item in group.interface.items_tree:
            if item.item_type != "SOCKET" or item.in_out != "INPUT" or item.socket_type == "NodeSocketGeometry":
                continue
            if group.get(_DISPLACE_KEY) and item.name != "Detail":
                continue
            draw_input(layout, mod, item.identifier, item.name)
    else:
        layout.label(text="Edit in the Modifier properties", icon="PROPERTIES")


class VIEW3D_PT_geo_surface_modifiers(_AVLGISPanel, bpy.types.Panel):
    bl_label = "Surface Modifiers"
    bl_idname = "VIEW3D_PT_geo_surface_modifiers"
    bl_parent_id = "VIEW3D_PT_geo_layers"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        settings = context.scene.geo_height_settings
        ref = reference_surface(context)
        if ref is None:
            layout.label(text="No layer surfaces yet", icon="INFO")
            return
        row = layout.row()
        row.label(text=ref.name, icon="MESH_UVSPHERE")
        row.prop(settings, "all_surfaces")
        layout.menu("GEO_MT_surface_modifier_add", icon="ADD")
        for mod in ref.modifiers:
            box = layout.box()
            row = box.row(align=True)
            icon = "MOD_DISPLACE" if is_displace_modifier(mod) else "MODIFIER"
            row.label(text=mod.name, icon=icon)
            for which, attr, on, off in (("VIEWPORT", "show_viewport", "RESTRICT_VIEW_OFF", "RESTRICT_VIEW_ON"),
                                         ("RENDER", "show_render", "RESTRICT_RENDER_OFF", "RESTRICT_RENDER_ON")):
                op = row.operator("geo.surface_modifier_toggle", text="",
                                  icon=on if getattr(mod, attr) else off, emboss=False)
                op.modifier, op.which = mod.name, which
            for direction, icon in (("UP", "TRIA_UP"), ("DOWN", "TRIA_DOWN")):
                op = row.operator("geo.surface_modifier_move", text="", icon=icon, emboss=False)
                op.modifier, op.direction = mod.name, direction
            row.operator("geo.surface_modifier_remove", text="", icon="X", emboss=False).modifier = mod.name
            _draw_modifier_settings(box.column(align=True), mod)
        if ref.modifiers and len(geo_layers.surfaces(context.scene)) > 1:
            layout.operator("geo.surface_modifier_sync", icon="COPYDOWN")


CLASSES = (
    GeoHeightSettings,
    GEO_OT_surface_modifier_add,
    GEO_OT_surface_modifier_remove,
    GEO_OT_surface_modifier_move,
    GEO_OT_surface_modifier_toggle,
    GEO_OT_surface_modifier_sync,
    GEO_MT_surface_modifier_add,
    VIEW3D_PT_geo_height,
    VIEW3D_PT_geo_surface_modifiers,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.geo_height_settings = bpy.props.PointerProperty(type=GeoHeightSettings)


def unregister():
    del bpy.types.Scene.geo_height_settings
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
