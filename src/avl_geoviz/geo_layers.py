"""One scene-wide list of map layers, like a globe viewer's layer panel.

* Raster layers (GeoTIFFs and Area Imagery requests) are draped by
  longitude/latitude. Every one goes into a single shader group, the
  scene's "Geo Layers" stack, and that one group sits in front of the Base
  Color of each surface's material (the reference globe, plus any objects
  a layer was added to). So the list, not the active object, decides what
  is shown, in what order and how strongly: a layer is never an object.
  An Area Imagery request split into several patches is one layer.
* Vector layers are the collections GeoViz imports into (countries,
  continents, GeoJSON and OSM imports, GPX files, Flat GIS imports), and
  GeoTIFFs or imagery made "as Object". They're found automatically;
  their eye toggles the collection's or object's viewport and render
  visibility.

The list is top-first: the first raster is drawn over the ones below it.
A raster is used as Color or as Height: height layers feed the stack's
Height output (bump) and the Geo Displace modifier (geo_height).
"""

import uuid

import bpy

from . import geo_raster
from .country_wireframes import _AVLGISPanel

STACK_GROUP_NAME = "Geo Layers"
_STACK_KEY = "avl_geoviz_layer_stack"

# Collections GeoViz makes that hold helpers, not data.
_INTERNAL_COLLECTIONS = {
    "Geo Prototypes",
    "Geo Reference",
    "Geo Anchors",
    "GeoJSON Archive",
    "GeoTIFF Extents",
    "Shadow_Objects",
    "FlatGIS_Helpers",
}
# Parents whose children are each one layer (one import each).
_LAYER_PARENTS = ("Geo Wireframes", "GeoJSON Archive", "GPX Imports", "Flat GIS Import")

# List labels for collections whose own names say little.
_LABELS = {"Visible_Objects": "Flat GIS Import"}

# EEVEE compiles one shader for the whole stack; past this many image
# textures it can fail to compile on some GPUs.
TEXTURE_WARNING = 16


# ---------------------------------------------------------------------------
#  Properties
# ---------------------------------------------------------------------------

def _scene_of(item):
    return item.id_data


def _get_shown(self):
    if self.kind == "COLLECTION":
        return self.collection is not None and not self.collection.hide_viewport
    if self.kind == "OBJECT":
        return self.object is not None and not self.object.hide_viewport
    return self.raster_visible


def _set_shown(self, value):
    target = self.collection if self.kind == "COLLECTION" else self.object if self.kind == "OBJECT" else None
    if self.kind == "RASTER":
        self.raster_visible = value
        rebuild_stack(_scene_of(self))
    elif target is not None:
        target.hide_viewport = not value
        target.hide_render = not value


def _opacity_changed(self, _context):
    set_stack_opacity(_scene_of(self), self)


def _rebuild_changed(self, _context):
    rebuild_stack(_scene_of(self))


def _member_images(layer):
    for member in layer.members:
        group = member.group
        image = bpy.data.images.get(group.name[len(geo_raster.LAYER_GROUP_PREFIX):]) if group else None
        if image is not None:
            yield image


def _role_changed(self, _context):
    # Height is data: read 8-bit heightmaps as stored values, not as sRGB
    # colors, and put back what they were for Color.
    for image in _member_images(self):
        if image.is_float:
            continue
        settings = image.colorspace_settings
        if self.role == "HEIGHT" and settings.name != "Non-Color":
            image["geo_color_space"] = settings.name
            settings.name = "Non-Color"
        elif self.role == "COLOR" and "geo_color_space" in image:
            settings.name = image["geo_color_space"]
            del image["geo_color_space"]
    rebuild_stack(_scene_of(self))


class GeoLayerMember(bpy.types.PropertyGroup):
    group: bpy.props.PointerProperty(type=bpy.types.NodeTree)


