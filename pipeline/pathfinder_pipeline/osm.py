"""Read an OSM extract into walkable ways and points of interest.

The walking rules from CLAUDE.md live here: which ways are in the graph, how roads are classed,
and the pavement rule (roads only where there is a pavement).
"""
from __future__ import annotations

import collections
from dataclasses import dataclass, field

import osmium

# Path-like ways. Always walkable unless access says otherwise.
PATH_TYPES = {"footway", "path", "track", "bridleway", "steps", "pedestrian"}
# Roads assumed to have a pavement unless tagged otherwise (UK OSM rarely tags these).
ASSUMED_PAVEMENT = {"residential", "living_street"}
# Roads that need a mapped pavement to be included.
PAVEMENT_REQUIRED = {
    "service", "unclassified", "tertiary", "tertiary_link", "secondary", "secondary_link",
    "primary", "primary_link", "trunk", "trunk_link", "road",
}
QUIET_ROADS = {"residential", "living_street", "service", "unclassified", "road"}
NEVER = {"motorway", "motorway_link", "construction", "proposed", "raceway", "bus_guideway", "escape", "corridor"}

FOOT_YES = {"yes", "designated", "permissive"}
ACCESS_NO = {"no", "private"}
PAVEMENT_YES = {"both", "left", "right", "yes"}

PAVED = {"paved", "asphalt", "concrete", "concrete:plates", "concrete:lanes", "paving_stones", "sett",
         "cobblestone", "unhewn_cobblestone", "metal", "wood", "bricks", "chipseal"}
UNPAVED = {"unpaved", "gravel", "fine_gravel", "compacted", "dirt", "earth", "ground", "grass", "mud",
           "sand", "pebblestone", "rock", "woodchips", "grass_paver"}

# Road class stored on edges. The router turns these into cost factors.
PATH, QUIET_ROAD, BUSY_ROAD, NO_PAVEMENT = 0, 1, 2, 3
# Roads without a pavement that may be kept as short connectors when the region allows it.
CONNECTOR_ROADS = {"service", "unclassified", "road", "tertiary", "tertiary_link"}
SURFACE_UNKNOWN, SURFACE_PAVED, SURFACE_UNPAVED = 0, 1, 2

# OSM designation tag to the rowmaps path type codes used for prow_type.
DESIGNATION = {
    "public_footpath": 1, "public_bridleway": 2, "restricted_byway": 3, "byway_open_to_all_traffic": 4,
}

POI_RULES = [
    ("cafe", lambda t: t.get("amenity") == "cafe"),
    ("pub", lambda t: t.get("amenity") in ("pub", "bar") or t.get("amenity") == "biergarten"),
    ("toilets", lambda t: t.get("amenity") == "toilets"),
    ("bench", lambda t: t.get("amenity") == "bench" or t.get("leisure") == "picnic_table"),
    ("viewpoint", lambda t: t.get("tourism") == "viewpoint"),
    ("car_park", lambda t: t.get("amenity") == "parking" and t.get("access", "yes") not in ACCESS_NO),
    ("station", lambda t: t.get("railway") in ("station", "halt") and t.get("usage") != "industrial"),
    ("bus_stop", lambda t: t.get("highway") == "bus_stop"),
    ("stile", lambda t: t.get("barrier") == "stile"),
    ("gate", lambda t: t.get("barrier") in ("gate", "kissing_gate", "swing_gate", "wicket_gate")),
]


def poi_type(tags) -> str | None:
    for name, rule in POI_RULES:
        if rule(tags):
            return name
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


