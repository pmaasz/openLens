#!/usr/bin/env python3
"""One-element systems can be reduced to a standalone Lens (#822)."""

import unittest

from openlens.fields import FieldPoint
from openlens.lens import Lens
from openlens.optical_system import OpticalSystem, as_system, create_doublet


class TestToStandaloneLens(unittest.TestCase):
    def test_wrapped_lens_round_trips_with_system_level_settings(self):
        lens = Lens(
            name="Original",
            radius_of_curvature_1=50.0,
            radius_of_curvature_2=-50.0,
            thickness=5.0,
            diameter=25.4,
            material="BK7",
            clear_aperture_1=22.0,
            conic_constant_1=-0.2,
            metadata={"tolerances": [{"kind": "radius", "value": 0.1}]},
            image_plane_x_mm=42.0,
            fields=[FieldPoint(angle_deg=5.0)],
            object_distance_mm=250.0,
        )
        system = as_system(lens)
        system.name = "Imported File"

        standalone = system.to_standalone_lens()

        self.assertIsNotNone(standalone)
        self.assertIsNot(standalone, lens)
        self.assertNotEqual(standalone.id, lens.id)
        self.assertEqual(standalone.name, "Imported File")
        self.assertAlmostEqual(standalone.radius_of_curvature_1, 50.0)
        self.assertAlmostEqual(standalone.radius_of_curvature_2, -50.0)
        self.assertAlmostEqual(standalone.thickness, 5.0)
        self.assertAlmostEqual(standalone.clear_aperture_1, 22.0)
        self.assertAlmostEqual(standalone.conic_constant_1, -0.2)
        self.assertAlmostEqual(standalone.image_plane_x_mm, 42.0)
        self.assertAlmostEqual(standalone.object_distance_mm, 250.0)
        self.assertEqual([f.angle_deg for f in standalone.fields], [5.0])
        self.assertIn("tolerances", standalone.metadata)

    def test_multi_element_system_is_not_reducible(self):
        self.assertIsNone(create_doublet(diameter=25.0).to_standalone_lens())

    def test_aperture_stop_keeps_the_assembly(self):
        system = as_system(Lens())
        # A one-element system has no gap to hold a stop, but a stale marker
        # must still block reduction rather than be silently dropped.
        system.aperture_stop_gap = 0
        self.assertIsNone(system.to_standalone_lens())

    def test_casing_keeps_the_assembly(self):
        system = as_system(Lens())
        system.set_casing(None)
        system.casing = object()
        self.assertIsNone(system.to_standalone_lens())

    def test_element_alignment_keeps_the_assembly(self):
        system = as_system(Lens())
        system.set_element_alignment(0, decenter_y=1.0)
        self.assertIsNone(system.to_standalone_lens())

    def test_non_zero_air_gap_keeps_the_assembly(self):
        system = as_system(Lens())
        from openlens.optical_system import AirGap

        system.air_gaps = [AirGap(thickness=12.0, position=5.0)]
        self.assertIsNone(system.to_standalone_lens())

    def test_multiple_configurations_keep_the_assembly(self):
        system = as_system(Lens())
        system.add_configuration("Configuration 2")
        self.assertIsNone(system.to_standalone_lens())

    def test_an_empty_or_two_element_node_tree_keeps_the_assembly(self):
        system = OpticalSystem(name="Empty")
        self.assertIsNone(system.to_standalone_lens())


if __name__ == "__main__":
    unittest.main()