class GeoLayer(bpy.types.PropertyGroup):
    # name (from PropertyGroup) is the label shown in the list.
    uid: bpy.props.StringProperty()
    kind: bpy.props.EnumProperty(
        items=[
            ("RASTER", "Raster", "Draped by longitude/latitude on the layer surfaces"),
            ("COLLECTION", "Collection", "A collection of imported objects"),
            ("OBJECT", "Object", "One object"),
        ],
        default="RASTER",
    )
    shown: bpy.props.BoolProperty(
        name="Show",
        description="Show or hide this layer in the viewport and in renders",
        get=_get_shown,
        set=_set_shown,
    )
    raster_visible: bpy.props.BoolProperty(default=True, options={"HIDDEN"})
    opacity: bpy.props.FloatProperty(
        name="Opacity",
        description="How strongly the layer covers the layers below it",
        default=1.0,
        min=0.0,
        max=1.0,
        subtype="FACTOR",
        update=_opacity_changed,
    )
    members: bpy.props.CollectionProperty(type=GeoLayerMember)
    collection: bpy.props.PointerProperty(type=bpy.types.Collection)
    object: bpy.props.PointerProperty(type=bpy.types.Object)

    # Raster role. Height layers raise the surfaces (bump in the shader,
    # and displacement through a Geo Displace modifier) instead of
    # coloring them.
    role: bpy.props.EnumProperty(
        name="Use As",
        items=[
            ("COLOR", "Color", "Drape the raster's colors over the layers below", "IMAGE_DATA", 0),
            ("HEIGHT", "Height", "Use the raster's values as elevation", "MOD_DISPLACE", 1),
        ],
        default="COLOR",
        update=_role_changed,
    )

    # Color effects (applied to the raster only, not what's below it).
    brightness: bpy.props.FloatProperty(
        name="Brightness", default=0.0, soft_min=-1.0, soft_max=1.0, update=_rebuild_changed,
    )
    contrast: bpy.props.FloatProperty(
        name="Contrast", default=0.0, soft_min=-1.0, soft_max=1.0, update=_rebuild_changed,
    )
    saturation: bpy.props.FloatProperty(
        name="Saturation", default=1.0, min=0.0, soft_max=2.0, update=_rebuild_changed,
    )

    # Height settings.
    height_scale: bpy.props.FloatProperty(
        name="Meters per Value",
        description=(
            "Meters of elevation per raster value: 1 for a DEM in meters, or "
            "the full height range for a 0-1 heightmap image"
        ),
        default=1.0,
        soft_min=-10000.0,
        soft_max=10000.0,
        update=_rebuild_changed,
    )
    height_offset: bpy.props.FloatProperty(
        name="Offset",
        description="Meters added after scaling (e.g. the elevation of value 0)",
        default=0.0,
        unit="LENGTH",
        update=_rebuild_changed,
    )
    height_show: bpy.props.EnumProperty(
        name="Show",
        description="What the height layer also draws on the surface",
        items=[
            ("NONE", "Relief Only", "Only raise the surface"),
            ("COLORS", "Colors", "Also drape the raster's colors (its color ramp for data rasters)"),
            ("CONTOURS", "Contours", "Also draw contour lines"),
        ],
        default="NONE",
        update=_rebuild_changed,
    )
    contour_interval: bpy.props.FloatProperty(
        name="Interval", description="Meters between contour lines",
        default=100.0, min=0.001, soft_max=5000.0, update=_rebuild_changed,
    )
    contour_width: bpy.props.FloatProperty(
        name="Width", description="Line width, as a fraction of the interval",
        default=0.05, min=0.001, max=0.5, update=_rebuild_changed,
    )
    contour_color: bpy.props.FloatVectorProperty(
        name="Color", subtype="COLOR", size=4, min=0.0, max=1.0,
        default=(0.1, 0.06, 0.02, 1.0), update=_rebuild_changed,
    )


def has_color_effects(layer):
    return layer.brightness != 0.0 or layer.contrast != 0.0 or layer.saturation != 1.0


# ---------------------------------------------------------------------------
#  The raster stack
# ---------------------------------------------------------------------------

def _raster_layers(scene):
    return [layer for layer in scene.geo_layers if layer.kind == "RASTER"]


def _ensure_interface(group):
    """Color in -> Color and Height out. Files from before height layers
    lack the Height output; adding it keeps existing links."""
    iface = group.interface
    sockets = [i for i in iface.items_tree if i.item_type == "SOCKET"]
    if not any(i.in_out == "INPUT" and i.name == "Color" for i in sockets):
        color_in = iface.new_socket(name="Color", in_out="INPUT", socket_type="NodeSocketColor")
        color_in.default_value = (0.8, 0.8, 0.8, 1.0)
    if not any(i.in_out == "OUTPUT" and i.name == "Color" for i in sockets):
        iface.new_socket(name="Color", in_out="OUTPUT", socket_type="NodeSocketColor")
    if not any(i.in_out == "OUTPUT" and i.name == "Height" for i in sockets):
        height = iface.new_socket(name="Height", in_out="OUTPUT", socket_type="NodeSocketFloat")
        height.description = (
            "Elevation of the height layers in the object's own units, "
            "exaggerated (drives the material's bump)"
        )


def stack_group(scene, create=True):
    """The scene's "Geo Layers" shader group (Color in -> Color and Height
    out)."""
    group = scene.geo_layer_stack
    if group is None and create:
        group = bpy.data.node_groups.new(STACK_GROUP_NAME, "ShaderNodeTree")
        group[_STACK_KEY] = True
        group.description = "The scene's raster layers, from AVL GeoViz's Layers list"
        _ensure_interface(group)
        scene.geo_layer_stack = group
        rebuild_stack(scene)
    return group


def _member_node_name(layer, index):
    return f"{layer.uid}:{index}"


def _link_or_set(links, value, socket):
    if isinstance(value, bpy.types.NodeSocket):
        links.new(value, socket)
    else:
        socket.default_value = value