def classify_way(t, connectors: bool = False) -> tuple[str, int | None]:
    """Decide whether a way is in the walking graph.

    Returns (reason, road_class). road_class is None when the way is left out, and reason says why.
    With connectors=True, quiet roads without a pavement are kept as NO_PAVEMENT; the graph step
    then keeps only short stretches of them.
    """
    hw = t.get("highway")
    if hw is None or hw in NEVER:
        return "not_highway", None
    if t.get("area") == "yes":
        return "area", None
    foot = t.get("foot")
    if foot is None and t.get("designation") in DESIGNATION:
        foot = "designated"  # A public right of way is open on foot whatever access= says.
    if foot == "no" or t.get("access") == "no" and foot not in FOOT_YES:
        return "foot_no", None
    if t.get("access") in ACCESS_NO and foot not in FOOT_YES:
        return "private", None

    if hw in PATH_TYPES:
        return "path", PATH
    if hw == "cycleway":
        return ("path", PATH) if foot in FOOT_YES else ("cycleway_no_foot", None)

    pavement = _has_pavement(t)
    if hw in ASSUMED_PAVEMENT:
        if pavement == "no":
            return "road_no_pavement", None
        if pavement == "separate":
            return "road_pavement_separate", None
        return "road", QUIET_ROAD
    if hw in PAVEMENT_REQUIRED:
        if pavement == "yes":
            return "road", QUIET_ROAD if hw in QUIET_ROADS else BUSY_ROAD
        if pavement == "separate":
            return "road_pavement_separate", None
        if foot in ("designated",) and hw in ("service", "unclassified", "road"):
            # Lanes signed as footpaths (often a right of way along a private drive).
            return "path", PATH
        if connectors and hw in CONNECTOR_ROADS:
            return "road_connector", NO_PAVEMENT
        return "road_no_pavement", None
    if foot in FOOT_YES:
        return "path", PATH
    return "other_highway", None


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


@dataclass
class Poi:
    type: str
    name: str | None
    lon: float
    lat: float
    opening_hours: str | None
    osm: str


@dataclass
class OsmData:
    ways: list[Way] = field(default_factory=list)
    pois: list[Poi] = field(default_factory=list)
    barrier_nodes: dict[int, str] = field(default_factory=dict)  # node id -> 'stile' | 'gate'
    excluded: collections.Counter = field(default_factory=collections.Counter)  # (reason, highway) -> count
    no_pavement_roads: list = field(default_factory=list)  # coords of roads left out by the pavement rule
    header: dict = field(default_factory=dict)


def read(path: str, connectors: bool = False) -> OsmData:
    out = OsmData()
    reader = osmium.io.Reader(path, osmium.osm.osm_entity_bits.NOTHING)
    h = reader.header()
    out.header = {
        "replication_timestamp": h.get("osmosis_replication_timestamp") or "",
        "replication_url": h.get("osmosis_replication_base_url") or "",
        "replication_sequence": h.get("osmosis_replication_sequence_number") or "",
    }
    reader.close()

    fp = osmium.FileProcessor(path).with_locations()
    for o in fp:
        if o.is_node():
            if not o.tags:
                continue
            ptype = poi_type(o.tags)
            if ptype is None:
                continue
            if ptype in ("stile", "gate"):
                out.barrier_nodes[o.id] = ptype
            out.pois.append(Poi(ptype, o.tags.get("name"), o.location.lon, o.location.lat,
                                o.tags.get("opening_hours"), f"n{o.id}"))
        elif o.is_way():
            t = o.tags
            if "highway" in t:
                reason, rc = classify_way(t, connectors)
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
                        nodes.append(n.ref)
                        coords.append((n.location.lon, n.location.lat))
                    if len(nodes) >= 2:
                        out.ways.append(Way(o.id, nodes, coords, rc, surface_class(t, rc),
                                            t.get("highway") == "steps",
                                            DESIGNATION.get(t.get("designation", ""), 0)))
            ptype = poi_type(t)
            if ptype in ("cafe", "pub", "toilets", "viewpoint", "car_park", "station"):
                pts = [(n.location.lon, n.location.lat) for n in o.nodes if n.location.valid()]
                if pts:
                    lon = sum(p[0] for p in pts) / len(pts)
                    lat = sum(p[1] for p in pts) / len(pts)
                    out.pois.append(Poi(ptype, t.get("name"), lon, lat, t.get("opening_hours"), f"w{o.id}"))
    return out
