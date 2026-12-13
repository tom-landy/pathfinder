"""Read an OSM extract into walkable ways, barriers and points of interest.

The walking rules from CLAUDE.md live here: which ways are in the graph, how roads are classed,
and the pavement rule (roads only where there is a pavement, plus short connector lanes when the
region's build uses the connectors rule).
"""
from __future__ import annotations

import collections
import re
from dataclasses import dataclass, field

import osmium

# Path-like ways. Walkable unless access says otherwise.
PATH_TYPES = {"footway", "path", "track", "bridleway", "steps", "pedestrian"}
# Roads assumed to have a pavement unless tagged otherwise (UK OSM rarely tags these).
ASSUMED_PAVEMENT = {"residential", "living_street"}
# Roads that need a mapped pavement to be included.
PAVEMENT_REQUIRED = {
    "service", "unclassified", "tertiary", "tertiary_link", "secondary", "secondary_link",
    "primary", "primary_link", "road",
}
QUIET_ROADS = {"residential", "living_street", "service", "unclassified", "road"}
# Never walkable. Trunk roads are out whatever their pavement tags say (CLAUDE.md); a pavement
# mapped as its own footway beside a trunk road is still included as a path.
NEVER = {"motorway", "motorway_link", "trunk", "trunk_link", "construction", "proposed", "raceway",
         "bus_guideway", "escape", "corridor", "platform", "elevator"}

FOOT_YES = {"yes", "designated", "permissive"}
# foot= values that mean "don't route walkers here". use_sidepath means a separate pavement is mapped.
FOOT_NO = {"no", "private", "prohibited", "discouraged", "use_sidepath", "customers", "permit", "destination_only"}
# access= values that close a way to walkers unless foot= says otherwise. agricultural/forestry are left out
# on purpose: UK mappers often put them on farm tracks that carry footpaths.
ACCESS_NO = {"no", "private", "customers", "permit", "military"}
PAVEMENT_YES = {"both", "left", "right", "yes"}

PAVED = {"paved", "asphalt", "concrete", "concrete:plates", "concrete:lanes", "paving_stones", "sett",
         "cobblestone", "unhewn_cobblestone", "metal", "wood", "bricks", "chipseal"}
UNPAVED = {"unpaved", "gravel", "fine_gravel", "compacted", "dirt", "earth", "ground", "grass", "mud",
           "sand", "pebblestone", "rock", "woodchips", "grass_paver"}

# Road class stored on edges. The router turns these into cost factors.
PATH, QUIET_ROAD, BUSY_ROAD, NO_PAVEMENT, NO_PAVEMENT_FAST = 0, 1, 2, 3, 4
NO_PAVEMENT_CLASSES = {NO_PAVEMENT, NO_PAVEMENT_FAST}
SURFACE_UNKNOWN, SURFACE_PAVED, SURFACE_UNPAVED = 0, 1, 2

# Roads without a pavement that may be kept as short connectors (connectors rule only).
CONNECTOR_ROADS = {"residential", "service", "unclassified", "road", "tertiary", "tertiary_link"}
# Service roads that are never useful connectors.
SERVICE_NOT_CONNECTOR = {"driveway", "parking_aisle", "emergency_access", "drive-through", "alley"}
# Connector lanes are capped by kind: tertiary roads carry more traffic so get a shorter cap, and tertiary
# roads at the national limit (or signed 50 mph and over) the shortest: enough to cross or to jog between paths.
LANE_TERTIARY, LANE_TERTIARY_FAST, LANE_OTHER = "tertiary", "tertiary_fast", "lane"

# OSM designation tag to the rowmaps path type codes used for prow_type.
DESIGNATION = {
    "public_footpath": 1, "public_bridleway": 2, "restricted_byway": 3, "byway_open_to_all_traffic": 4,
}