def _op(nodes, links, operation, location, *args, name=None):
    """A Math node computing *operation* of sockets and/or numbers."""
    node = nodes.new("ShaderNodeMath")
    node.operation = operation
    node.location = location
    if name:
        node.name = node.label = name
    for socket, value in zip(node.inputs, args):
        _link_or_set(links, value, socket)
    return node.outputs[0]


def _mix(nodes, links, data_type, location, factor, a, b):
    node = nodes.new("ShaderNodeMix")
    node.data_type = data_type
    node.location = location
    kind = {"FLOAT": "Float", "RGBA": "Color"}[data_type]
    _link_or_set(links, factor, geo_raster._socket(node.inputs, "Factor_Float"))
    _link_or_set(links, a, geo_raster._socket(node.inputs, f"A_{kind}"))
    _link_or_set(links, b, geo_raster._socket(node.inputs, f"B_{kind}"))
    return geo_raster._socket(node.outputs, f"Result_{kind}")


def _member_opacity_used(layer):
    """Whether the member group's own Opacity input carries the layer's
    opacity (otherwise it's 1 and a separate node applies it)."""
    if layer.role == "HEIGHT":
        return layer.height_show == "COLORS"
    return not has_color_effects(layer)


def rebuild_stack(scene):
    """Rebuild the stack group from the list, bottom first: color layers
    chain into Color; height layers mix into Height (and may also draw
    their colors or contours). Also rebuilds the Geometry Nodes copy of the
    height layers the Geo Displace modifiers use."""
    group = stack_group(scene, create=False)
    if group is None:
        return
    _ensure_interface(group)
    height_settings = getattr(scene, "geo_height_settings", None)
    nodes, links = group.nodes, group.links
    nodes.clear()
    gin = nodes.new("NodeGroupInput")
    gin.location = (-300, 0)
    color = gin.outputs["Color"]
    height = 0.0
    x = 0
    for layer in reversed(_raster_layers(scene)):
        if not layer.raster_visible:
            continue
        for index, member in enumerate(layer.members):
            if member.group is None:
                continue
            name = _member_node_name(layer, index)
            node = nodes.new("ShaderNodeGroup")
            node.node_tree = member.group
            node.name = name
            node.label = layer.name
            node.location = (x, 0)
            node.inputs["Opacity"].default_value = layer.opacity if _member_opacity_used(layer) else 1.0
            links.new(color, node.inputs["Color"])
            mask_op = None
            if layer.role == "COLOR" and not has_color_effects(layer):
                color = node.outputs["Color"]
            elif layer.role == "COLOR":
                # Adjust the raster where it covers (the member mixed at
                # full strength), then mix that over what's below.
                bc = nodes.new("ShaderNodeBrightContrast")
                bc.location = (x, -220)
                links.new(node.outputs["Color"], bc.inputs["Color"])
                bc.inputs["Bright"].default_value = layer.brightness
                bc.inputs["Contrast"].default_value = layer.contrast
                hs = nodes.new("ShaderNodeHueSaturation")
                hs.location = (x, -400)
                hs.inputs["Saturation"].default_value = layer.saturation
                links.new(bc.outputs["Color"], hs.inputs["Color"])
                mask_op = _op(nodes, links, "MULTIPLY", (x, -580), node.outputs["Mask"], layer.opacity,
                              name=f"{name}:op")
                color = _mix(nodes, links, "RGBA", (x + 110, -300), mask_op, color, hs.outputs["Color"])
            else:
                value = _op(nodes, links, "MULTIPLY_ADD", (x, -220), node.outputs["Value"],
                            layer.height_scale, layer.height_offset)
                mask_op = _op(nodes, links, "MULTIPLY", (x, -400), node.outputs["Mask"], layer.opacity,
                              name=f"{name}:op")
                height = _mix(nodes, links, "FLOAT", (x + 110, -300), mask_op, height, value)
                if layer.height_show == "COLORS":
                    color = node.outputs["Color"]
                elif layer.height_show == "CONTOURS":
                    scaled = _op(nodes, links, "DIVIDE", (x, -580), value, layer.contour_interval)
                    frac = _op(nodes, links, "FRACT", (x, -740), scaled)
                    line = _op(nodes, links, "LESS_THAN", (x, -900), frac, layer.contour_width)
                    strength = _op(nodes, links, "MULTIPLY", (x + 110, -820), line, mask_op)
                    color = _mix(nodes, links, "RGBA", (x + 220, -600), strength, color,
                                 tuple(layer.contour_color))
            x += 330

    gout = nodes.new("NodeGroupOutput")
    gout.location = (x + 500, 0)
    links.new(color, gout.inputs["Color"])
    if isinstance(height, bpy.types.NodeSocket):
        if height_settings is not None and height_settings.clamp_sea_level:
            height = _op(nodes, links, "MAXIMUM", (x, -300), height, 0.0)
        exaggeration = nodes.new("ShaderNodeValue")
        exaggeration.name = exaggeration.label = "Exaggeration"
        exaggeration.location = (x, -500)
        exaggeration.outputs[0].default_value = height_settings.exaggeration if height_settings else 1.0
        units = geo_raster._object_attribute(nodes, "geo_units_per_meter", (x, -650))
        scaled = _op(nodes, links, "MULTIPLY", (x + 200, -400), height, exaggeration.outputs[0])
        scaled = _op(nodes, links, "MULTIPLY", (x + 350, -400), scaled, units.outputs["Fac"])
        # What a Geo Displace modifier already moved the surface by (0
        # without one): bump only the rest, so relief isn't shaded twice.
        applied = nodes.new("ShaderNodeAttribute")
        applied.attribute_type = "GEOMETRY"
        applied.attribute_name = "geo_height_applied"
        applied.location = (x + 350, -650)
        scaled = _op(nodes, links, "SUBTRACT", (x + 500, -400), scaled, applied.outputs["Fac"])
        links.new(scaled, gout.inputs["Height"])

    from . import geo_height

    geo_height.rebuild_field(scene)
    geo_height.refresh_surfaces(scene)


