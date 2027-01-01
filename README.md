# AVL GeoViz

A Blender extension from NCSA's Advanced Visualization Lab for the I-GUIDE
geospatial work: country boundaries on a globe or flat map, OpenStreetMap
and GeoJSON import, GPX tracks, and trade-flow emission objects. Its Python
dependencies (geopandas, rasterio, osmnx, scipy, databpy, nodebpy,
d3blender, ...) are bundled, so it works on a stock Blender install.

Requires Blender 5.2 or later; on macOS, Apple Silicon and macOS 15 or
later (rasterio's macOS wheels need it).

## Installing

Download the zip for your platform (`linux_x64`, `macos_arm64` or
`windows_x64`) from the [releases page](https://github.com/matthewturk/blender-avl-geoviz/releases)
and install it with **Edit > Preferences > Get Extensions > Install from
Disk**.

## Tools

**3D Viewport sidebar > AVL GIS**

Rarely changed options are in collapsed sub-panels.

- **Area & Features**: the area and the OpenStreetMap features that both
  importers below fetch.
  - **Area**: a south,west,north,east box (paste it with any separators),
    or **From Center**, which takes a point and a size in km. Or set it
    without coordinates:
    - **From View** / **From Camera**: the part of the globe the 3D
      Viewport or the scene camera shows (globe only).
    - **Find a place**: type a name (a city, park, county, neighbourhood)
      and pick a result. Uses OpenStreetMap's Nominatim when online access
      is on, otherwise the bundled list of cities (population 15,000+),
      with a box sized roughly by population.
    - The box is drawn on the globe as an orange outline (toggle next to
      From Camera), solid where it faces you and faint behind the globe. The panel
    shows the box's size as you edit it. It catches swapped lat/lon
    order, reversed or antimeridian-crossing boxes and typos before
    anything is fetched.
  - **Features**: presets from Everything through Buildings + Streets,
    Buildings, Streets, Major Roads, Rail, Water, Parks and more, or your
    own tag filters (`key`, `key=value`, `key=a|b`). Each preset has a
    recommended area, sized to how dense its features are (about 1 km² for
    Everything, 4 km² for buildings, 500 km² for major roads). Imports ask
    first above it and refuse above Area Limit (10x by default) times it.
  - **Request Limits**: Max Features, response size, timeout and the
    Overpass endpoint. If the main Overpass server is busy, use another
    public instance.
- **Globe & World Map**: where the importers under it place data (globe or
  flat world map).
  - **Country Wireframes**: country and continent boundaries from Natural
    Earth, with marker objects carrying each country's names and ISO/M49
    codes.
  - **GeoJSON Import**.
  - **OpenStreetMap**: imports the Area & Features selection as
    one wireframe or curve object per feature, carrying its OSM tags. A
    raw Overpass query can be used instead under Advanced Query.
  - **Layers** (top of the AVL GIS tab): one list of everything on the
    map, like a globe viewer's layer panel, whatever is selected.
    - Raster layers (GeoTIFFs and Area Imagery) are draped by
      longitude/latitude on the *layer surfaces*: the reference globe, plus
      any objects you add with **Add Selected** (Fill Polygons outlines,
      for example). Each raster has an eye toggle and an opacity slider,
      and list order is draw order, top first. A request split into
      patches is one layer. The list's **+** adds a GeoTIFF.
    - Vector layers are found automatically: country and continent sets,
      GeoJSON and OSM imports (archived ones too), GPX files, Flat GIS
      imports, and GeoTIFFs or imagery made as objects. Their eye hides the
      collection or object in the viewport and in renders. **Add Active
      Collection** lists any other collection; **-** takes one off the list
      without deleting it.
    - **Zoom to Layer** turns the view to face the layer.
    - Every raster shown is one shader, the `Geo Layers` group, in front of
      each surface's Base Color. EEVEE may fail to compile it with many
      image textures; the panel warns above 16. Cycles has no such limit.
    - Each raster is used as **Color** or **Height** (in its details below
      the list, or **Use As** when adding a GeoTIFF). Color layers have
      Brightness, Contrast and Saturation, applied to that raster only.
      Height layers take **Meters per Value** (1 for a DEM in meters, the
      full range for a 0-1 heightmap) and an **Offset**, and can also show
      their colors or contour lines. Height layers stack like color ones:
      the top one wins where it has data, blended by its opacity. Their
      8-bit images are read as data (Non-Color).
    - **Height**: one **Exaggeration** for all height layers (1 is true
      scale: elevation relative to the globe's radius as 6,371 km, or the
      flat map's own meters per degree), **Bump** strength and **Clamp at
      Sea Level**. Height always shades as bump, so relief shows in EEVEE
      and the viewport with no geometry change.
    - **Surface Modifiers**: the modifier stack of the layer surfaces, all
      at once (**All Surfaces**) or the active one: add, reorder, toggle
      and remove Height Displacement, Subdivision, Smooth, Displace or any
      Geometry Nodes modifier group. **Height Displacement** (the
      `Geo Displace` group) raises the mesh by the height layers, radially
      on the globe and along Z on flat maps; its **Detail** subdivides
      first and keeps the globe round. On a displaced surface the bump
      only adds detail finer than the mesh, so relief isn't shaded twice.
      Edit settings on the active surface, then **Copy to All Surfaces**.
  - **Imagery**: Blue Marble or a raster file on the globe. **Globe
    Segments** (256 by default) sets how finely the reference globe is
    built; changing it rebuilds an existing globe in place.
    - Both leave hand work alone. The imagery lives in its own
      `Geo Blue Marble` node group (outputs Color and Clouds), and applying
      it again only rebuilds that group, not the globe material around it.
      A globe material from an older version is converted once. Globe
      Segments writes the new sphere into the same mesh, so the mesh, its
      materials and custom properties are kept.
    - **Area Imagery**: fetches imagery for the Area & Features box from
      public-domain or NASA sources and places it as a new object covering
      the box or, by default, as one layer in the Layers list.
      Pick a source and a resolution in metres per pixel; the panel shows
      the level it will use, the tile count and the image size before
      anything downloads. Requests larger than **Patch Size** (4096 px a
      side by default) are split into a grid of patches, each its own
      object (kept together in one collection) or part of the one layer; patches overlap
      slightly so no seams show. Limits: 1000 tiles, 256 megapixels and 64
      patches per request; above 200 tiles it asks first. Fetches run in
      the background with progress in the status bar: press Esc or
      **Cancel Imagery Fetch** in the panel to stop, keeping the patches
      already made. Sources:
      USGS aerial imagery (US only, about 1-2 m), NASA's cloud-free Landsat
      2000 composite (global, 30 m), daily HLS Sentinel-2 and Landsat
      (global, 30 m; pick a date with a clear pass), daily VIIRS and MODIS
      (250 m) and Blue Marble Next Generation (500 m). The source's credit
      is stored on the image and shown in the Layers list. Tiles are
      cached in the extension's user folder; fetching the same request again
      updates what it made. Needs Allow Online Access.
    - **GeoTIFF Layers**: **Add GeoTIFF Layer** adds a GeoTIFF to the
      Layers list, draped over the layer surfaces (selected objects become
      surfaces too), on the globe or a flat map, by longitude/latitude. No UVs are
      needed. The GeoTIFF must be north-up and in longitude/latitude.
      Reproject other files first, e.g. `gdalwarp -t_srs EPSG:4326 in.tif
      out.tif`, or turn on **Reproject to Lon/Lat** in the file browser's
      options to warp them to EPSG:4326 in memory (fine for typical
      projected rasters; do datum shifts and antimeridian or polar data
      outside Blender).
      - Each file becomes a `GeoTIFF: <name>` layer group. Layers stack,
        and show what's below outside the raster and at nodata. The Layers
        panel shows the value range of a selected single-band layer. Files
        made before the Layers list keep their layers in each material;
        the GeoTIFF Layers panel still lists and edits those.
      - Three-band files are used as color; single-band files keep their
        raw values (the layer's Value output) and are colored with an
        editable color ramp.
      - **Import GeoTIFF as Object** makes a new object covering the
        file's extent (a patch of the globe, or a rectangle on a flat map)
        with the GeoTIFF as its layer. Re-importing the same file updates
        that object. On the globe it sits tens of metres above the
        sphere, just enough to clear the globe's faces, rather than at the
        Overlay Offset other overlays use (6 km at the default), so imagery
        doesn't float in close-ups.
      - A layer only shows on faces. Imported wireframes and curves have
        none until filled: select them and use **Fill Polygons** (also in
        GeoJSON Import). It adds a Geo Fill Polygons modifier, centered on
        each object, that fills the outlines in flat space and puts them
        back on the globe, subdividing large ones so they follow the
        sphere. Concave shapes and holes fill correctly. Add GeoTIFF Layer
        warns about objects with no faces, or faces with no material.
      - Flat objects only line up if they came from one of the importers
        here, which store each object's mapping on it.
  - **Longitude/latitude on imports**: meshes made by the importers here
    (GeoJSON/OSM wireframes, country boundaries, GPX, the Local Flat Map's
    source geometry and the reference globe) have per-point `geo_lon` and
    `geo_lat` attributes in degrees, for Named Attribute in Geometry Nodes
    or an Attribute node in shaders. Point markers have them as object
    properties. Curve-mode imports can't hold attributes, but like every
    import they carry the per-object mapping Add GeoTIFF Layer uses.
  - **Flat-space node groups**: creating the reference globe (or using
    Fill Polygons) also adds two geometry-node groups, **Geo Globe To Flat** and **Geo Flat To
    Globe**. Use them as nodes or as modifiers around operations that need
    local Z = 0, such as Fill Curve on an imported polygon: Globe To Flat
    → Fill Curve → Flat To Globe. Flat space is an equirectangular map
    in globe units centered on Center Latitude/Longitude (set both groups
    to the same values, near the feature), with height above the globe in
    Z. Only points move, so subdivide or resample in flat space if large
    faces need to follow the curve of the globe.
  - **GPX Import**: GPS tracks, routes and waypoints. Re-importing a file
    updates its objects in place.
- **Look Dev Hooks**: GeoViz doesn't make atmospheres, clouds or night
  lights; those are hand-made. It publishes what a hand-made setup needs to
  stay in step with the data:
  - Scene values (world space), updated every second: `geo_globe_radius`,
    `geo_globe_center`, `geo_units_per_meter` (true scale),
    `geo_exaggeration` and `geo_relief_scale` (as height layers are drawn).
    Drivers read them as `scene["geo_globe_radius"]`; shaders with an
    Attribute node of type View Layer.
  - **Add Globe Anchor**: an empty at the globe's center, scaled to its
    radius and following the globe. Parent an atmosphere shell or cloud
    layer to it: a child sphere of radius 1.02 stays 2% above the surface
    whatever the globe's size.
  - **Add Geo Sun**: a Sun light pointed from a date and time (UTC), over
    the subsolar point on the globe, or from the sky position at a chosen
    latitude/longitude on flat maps. Its rotation is driven by
    simple-expression drivers (no Python), so keyframing the time animates
    it in renders and on farms. `geo_sun_direction`, the unit vector toward
    the sun, is driven on the scene's World (read it with the same View
    Layer Attribute node, e.g. for day/night blending, or as
    `scene.world["geo_sun_direction"]`).
- **Local Flat Map**: builds a metric scene of the area, centered on it:
  extruded buildings, roads with widths and point markers from the
  selected features (other kinds of features in the preset are skipped),
  plus terrain, elevation and satellite imagery. Satellite imagery is
  USGS aerial imagery in the US (zoom up to 16, about 1-2 m) and NASA's
  30 m Landsat 2000 composite elsewhere, and is saved next to the .blend
  (or in the extension's user folder for an unsaved file).

The default area is about 1 km² around the UIUC Main Quad.

**Add > Data Visualization**
- **Constant-Mass Emission Generator**: turns a time series stored on a
  mesh or curve into emission times, one point per fixed amount of mass,
  and keeps itself up to date when the source changes.
- **Country Pair Batch Emitter**: the same for every country pair in a
  trade dataset, as one multi-curve object.

Their settings are in **Properties > Object** and in the Node Editor
sidebar's **Data Viz** tab.

## Moving from blender-config's startup scripts

These tools used to be loaded from blender-config's `scripts/startup`.
Operator and panel names are unchanged, and existing .blend files keep their
settings. The OSM area, preset and request limits are now shared by both
importers; a file saved with them in the old per-importer settings has them
copied into the shared ones when it's opened. The two copies can't be active at once; the extension
refuses to enable while the startup modules are loaded.

## Example scene

`examples/lookdev_example.py` builds a look-dev example (about 30 MB,
with every image packed; not kept in git):

```
blender --background --python examples/lookdev_example.py -- [OUT.blend] [--height DEM.tif]
```

It downloads NASA Blue Marble (via GIBS) and elevation from the AWS Terrain
Tiles, drapes the elevation as a Height layer at 30x with Geo Displace,
adds the Globe Anchor with a hand-made example atmosphere shell, and keys
the Geo Sun over a day so the terminator crosses the Himalaya. The file's
README text block explains which parts are GeoViz and which are hand-made.
Pass your own elevation with `--height`.

## Building

```bash
scripts/build_extension.sh <path/to/blender> dist                       # all three platforms
PLATFORMS=linux-x64 scripts/build_extension.sh <path/to/blender> dist   # just one
tests/run_smoke.sh <path/to/blender> dist/avl_geoviz-*-linux_x64.zip [--network]
```

The build needs [uv](https://docs.astral.sh/uv/). Dependencies are listed
in `requirements.in`; a `name @ git+URL` entry is built into a wheel from
its repository. `tests/run_smoke.sh` installs the zip into a throwaway
Blender profile and runs each tool once on small inline data.

Pushing a `v*` tag (e.g. `v1.0.1`) builds all three zips on GitHub Actions,
smoke-tests the Linux one and attaches them to a GitHub release. The tag has
to match `version` in `src/avl_geoviz/blender_manifest.toml`, or the build
fails. Pull requests and manual runs only build the zips, as a downloadable
workflow artifact.

License: GPL-3.0-or-later.