# Destination and amenity POIs. Stiles and gates are handled as barriers, not here.
POI_RULES = [
    ("cafe", lambda t: t.get("amenity") == "cafe"),
    ("pub", lambda t: t.get("amenity") in ("pub", "bar", "biergarten")),
    ("toilets", lambda t: t.get("amenity") == "toilets"),
    ("bench", lambda t: t.get("amenity") == "bench" or t.get("leisure") == "picnic_table"),
    ("viewpoint", lambda t: t.get("tourism") == "viewpoint"),
    ("car_park", lambda t: t.get("amenity") == "parking" and t.get("access", "yes") not in ACCESS_NO),
    ("station", lambda t: t.get("railway") in ("station", "halt") and t.get("usage") != "industrial"),
    ("bus_stop", lambda t: t.get("highway") == "bus_stop"),
]
AREA_POIS = {"cafe", "pub", "toilets", "viewpoint", "car_park", "station", "place"}

# Places worth walking to: castles, abbeys, nature reserves, National Trust and English Heritage sites...
# Stored as POI type "place" with a subtype. The operator is kept when it is one of these bodies, so the app can
# badge it. OSM tags the operator on only some of them, so places are found by what they are, not who runs them.
PLACE_OPERATORS = ("National Trust", "English Heritage", "Woodland Trust", "Wildlife Trust", "RSPB")
# Things an operator also runs that are not places in themselves.
NOT_A_PLACE = {"parking", "information", "bench", "toilets", "playground", "cafe", "restaurant", "shop",
               "waste_basket", "drinking_water", "picnic_table", "fuel"}
WALK_ROUTES = {"hiking", "foot", "walking"}

# Green space: walking through these feels like a walk, not a trip down the street. Edges mostly inside one are
# marked is_green, and the router prefers them to alleys and estate footways. Private gardens and grass verges are
# left out on purpose.
GREEN = {
    "leisure": {"park", "nature_reserve", "common", "recreation_ground", "garden"},
    "landuse": {"forest", "meadow", "village_green", "recreation_ground", "farmland", "orchard", "vineyard"},
    "natural": {"wood", "heath", "scrub", "grassland", "wetland", "fell", "beach"},
}


def is_green_area(t) -> bool:
    if t.get("access") in ("private", "no"):
        return False
    if t.get("leisure") == "garden" and t.get("garden:type") == "residential":
        return False
    return any(t.get(k) in v for k, v in GREEN.items())


def read_green(path: str):
    """Green areas as shapely polygons (lon/lat). A separate pass, because osmium assembles multipolygon
    relations (most woods and big parks) only in its area handler."""
    import shapely
    fab = osmium.geom.WKBFactory()
    out = []

    class Handler(osmium.SimpleHandler):
        def area(self, a):
            if is_green_area(a.tags):
                try:
                    out.append(shapely.from_wkb(fab.create_multipolygon(a)))
                except RuntimeError:
                    pass  # broken geometry in OSM: skip it

    Handler().apply_file(path, locations=True)
    return out

STILE = {"stile"}
GATE = {"gate", "kissing_gate", "swing_gate", "wicket_gate", "hampshire_gate", "lift_gate"}
# Barriers that only block a walker when tagged as closed.
SOLID_BARRIERS = {"wall", "fence", "hedge", "retaining_wall", "city_wall", "ditch"}


def poi_type(tags) -> str | None:
    for name, rule in POI_RULES:
        if rule(tags):
            return name
    return None


def place_operator(t) -> str | None:
    op = t.get("operator") or ""
    for name in PLACE_OPERATORS:
        if name.lower() in op.lower():
            return op.strip()
    return None