def has_height_layers(scene):
    return any(layer.role == "HEIGHT" and layer.raster_visible for layer in _raster_layers(scene))


def set_stack_opacity(scene, layer):
    """Opacity changes only touch the layer's nodes, so dragging the slider
    doesn't rebuild the stack."""
    group = stack_group(scene, create=False)
    if group is None:
        return
    for index in range(len(layer.members)):
        name = _member_node_name(layer, index)
        node = group.nodes.get(name)
        if node is not None and _member_opacity_used(layer):
            node.inputs["Opacity"].default_value = layer.opacity
        op = group.nodes.get(f"{name}:op")
        if op is not None:
            op.inputs[1].default_value = layer.opacity
    if layer.role == "HEIGHT":
        from . import geo_height

        geo_height.set_field_opacity(scene, layer)


def texture_count(scene):
    group = stack_group(scene, create=False)
    if group is None:
        return 0
    return sum(
        1 for node in group.nodes if node.bl_idname == "ShaderNodeGroup" and node.node_tree
        for inner in node.node_tree.nodes if inner.bl_idname == "ShaderNodeTexImage"
    )


def is_stack_node(node):
    return (
        node.bl_idname == "ShaderNodeGroup"
        and node.node_tree is not None
        and node.node_tree.get(_STACK_KEY, False)
    )


def stack_node(material):
    if material is None or material.node_tree is None:
        return None
    return next((n for n in material.node_tree.nodes if is_stack_node(n)), None)


BUMP_NODE_NAME = "Geo Layers Bump"


def _ensure_bump(material, scene):
    """A Bump node fed by the stack's Height in front of the Principled
    BSDF's Normal, so height layers shade as relief everywhere (EEVEE and
    the viewport too) without any geometry change."""
    tree = material.node_tree
    node = stack_node(material)
    bsdf = geo_raster._principled(material)
    if node is None or bsdf is None or "Height" not in node.outputs:
        return
    bump = tree.nodes.get(BUMP_NODE_NAME)
    if bump is None:
        bump = tree.nodes.new("ShaderNodeBump")
        bump.name = bump.label = BUMP_NODE_NAME
        bump.location = (node.location.x, node.location.y - 260)
        normal = bsdf.inputs["Normal"]
        if normal.is_linked:
            source = normal.links[0].from_socket
            tree.links.remove(normal.links[0])
            tree.links.new(source, bump.inputs["Normal"])
        tree.links.new(bump.outputs["Normal"], normal)
    if not bump.inputs["Height"].is_linked:
        tree.links.new(node.outputs["Height"], bump.inputs["Height"])
    settings = getattr(scene, "geo_height_settings", None)
    bump.inputs["Strength"].default_value = settings.bump_strength if settings else 1.0
    bump.inputs["Distance"].default_value = 1.0


def _remove_bump(material):
    tree = material.node_tree
    bump = tree.nodes.get(BUMP_NODE_NAME) if tree is not None else None
    if bump is None:
        return
    normal_in = bump.inputs["Normal"]
    source = normal_in.links[0].from_socket if normal_in.is_linked else None
    targets = [link.to_socket for link in bump.outputs["Normal"].links]
    tree.nodes.remove(bump)
    if source is not None:
        for socket in targets:
            tree.links.new(source, socket)


def attach_stack(material, scene):
    """Put the stack in front of the material's Principled BSDF Base Color
    (and its Height, through a Bump node, in front of the Normal).
    Returns False if the material has no Principled BSDF."""
    bsdf = geo_raster._principled(material)
    if bsdf is None:
        return False
    if stack_node(material) is None:
        tree = material.node_tree
        node = tree.nodes.new("ShaderNodeGroup")
        node.node_tree = stack_group(scene)
        node.label = STACK_GROUP_NAME
        node.location = (bsdf.location.x - 260, bsdf.location.y)
        base = bsdf.inputs["Base Color"]
        if base.is_linked:
            source = base.links[0].from_socket
            tree.links.remove(base.links[0])
            tree.links.new(source, node.inputs["Color"])
        else:
            node.inputs["Color"].default_value = tuple(base.default_value)
        tree.links.new(node.outputs["Color"], base)
    _ensure_bump(material, scene)
    return True


