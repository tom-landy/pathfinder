import unittest

from pathfinder_pipeline import osm as O


def cls(tags, connectors=False):
    return O.classify_way(tags, connectors)[1]


class ClassifyWay(unittest.TestCase):
    def test_paths(self):
        for hw in ("footway", "path", "track", "bridleway", "steps", "pedestrian"):
            self.assertEqual(cls({"highway": hw}), O.PATH, hw)

    def test_trunk_never_even_with_pavement(self):
        self.assertIsNone(cls({"highway": "trunk", "sidewalk": "both"}))
        self.assertIsNone(cls({"highway": "trunk_link", "sidewalk": "left"}, connectors=True))

    def test_roads_with_pavement(self):
        self.assertEqual(cls({"highway": "primary", "sidewalk": "both"}), O.BUSY_ROAD)
        self.assertEqual(cls({"highway": "unclassified", "sidewalk": "right"}), O.QUIET_ROAD)
        self.assertEqual(cls({"highway": "residential"}), O.QUIET_ROAD)  # pavement assumed

    def test_separate_pavement_means_use_the_footway(self):
        self.assertIsNone(cls({"highway": "primary", "sidewalk": "separate"}))
        self.assertIsNone(cls({"highway": "residential", "sidewalk:both": "separate"}, connectors=True))

    def test_restricted_foot_and_access(self):
        for foot in ("no", "private", "use_sidepath", "customers", "discouraged", "prohibited", "permit"):
            self.assertIsNone(cls({"highway": "footway", "foot": foot}), foot)
        for access in ("no", "private", "customers", "permit", "military"):
            self.assertIsNone(cls({"highway": "track", "access": access}), access)
        self.assertEqual(cls({"highway": "track", "access": "private", "foot": "yes"}), O.PATH)
        self.assertIsNone(cls({"highway": "footway", "indoor": "yes"}))

    def test_prow_designation_beats_private_access(self):
        self.assertEqual(cls({"highway": "track", "access": "private", "designation": "public_footpath"}), O.PATH)
        self.assertEqual(cls({"highway": "service", "access": "private", "designation": "public_bridleway"}), O.PATH)

    def test_service_open_on_foot_is_a_path(self):
        for foot in ("yes", "permissive", "designated"):
            self.assertEqual(cls({"highway": "service", "foot": foot}), O.PATH, foot)

    def test_residential_without_pavement(self):
        t = {"highway": "residential", "sidewalk": "no"}
        self.assertIsNone(cls(t))
        self.assertEqual(cls(t, connectors=True), O.NO_PAVEMENT)
        self.assertEqual(cls(dict(t, foot="designated")), O.PATH)
        self.assertEqual(cls({"highway": "living_street", "sidewalk": "no"}), O.QUIET_ROAD)

    def test_connectors(self):
        self.assertIsNone(cls({"highway": "unclassified"}))
        self.assertEqual(O.classify_way({"highway": "unclassified"}, True)[1:], (O.NO_PAVEMENT, O.LANE_OTHER))
        for s in ("driveway", "parking_aisle", "emergency_access"):
            self.assertIsNone(cls({"highway": "service", "service": s}, connectors=True), s)
        self.assertEqual(O.classify_way({"highway": "tertiary", "maxspeed": "30 mph"}, True)[1:],
                         (O.NO_PAVEMENT, O.LANE_TERTIARY))
        for t in ({"maxspeed": "60 mph"}, {"maxspeed": "50 mph"}, {"maxspeed:type": "GB:nsl_single"}):
            self.assertEqual(O.classify_way(dict(t, highway="tertiary"), True)[1:],
                             (O.NO_PAVEMENT_FAST, O.LANE_TERTIARY_FAST), t)
        self.assertIsNone(cls({"highway": "secondary"}, connectors=True))