def place_kind(t) -> str | None:
    """Subtype for a named place to walk to, or None."""
    if not t.get("name") or t.get("access") in ("private", "no"):
        return None
    if t["name"].lower().startswith(("site of ", "former site")):
        return None  # nothing left to see
    h, tour, le = t.get("historic"), t.get("tourism"), t.get("leisure")
    if any(t.get(k) in NOT_A_PLACE for k in ("amenity", "tourism", "leisure")):
        return None
    if h in ("abbey", "monastery") or (h == "ruins" and t.get("ruins") in ("abbey", "monastery", "priory")) \
            or "abbey" in t["name"].lower() and h:
        return "abbey"
    if h == "castle" or t.get("castle_type"):
        return "castle"
    # Ruins, forts and old houses are everywhere in OSM, down to pump chambers. Keep the notable ones: a
    # Wikipedia or Wikidata link, a heritage listing, or a tourism tag.
    if h in ("ruins", "fort", "manor", "windmill") and (
            t.get("wikidata") or t.get("wikipedia") or t.get("heritage") or t.get("tourism")):
        return "historic"
    if tour == "museum":
        return "museum"
    if le == "nature_reserve":
        return "nature_reserve"
    if le == "park" and ("country park" in t["name"].lower() or t.get("designation") == "country_park"):
        return "country_park"
    if le == "garden" and (tour == "attraction" or place_operator(t) or t.get("garden:type") == "botanical"):
        return "garden"
    if tour == "attraction":
        return "attraction"
    if place_operator(t):
        if t.get("landuse") == "forest" or t.get("natural") == "wood":
            return "wood"
        if t.get("tourism") or t.get("historic") or t.get("leisure") or t.get("landuse") or t.get("natural") \
                or t.get("boundary") == "protected_area" or t.get("building"):
            return "estate"
    return None


def barrier_kind(tags) -> str | None:
    """'blocked', 'stile', 'gate' or None for a node's barrier tags."""
    b = tags.get("barrier")
    if b is None:
        return None
    foot, access = tags.get("foot"), tags.get("access")
    closed = (tags.get("locked") == "yes" or foot in FOOT_NO
              or (access in ACCESS_NO and foot not in FOOT_YES))
    if closed or (b in SOLID_BARRIERS and foot not in FOOT_YES):
        return "blocked"
    if b in STILE:
        return "stile"
    if b in GATE:
        return "gate"
    return None


def _has_pavement(t) -> str:
    """Return 'yes', 'separate', 'no' or 'unknown' for a road's pavement."""
    vals = [t.get("sidewalk"), t.get("sidewalk:both"), t.get("sidewalk:left"), t.get("sidewalk:right")]
    vals = [v for v in vals if v]
    if any(v in PAVEMENT_YES for v in vals):
        return "yes"
    if any(v == "separate" for v in vals):
        return "separate"
    if vals and all(v in ("no", "none") for v in vals):
        return "no"
    return "unknown"


_MPH = re.compile(r"^\s*(\d+)\s*mph\s*$")


def _fast_road(t) -> bool:
    """True if the road is signed 50 mph or more, or at the national speed limit."""
    if t.get("maxspeed:type", "").startswith("GB:nsl") or t.get("maxspeed", "").startswith("GB:nsl"):
        return True
    m = _MPH.match(t.get("maxspeed", ""))
    return bool(m) and int(m.group(1)) >= 50