def detach_stack(material):
    """Take the stack (and its bump) out of a material, reconnecting what
    was below it."""
    node = stack_node(material)
    if node is None:
        return
    _remove_bump(material)
    tree = material.node_tree
    color_in = node.inputs["Color"]
    targets = [link.to_socket for link in node.outputs["Color"].links]
    source = color_in.links[0].from_socket if color_in.is_linked else None
    for socket in targets:
        if source is not None:
            tree.links.new(source, socket)
        else:
            socket.default_value = tuple(color_in.default_value)
    tree.nodes.remove(node)


def reattach_if_needed(material, scene):
    """For code that rebuilds a surface material from scratch (Apply Blue
    Marble): put the stack back if the scene has one."""
    if scene.geo_layer_stack is not None:
        attach_stack(material, scene)


def _surface_materials(obj):
    data = getattr(obj, "data", None)
    return [m for m in getattr(data, "materials", None) or [] if m is not None]


def is_surface(obj):
    return any(stack_node(m) is not None for m in _surface_materials(obj))


def add_surfaces(objects, scene):
    """Show the scene's raster layers on *objects*, giving objects without a
    material the shared GeoTIFF Layers material. Returns (done, skipped)."""
    from .globe_flat_nodes import sync_fill_material

    done = skipped = 0
    for obj in objects:
        data = getattr(obj, "data", None)
        if data is None or not hasattr(data, "materials"):
            skipped += 1
            continue
        materials = _surface_materials(obj)
        if not materials:
            material = geo_raster._shared_material()
            if data.materials:
                data.materials[0] = material
            else:
                data.materials.append(material)
            materials = [material]
        if any([attach_stack(m, scene) for m in materials]):
            done += 1
            sync_fill_material(obj)
            from . import geo_height

            geo_height.stamp_units(obj, scene)
        else:
            skipped += 1
    return done, skipped


def surfaces(scene):
    group = scene.geo_layer_stack
    if group is None:
        return []
    return [o for o in scene.objects if any(stack_node(m) is not None and stack_node(m).node_tree is group
                                             for m in _surface_materials(o))]


# ---------------------------------------------------------------------------
#  List entries
# ---------------------------------------------------------------------------

def _new_entry(scene, kind, name, top=True):
    layer = scene.geo_layers.add()
    layer.uid = uuid.uuid4().hex[:12]
    layer.kind = kind
    layer.name = name
    if top:
        scene.geo_layers.move(len(scene.geo_layers) - 1, 0)
        layer = scene.geo_layers[0]
        scene.geo_layers_index = 0
    return layer


def find_layer(scene, uid):
    return next((layer for layer in scene.geo_layers if layer.uid == uid), None)


def add_raster(scene, layer_group, name, uid=None, role=None):
    """Add *layer_group* (a geo_raster layer group) to the raster layer
    *uid*, or as a new layer on top, used as *role* (COLOR or HEIGHT; a new
    layer defaults to COLOR). A group already in a layer stays where it is.
    Returns the layer."""
    for layer in _raster_layers(scene):
        if any(m.group is layer_group for m in layer.members):
            if role is not None and layer.role != role:
                layer.role = role  # rebuilds
            else:
                rebuild_stack(scene)
            return layer
    layer = find_layer(scene, uid) if uid else None
    if layer is None:
        layer = _new_entry(scene, "RASTER", name)
    layer.members.add().group = layer_group
    if role is not None and layer.role != role:
        stack_group(scene)
        layer.role = role  # converts the image's color space, rebuilds
        return layer
    stack_group(scene)
    rebuild_stack(scene)
    return layer


def _collection_layers(scene):
    """GeoViz data collections in *scene*: each import's collection."""
    found = []

    def walk(coll):
        for child in coll.children:
            flag = child.get("geo_layer")
            if flag is False or flag == 0:
                continue
            if child.name in _INTERNAL_COLLECTIONS and child.name not in _LAYER_PARENTS:
                # Not a layer, but may hold tagged ones (imagery patches
                # made as objects sit in GeoTIFF Extents).
                walk(child)
            elif child.name in _LAYER_PARENTS:
                walk(child)
            elif flag or coll.name in _LAYER_PARENTS:
                if child.all_objects:
                    found.append(child)
            else:
                walk(child)

    walk(scene.collection)
    return found


def _object_layers(scene, collections):
    """Objects made "as Object" (GeoTIFF extents) not already in a listed
    collection."""
    covered = set()
    for coll in collections:
        covered.update(o.name for o in coll.all_objects)
    return [
        o for o in scene.objects
        if o.get("geo_kind") == "geotiff_extent" and o.get("geo_layer", True) and o.name not in covered
    ]