class Barriers(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(O.barrier_kind({"barrier": "stile"}), "stile")
        self.assertEqual(O.barrier_kind({"barrier": "kissing_gate"}), "gate")
        self.assertEqual(O.barrier_kind({"barrier": "gate", "locked": "yes"}), "blocked")
        self.assertEqual(O.barrier_kind({"barrier": "gate", "access": "private"}), "blocked")
        self.assertEqual(O.barrier_kind({"barrier": "gate", "access": "private", "foot": "yes"}), "gate")
        self.assertEqual(O.barrier_kind({"barrier": "fence"}), "blocked")
        self.assertIsNone(O.barrier_kind({"barrier": "fence", "foot": "yes"}))
        self.assertIsNone(O.barrier_kind({"barrier": "bollard"}))

    def test_barrier_independent_of_poi(self):
        tags = {"barrier": "stile", "tourism": "viewpoint"}
        self.assertEqual(O.barrier_kind(tags), "stile")
        self.assertEqual(O.poi_type(tags), "viewpoint")


class Places(unittest.TestCase):
    def test_kinds(self):
        k = O.place_kind
        self.assertEqual(k({"name": "Bodiam Castle", "historic": "castle"}), "castle")
        self.assertEqual(k({"name": "Battle Abbey", "historic": "castle", "castle_type": "defensive"}), "abbey")
        self.assertEqual(k({"name": "Rye Harbour", "leisure": "nature_reserve"}), "nature_reserve")
        self.assertEqual(k({"name": "Seaford Museum", "tourism": "museum"}), "museum")
        self.assertEqual(k({"name": "Poohsticks Bridge", "tourism": "attraction"}), "attraction")
        self.assertEqual(k({"name": "Hollybush Wood", "natural": "wood", "operator": "National Trust"}), "wood")

    def test_not_places(self):
        k = O.place_kind
        self.assertIsNone(k({"historic": "castle"}))  # no name
        self.assertIsNone(k({"name": "Pump chamber", "historic": "ruins"}))  # not notable
        self.assertEqual(k({"name": "Priory", "historic": "ruins", "wikidata": "Q1"}), "historic")
        self.assertIsNone(k({"name": "NT car park", "amenity": "parking", "operator": "National Trust"}))
        self.assertIsNone(k({"name": "Info", "tourism": "information", "operator": "National Trust"}))
        self.assertIsNone(k({"name": "Private Castle", "historic": "castle", "access": "private"}))
        self.assertIsNone(k({"name": "Site of the Old Mill", "historic": "ruins", "wikidata": "Q2"}))
        self.assertIsNone(k({"name": "Town Park", "leisure": "park"}))
        self.assertEqual(k({"name": "Crowborough Country Park", "leisure": "park"}), "country_park")

    def test_operator(self):
        self.assertEqual(O.place_operator({"operator": "National Trust"}), "National Trust")
        self.assertEqual(O.place_operator({"operator": "Sussex Wildlife Trust"}), "Sussex Wildlife Trust")
        self.assertIsNone(O.place_operator({"operator": "Lewes District Council"}))

    def test_named_places_are_pois_but_amenities_win(self):
        self.assertEqual(O.poi_type_or_place({"name": "Castle Café", "amenity": "cafe", "historic": "castle"}), "cafe")
        self.assertEqual(O.poi_type_or_place({"name": "Lewes Castle", "historic": "castle"}), "place")


class Centroid(unittest.TestCase):
    def test_closed_way_counts_first_vertex_once(self):
        square = [(0, 0), (2, 0), (2, 2), (0, 2), (0, 0)]
        self.assertEqual(O._centroid(square), (1.0, 1.0))


class GreenArea(unittest.TestCase):
    def test_kinds(self):
        self.assertTrue(O.is_green_area({"leisure": "park"}))
        self.assertTrue(O.is_green_area({"natural": "wood"}))
        self.assertTrue(O.is_green_area({"landuse": "forest"}))
        self.assertFalse(O.is_green_area({"landuse": "residential"}))
        self.assertFalse(O.is_green_area({"building": "yes"}))

    def test_private_and_house_gardens(self):
        self.assertFalse(O.is_green_area({"leisure": "park", "access": "private"}))
        self.assertFalse(O.is_green_area({"leisure": "garden", "garden:type": "residential"}))


if __name__ == "__main__":
    unittest.main()