def classify_way(t, connectors: bool = False) -> tuple[str, int | None, str]:
    """Decide whether a way is in the walking graph.

    Returns (reason, road_class, lane). road_class is None when the way is left out, and reason says why.
    lane is '' except for NO_PAVEMENT connector roads, where it says which length cap applies.
    """
    hw = t.get("highway")
    if hw is None or hw in NEVER:
        return "not_highway", None, ""
    if t.get("area") == "yes":
        return "area", None, ""
    if t.get("indoor") == "yes":
        return "indoor", None, ""
    foot = t.get("foot")
    if foot is None and t.get("designation") in DESIGNATION:
        foot = "designated"  # A public right of way is open on foot whatever access= says.
    if foot in FOOT_NO:
        return "foot_no", None, ""
    if t.get("access") in ACCESS_NO and foot not in FOOT_YES:
        return "private", None, ""

    if hw in PATH_TYPES:
        return "path", PATH, ""
    if hw == "cycleway":
        return ("path", PATH, "") if foot in FOOT_YES else ("cycleway_no_foot", None, "")

    pavement = _has_pavement(t)
    if pavement == "separate":
        return "road_pavement_separate", None, ""

    if hw in ASSUMED_PAVEMENT:
        if pavement != "no" or hw == "living_street":
            return "road", QUIET_ROAD, ""  # living streets are shared space, walkable either way
        if foot == "designated":
            return "path", PATH, ""
        if connectors:
            return "road_connector", NO_PAVEMENT, LANE_OTHER
        return "road_no_pavement", None, ""

    if hw in PAVEMENT_REQUIRED:
        if pavement == "yes":
            return "road", (QUIET_ROAD if hw in QUIET_ROADS else BUSY_ROAD), ""
        if foot in FOOT_YES and hw in ("service", "unclassified", "road"):
            # Lanes and drives explicitly open on foot: promenades, park drives, footpaths along private drives.
            return "path", PATH, ""
        if connectors and hw in CONNECTOR_ROADS:
            if hw == "service" and t.get("service") in SERVICE_NOT_CONNECTOR:
                return "road_no_pavement", None, ""
            if hw.startswith("tertiary"):
                if _fast_road(t):
                    return "road_connector", NO_PAVEMENT_FAST, LANE_TERTIARY_FAST
                return "road_connector", NO_PAVEMENT, LANE_TERTIARY
            return "road_connector", NO_PAVEMENT, LANE_OTHER
        return "road_no_pavement", None, ""

    if foot in FOOT_YES:
        return "path", PATH, ""
    return "other_highway", None, ""


def surface_class(t, road_class: int) -> int:
    s = t.get("surface")
    if s in PAVED:
        return SURFACE_PAVED
    if s in UNPAVED:
        return SURFACE_UNPAVED
    if road_class != PATH:
        return SURFACE_PAVED
    if t.get("highway") in ("pedestrian", "steps") or t.get("footway") in ("sidewalk", "crossing"):
        return SURFACE_PAVED
    return SURFACE_UNKNOWN


@dataclass
class Way:
    osm_id: int
    nodes: list[int]
    coords: list[tuple[float, float]]  # (lon, lat)
    road_class: int
    surface: int
    is_steps: bool
    prow_designation: int
    lane: str = ""            # connector cap kind for NO_PAVEMENT ways
    highway: str = ""
    foot_tagged: bool = False  # foot=yes/designated/permissive (or implied by a PROW designation)


@dataclass
class Poi:
    type: str
    name: str | None
    lon: float
    lat: float
    opening_hours: str | None
    osm: str
    subtype: str | None = None
    operator: str | None = None


@dataclass
class WalkRoute:
    """A named walking route (OSM route relation): National Trails, regional paths, local waymarked walks."""
    osm_id: int
    name: str
    network: str        # iwn, nwn, rwn, lwn or ""
    operator: str | None
    ref: str | None
    way_ids: list[int]


@dataclass
class OsmData:
    ways: list[Way] = field(default_factory=list)
    pois: list[Poi] = field(default_factory=list)
    barrier_nodes: dict[int, str] = field(default_factory=dict)  # node id -> 'stile' | 'gate' | 'blocked'
    barrier_coords: dict[int, tuple[float, float]] = field(default_factory=dict)
    excluded: collections.Counter = field(default_factory=collections.Counter)  # (reason, highway) -> count
    no_pavement_roads: list = field(default_factory=list)  # coords of roads left out by the pavement rule
    header: dict = field(default_factory=dict)
    walks: list[WalkRoute] = field(default_factory=list)
    way_coords: dict[int, list[tuple[float, float]]] = field(default_factory=dict)  # member ways of walks


def _centroid(pts):
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts = pts[:-1]  # closed way: don't count the first vertex twice
    return sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)


def _poi(ptype, t, lon, lat, osm) -> Poi:
    sub = place_kind(t) if ptype == "place" else None
    return Poi(ptype, t.get("name"), lon, lat, t.get("opening_hours"), osm, sub,
               place_operator(t) if ptype == "place" else None)