def sync(scene):
    """Drop entries whose data is gone; add collections and objects that
    appeared. Returns True if the list changed."""
    changed = False
    for index in reversed(range(len(scene.geo_layers))):
        layer = scene.geo_layers[index]
        gone = (
            (layer.kind == "COLLECTION" and (layer.collection is None
                                             or layer.collection.get("geo_layer") is False
                                             or layer.collection not in scene.collection.children_recursive))
            or (layer.kind == "OBJECT" and (layer.object is None or layer.object.name not in scene.objects))
            or (layer.kind == "RASTER" and not any(m.group is not None for m in layer.members))
        )
        if gone:
            scene.geo_layers.remove(index)
            changed = True
    if changed:
        rebuild_stack(scene)

    listed_colls = {layer.collection for layer in scene.geo_layers if layer.kind == "COLLECTION"}
    listed_objs = {layer.object for layer in scene.geo_layers if layer.kind == "OBJECT"}
    collections = _collection_layers(scene)
    for coll in collections:
        if coll not in listed_colls:
            _new_entry(scene, "COLLECTION", _LABELS.get(coll.name, coll.name), top=False).collection = coll
            changed = True
    for obj in _object_layers(scene, collections):
        if obj not in listed_objs:
            _new_entry(scene, "OBJECT", obj.get("geo_name") or obj.name, top=False).object = obj
            changed = True
    if scene.geo_layers_index >= len(scene.geo_layers):
        scene.geo_layers_index = max(0, len(scene.geo_layers) - 1)
    return changed


_signature = {}


def _scene_signature(scene):
    return (len(bpy.data.collections), len(scene.objects), len(bpy.data.node_groups),
            len(scene.geo_layers), len(scene.collection.children_recursive))


def _poll_sync():
    """Timer: sync each scene when its collections or objects change. Cheap
    counts only, so an unchanged scene costs next to nothing."""
    try:
        for scene in bpy.data.scenes:
            if _signature.get(scene.name) != _scene_signature(scene):
                sync(scene)
                _signature[scene.name] = _scene_signature(scene)
    except (AttributeError, ReferenceError):
        pass  # mid-load or unregistered
    return 1.0


@bpy.app.handlers.persistent
def _on_load_post(_dummy=None):
    _signature.clear()


# ---------------------------------------------------------------------------
#  Operators
# ---------------------------------------------------------------------------

class _ActiveLayerOperator:
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        scene = context.scene
        return 0 <= scene.geo_layers_index < len(scene.geo_layers)


class GEO_OT_layer_move(_ActiveLayerOperator, bpy.types.Operator):
    bl_idname = "geo.layer_move"
    bl_label = "Move Layer"
    bl_description = "Move the layer up (drawn over the rasters below it) or down"
    direction: bpy.props.EnumProperty(items=[("UP", "Up", ""), ("DOWN", "Down", "")])

    def execute(self, context):
        scene = context.scene
        index = scene.geo_layers_index
        other = index - 1 if self.direction == "UP" else index + 1
        if not 0 <= other < len(scene.geo_layers):
            return {"CANCELLED"}
        scene.geo_layers.move(index, other)
        scene.geo_layers_index = other
        rebuild_stack(scene)
        return {"FINISHED"}


class GEO_OT_layer_remove(_ActiveLayerOperator, bpy.types.Operator):
    bl_idname = "geo.layer_remove"
    bl_label = "Remove Layer"
    bl_description = (
        "Remove a raster layer from the map, or take a collection or object "
        "off the list (the objects themselves are kept)"
    )

    def execute(self, context):
        scene = context.scene
        layer = scene.geo_layers[scene.geo_layers_index]
        if layer.kind == "COLLECTION" and layer.collection is not None:
            layer.collection["geo_layer"] = False  # don't rediscover it
        elif layer.kind == "OBJECT" and layer.object is not None:
            layer.object["geo_layer"] = False
        scene.geo_layers.remove(scene.geo_layers_index)
        scene.geo_layers_index = max(0, scene.geo_layers_index - 1)
        rebuild_stack(scene)
        return {"FINISHED"}


class GEO_OT_layer_add_collection(bpy.types.Operator):
    bl_idname = "geo.layer_add_collection"
    bl_label = "Add Active Collection"
    bl_description = "Add the Outliner's active collection to the Layers list"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        coll = context.view_layer.active_layer_collection.collection
        return coll is not None and coll is not context.scene.collection

    def execute(self, context):
        scene = context.scene
        coll = context.view_layer.active_layer_collection.collection
        coll["geo_layer"] = True
        if not any(layer.collection is coll for layer in scene.geo_layers):
            _new_entry(scene, "COLLECTION", coll.name).collection = coll
        return {"FINISHED"}


class GEO_OT_layer_surfaces(bpy.types.Operator):
    bl_idname = "geo.layer_surfaces"
    bl_label = "Layer Surfaces"
    bl_description = "Show the raster layers on the selected objects, or stop showing them there"
    bl_options = {"REGISTER", "UNDO"}
    action: bpy.props.EnumProperty(items=[("ADD", "Add", ""), ("REMOVE", "Remove", "")])

    @classmethod
    def poll(cls, context):
        return any(o.type in {"MESH", "CURVE"} for o in context.selected_objects)

    def execute(self, context):
        objects = [o for o in context.selected_objects if o.type in {"MESH", "CURVE"}]
        if self.action == "ADD":
            done, skipped = add_surfaces(objects, context.scene)
            msg = f"Raster layers now show on {done} object(s)"
            if skipped:
                msg += f"; skipped {skipped} whose materials have no Principled BSDF"
            self.report({"INFO"}, msg)
        else:
            for obj in objects:
                for material in _surface_materials(obj):
                    detach_stack(material)
            self.report({"INFO"}, f"Raster layers removed from {len(objects)} object(s)")
        return {"FINISHED"}


def _frame_points(context, points):
    from mathutils import Vector

    rv3d = context.region_data
    if rv3d is None or not points:
        return False
    points = [Vector(p) for p in points]
    center = sum(points, Vector()) / len(points)
    size = max((p - center).length for p in points)
    globe = bpy.data.objects.get("GeoReferenceGlobe")
    origin = globe.matrix_world.translation if globe is not None else Vector()
    if context.scene.geo_coord_settings.coordinate_space == "GLOBE":
        rv3d.view_rotation = (center - origin).to_track_quat("Z", "Y")
    rv3d.view_location = center
    rv3d.view_distance = max(size * 2.5, 1e-3)
    return True


class GEO_OT_layer_zoom(_ActiveLayerOperator, bpy.types.Operator):
    bl_idname = "geo.layer_zoom"
    bl_label = "Zoom to Layer"
    bl_description = "Point the view at the layer"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        return super().poll(context) and context.region_data is not None

    def execute(self, context):
        scene = context.scene
        layer = scene.geo_layers[scene.geo_layers_index]
        points = []
        if layer.kind == "RASTER":
            points = self._raster_points(context, layer)
        else:
            objects = list(layer.collection.all_objects) if layer.kind == "COLLECTION" else [layer.object]
            for obj in objects:
                if obj is None or obj.type == "EMPTY":
                    continue
                from mathutils import Vector

                points.extend(obj.matrix_world @ Vector(c) for c in obj.bound_box)
        if not _frame_points(context, points):
            self.report({"WARNING"}, "Nothing to zoom to")
            return {"CANCELLED"}
        return {"FINISHED"}

    @staticmethod
    def _raster_points(context, layer):
        from mathutils import Vector

        from .geo_coord import project_point

        cs = context.scene.geo_coord_settings
        if cs.coordinate_space != "GLOBE":
            points = []
            for obj in surfaces(context.scene):
                points.extend(obj.matrix_world @ Vector(c) for c in obj.bound_box)
            return points
        globe = bpy.data.objects.get("GeoReferenceGlobe")
        matrix = globe.matrix_world if globe is not None else None
        points = []
        for member in layer.members:
            group = member.group
            image = bpy.data.images.get(group.name[len(geo_raster.LAYER_GROUP_PREFIX):]) if group else None
            if image is None or "geo_bounds" not in image:
                continue
            west, south, east, north = image["geo_bounds"]
            for lat in (south, (south + north) / 2, north):
                for lon in (west, (west + east) / 2, east):
                    p = Vector(project_point(lat, lon, 0.0, cs))
                    points.append(matrix @ p if matrix is not None else p)
        return points


class GEO_OT_layers_refresh(bpy.types.Operator):
    bl_idname = "geo.layers_refresh"
    bl_label = "Refresh Layers"
    bl_description = "Look for new or deleted imports now"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        sync(context.scene)
        rebuild_stack(context.scene)
        return {"FINISHED"}


# ---------------------------------------------------------------------------
#  UI
# ---------------------------------------------------------------------------

_ICONS = {"RASTER": "IMAGE_DATA", "COLLECTION": "OUTLINER_COLLECTION", "OBJECT": "OBJECT_DATA"}


class GEO_UL_layers(bpy.types.UIList):
    def draw_item(self, _context, layout, _data, item, _icon, _active_data, _active_prop, _index):
        row = layout.row(align=True)
        row.prop(item, "shown", text="", emboss=False, icon="HIDE_OFF" if item.shown else "HIDE_ON")
        icon = "MOD_DISPLACE" if item.kind == "RASTER" and item.role == "HEIGHT" else _ICONS[item.kind]
        row.prop(item, "name", text="", emboss=False, icon=icon)
        if item.kind == "RASTER":
            sub = row.row()
            sub.ui_units_x = 3
            sub.prop(item, "opacity", text="", slider=True)