def poi_type_or_place(t) -> str | None:
    return poi_type(t) or ("place" if place_kind(t) else None)


def read(path: str, connectors: bool = False) -> OsmData:
    """Read walkable ways, barriers, POIs, places and named walking routes.
    Relations are read first (walks, and places mapped as multipolygons), then their member ways' geometry is
    collected in the main pass."""
    out = OsmData()
    place_rels = []  # (relation id, tags, outer way ids)
    for o in osmium.FileProcessor(path, osmium.osm.RELATION):
        t = o.tags
        ways = [m.ref for m in o.members if m.type == "w"]
        if t.get("type") == "route" and t.get("route") in WALK_ROUTES and t.get("name") and ways:
            out.walks.append(WalkRoute(o.id, t.get("name"), t.get("network", ""), t.get("operator"), t.get("ref"),
                                       ways))
        elif t.get("type") in ("multipolygon", "boundary") and place_kind(t):
            outer = [m.ref for m in o.members if m.type == "w" and m.role in ("outer", "")]
            if outer:
                place_rels.append((o.id, dict(t), outer))
    want = {w for r in out.walks for w in r.way_ids} | {w for _, _, ws in place_rels for w in ws}
    reader = osmium.io.Reader(path, osmium.osm.osm_entity_bits.NOTHING)
    h = reader.header()
    out.header = {
        "replication_timestamp": h.get("osmosis_replication_timestamp") or "",
        "replication_url": h.get("osmosis_replication_base_url") or "",
        "replication_sequence": h.get("osmosis_replication_sequence_number") or "",
    }
    reader.close()

    for o in osmium.FileProcessor(path).with_locations():
        if o.is_node():
            if not o.tags or not o.location.valid():
                continue
            kind = barrier_kind(o.tags)
            if kind:
                out.barrier_nodes[o.id] = kind
                out.barrier_coords[o.id] = (o.location.lon, o.location.lat)
            ptype = poi_type_or_place(o.tags)
            if ptype:
                out.pois.append(_poi(ptype, o.tags, o.location.lon, o.location.lat, f"n{o.id}"))
        elif o.is_way():
            t = o.tags
            if o.id in want:
                out.way_coords[o.id] = [(n.location.lon, n.location.lat) for n in o.nodes if n.location.valid()]
            if "highway" in t:
                reason, rc, lane = classify_way(t, connectors)
                if rc is None:
                    out.excluded[(reason, t.get("highway"))] += 1
                    if reason == "road_no_pavement":
                        pts = [(n.location.lon, n.location.lat) for n in o.nodes if n.location.valid()]
                        if len(pts) >= 2:
                            out.no_pavement_roads.append(pts)
                else:
                    nodes, coords = [], []
                    for n in o.nodes:
                        if not n.location.valid():
                            continue
                        if nodes and nodes[-1] == n.ref:
                            continue  # repeated node
                        nodes.append(n.ref)
                        coords.append((n.location.lon, n.location.lat))
                    if len(nodes) >= 2:
                        foot = t.get("foot") or ("designated" if t.get("designation") in DESIGNATION else None)
                        out.ways.append(Way(o.id, nodes, coords, rc, surface_class(t, rc),
                                            t.get("highway") == "steps",
                                            DESIGNATION.get(t.get("designation", ""), 0),
                                            lane, t.get("highway"), foot in FOOT_YES))
            ptype = poi_type_or_place(t)
            if ptype in AREA_POIS:
                pts = [(n.location.lon, n.location.lat) for n in o.nodes if n.location.valid()]
                if pts:
                    lon, lat = _centroid(pts)
                    out.pois.append(_poi(ptype, t, lon, lat, f"w{o.id}"))
    for rid, t, outer in place_rels:
        pts = [p for w in outer for p in out.way_coords.get(w, [])]
        if pts:
            lon, lat = _centroid(pts)
            out.pois.append(_poi("place", t, lon, lat, f"r{rid}"))
    return out