class VIEW3D_PT_geo_layers(_AVLGISPanel, bpy.types.Panel):
    bl_label = "Layers"
    bl_idname = "VIEW3D_PT_geo_layers"
    bl_order = -10

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        row = layout.row()
        row.template_list("GEO_UL_layers", "", scene, "geo_layers", scene, "geo_layers_index", rows=6)
        col = row.column(align=True)
        col.operator("object.add_geotiff_layer", text="", icon="ADD")
        col.operator("geo.layer_remove", text="", icon="REMOVE")
        col.separator()
        col.operator("geo.layer_move", text="", icon="TRIA_UP").direction = "UP"
        col.operator("geo.layer_move", text="", icon="TRIA_DOWN").direction = "DOWN"
        col.separator()
        col.operator("geo.layer_zoom", text="", icon="ZOOM_SELECTED")
        col.operator("geo.layers_refresh", text="", icon="FILE_REFRESH")

        if 0 <= scene.geo_layers_index < len(scene.geo_layers):
            self._draw_details(layout, scene.geo_layers[scene.geo_layers_index])

        count = texture_count(scene)
        if count > TEXTURE_WARNING and scene.render.engine != "CYCLES":
            box = layout.box()
            box.label(text=f"{count} raster textures are shown", icon="ERROR")
            box.label(text="EEVEE may fail to compile; hide some or use Cycles")

        box = layout.box()
        box.label(text="Rasters show on:")
        shown_on = surfaces(scene)
        if shown_on:
            names = ", ".join(o.name for o in shown_on[:3]) + (" ..." if len(shown_on) > 3 else "")
            box.label(text=names, icon="MESH_UVSPHERE")
        else:
            box.label(text="(the globe, once a raster is added)", icon="MESH_UVSPHERE")
        row = box.row(align=True)
        row.operator("geo.layer_surfaces", text="Add Selected").action = "ADD"
        row.operator("geo.layer_surfaces", text="Remove Selected").action = "REMOVE"
        layout.operator("geo.layer_add_collection", icon="COLLECTION_NEW")

    @staticmethod
    def _draw_details(layout, layer):
        col = layout.column(align=True)
        if layer.kind == "RASTER":
            parts = [m.group for m in layer.members if m.group is not None]
            if len(parts) > 1:
                col.label(text=f"{len(parts)} patches", icon="MESH_GRID")
            first = parts[0] if parts else None
            image = bpy.data.images.get(first.name[len(geo_raster.LAYER_GROUP_PREFIX):]) if first else None
            if image is not None:
                if image.get("geo_source"):
                    col.label(text=str(image["geo_source"]), icon="WORLD")
                if image.get("geo_attribution"):
                    col.label(text=str(image["geo_attribution"]), icon="COPY_ID")
            col.separator()
            col.row().prop(layer, "role", expand=True)
            remap = first.nodes.get("Value Range") if first is not None else None
            show_colors = layer.role == "COLOR" or layer.height_show == "COLORS"
            if remap is not None and show_colors:
                row = col.row(align=True)
                row.prop(remap.inputs["From Min"], "default_value", text="Min")
                row.prop(remap.inputs["From Max"], "default_value", text="Max")
            if layer.role == "COLOR":
                col.separator()
                col.prop(layer, "brightness", slider=True)
                col.prop(layer, "contrast", slider=True)
                col.prop(layer, "saturation", slider=True)
            else:
                col.separator()
                col.prop(layer, "height_scale")
                col.prop(layer, "height_offset")
                col.separator()
                col.prop(layer, "height_show", text="")
                if layer.height_show == "CONTOURS":
                    row = col.row(align=True)
                    row.prop(layer, "contour_interval")
                    row.prop(layer, "contour_width")
                    col.prop(layer, "contour_color")
        elif layer.kind == "COLLECTION" and layer.collection is not None:
            col.label(text=f"{len(layer.collection.all_objects)} object(s)", icon="OUTLINER_COLLECTION")


CLASSES = (
    GeoLayerMember,
    GeoLayer,
    GEO_OT_layer_move,
    GEO_OT_layer_remove,
    GEO_OT_layer_add_collection,
    GEO_OT_layer_surfaces,
    GEO_OT_layer_zoom,
    GEO_OT_layers_refresh,
    GEO_UL_layers,
    VIEW3D_PT_geo_layers,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.geo_layers = bpy.props.CollectionProperty(type=GeoLayer)
    bpy.types.Scene.geo_layers_index = bpy.props.IntProperty(name="Active Layer", default=0)
    bpy.types.Scene.geo_layer_stack = bpy.props.PointerProperty(type=bpy.types.NodeTree)
    if _on_load_post not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_on_load_post)
    if not bpy.app.timers.is_registered(_poll_sync):
        bpy.app.timers.register(_poll_sync, first_interval=1.0, persistent=True)


def unregister():
    if bpy.app.timers.is_registered(_poll_sync):
        bpy.app.timers.unregister(_poll_sync)
    if _on_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load_post)
    _signature.clear()
    del bpy.types.Scene.geo_layer_stack
    del bpy.types.Scene.geo_layers_index
    del bpy.types.Scene.geo_layers
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
