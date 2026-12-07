#!/usr/bin/env python3
"""
Multi-element optical system design
Supports compound lenses, doublets, triplets with air gaps
"""

from typing import List, Optional, Dict, Any
from dataclasses import dataclass
import copy
import math
import json
import uuid
import logging
from datetime import datetime

from .lens import Lens, json_safe_radii, validate_image_plane_x
from .casing import Casing, casing_interference, validate_casing
from .aperture_shape import ApertureShape
from .constants import (
    EPSILON,
    WAVELENGTH_D_LINE,
    WAVELENGTH_C_LINE,
    WAVELENGTH_F_LINE,
    DEFAULT_MATERIAL_INDICES,
    DEFAULT_TEMPERATURE,
)
from .optical_node import (
    OpticalElement,
    OpticalAssembly,
    OpticalNode,
    modifier_from_dict,
)

try:
    from .material_database import get_material_database

    HAS_MATERIAL_DATABASE = True
except ImportError:
    get_material_database = None
    HAS_MATERIAL_DATABASE = False
from .vector3 import vec3
from .fields import FieldPoint, normalize_fields, validate_object_distance
from .atomic import atomic_write_text
from .validation import reject_non_finite_numbers, reject_oversized_file

logger = logging.getLogger(__name__)


@dataclass
class LensElement:
    """A lens element in an optical system"""

    lens: Lens
    position: float = 0.0  # Position along optical axis (mm)
    lens_id: Optional[str] = None  # Reference to lens ID for database persistence
    decenter_y: float = 0.0  # Lateral offset perpendicular to axis (mm)
    decenter_z: float = 0.0  # Lateral offset perpendicular to axis (mm)
    tilt_x: float = 0.0  # Tilt about x (deg)
    tilt_y: float = 0.0  # Tilt about y (deg)
    tilt_z: float = 0.0  # Roll about the optical axis (deg)

    def __post_init__(self) -> None:
        """Ensure the ID is set."""
        if self.lens_id is None and hasattr(self.lens, "id"):
            self.lens_id = self.lens.id

    @property
    def thickness(self) -> float:
        """The element's own thickness - the lens's, always.

        This used to be a copy taken when the element was built (or
        refreshed), and the copy went stale as soon as the lens changed. The
        stale value decided where the next element sat, so a thickness change
        moved the air gap instead of the elements behind it. Reading it from
        the lens makes the copy unnecessary.
        """
        return self.lens.thickness

    @thickness.setter
    def thickness(self, value: float) -> None:
        """Set the element's thickness - on the lens it holds.

        The element and its lens are one thing, so there is no second copy
        to keep in step.
        """
        self.lens.thickness = value

    def refresh(self, lens_lookup: Optional[dict] = None) -> None:
        """Update the lens reference if it exists in the lookup table"""
        if lens_lookup and self.lens_id in lens_lookup:
            self.lens = lens_lookup[self.lens_id]


@dataclass
class AirGap:
    """Air gap between lens elements"""

    thickness: float  # mm
    position: float = 0.0

    def __format__(self, format_spec):
        return format(self.thickness, format_spec)


DEFAULT_CONFIG_NAME = "Configuration 1"


# Keys OpticalSystem.to_dict emits; the flat metadata blob carries these
# alongside the user's own settings, so from_dict subtracts them to keep
# metadata to what has no home on the model.
_SYSTEM_SERIALIZED_KEYS = frozenset(
    {
        "id",
        "name",
        "type",
        "created_at",
        "modified_at",
        "aperture_stop_gap",
        "aperture_stop_diameter",
        "aperture_stop_shape",
        "elements",
        "air_gaps",
        "metadata",
        # Serialized by us, so it must not also be treated as a user setting
        # that happens to have no home on the model.
        "node_tree",
        "thermal_state_temperature",
        "image_plane_x_mm",
        "fields",
        "object_distance_mm",
        "casing",
        "configurations",
        "active_config",
    }
)


class OpticalSystem:
    """Multi-element optical system"""

    def __init__(
        self,
        name: str = "Optical System",
        metadata: Optional[Dict[str, Any]] = None,
        casing: Optional[Casing] = None,
    ):
        self.id = uuid.uuid4().hex
        self.created_at = datetime.now().isoformat()
        self.modified_at = datetime.now().isoformat()
        self.name = name
        self.elements: List[LensElement] = []
        self.air_gaps: List[AirGap] = []
        self.casing: Optional[Casing] = casing
        # Free-form settings with no dedicated column (a system's tolerance
        # set, for instance). A real attribute so it can be serialized; see
        # the matching note in Lens.
        self.metadata: Dict[str, Any] = dict(metadata) if metadata else {}
        # Aperture stop: index into air_gaps where the stop sits, plus its
        # circumscribed diameter (mm) and opening shape. None gap = no stop.
        self.aperture_stop_gap: Optional[int] = None
        self.aperture_stop_diameter: Optional[float] = None
        self.aperture_stop_shape: ApertureShape = ApertureShape()
        # Geometry edits are counted rather than hashed: a tracer that caches
        # a prepared scene reads this number on every trace, which is cheap,
        # while re-walking the node tree per ray is what the cache avoids.
        self._geometry_revision = 0
        # Temperature the housing/air-gap geometry is valid at. Like the
        # per-lens field, this makes thermal conditioning reversible: the
        # gaps expand relative to the reference length, not by compounding a
        # percentage on the already-expanded value.
        self.thermal_state_temperature = DEFAULT_TEMPERATURE
        # Detector/sensor plane on the optical axis (mm). None means "use the
        # paraxial focus"; see the matching note on Lens.
        self.image_plane_x_mm: Optional[float] = None
        # Analysis fields and their conjugate. Empty fields means the
        # analysis default (on-axis, or the GUI's sensor-derived fields);
        # None object distance means collimated input.
        self.fields: List[FieldPoint] = []
        self.object_distance_mm: Optional[float] = None
        # Multi-configuration (zoom/varifocal): configs store air-gap thickness
        # sets; ``air_gaps`` is the active live view for compatibility.
        self.configurations: List[Dict[str, Any]] = []
        self.active_config: int = 0
        self.root = OpticalAssembly(name="Root")
        self.root._geometry_owner = self
        self._update_positions()
        self._ensure_configurations()

    @property
    def geometry_revision(self) -> int:
        """Monotonic count of layout edits (element positions and structure).

        Bumped by every model edit and by assigning a node's position or
        rotation, so a cached :class:`SystemRayTracer3D` scene can tell, in
        constant time, that it no longer describes the system.
        """
        return self._geometry_revision

    def _bump_geometry_revision(self) -> None:
        """Record that the scene geometry changed."""
        self._geometry_revision += 1

    def set_aperture_stop(
        self,
        gap_index: int,
        diameter: Optional[float] = None,
        shape: Optional[ApertureShape] = None,
    ) -> None:
        """Place the aperture stop in an air gap.

        Args:
            gap_index: Index into ``air_gaps`` (gap before element
                ``gap_index + 1``).
            diameter: Stop diameter in mm, or None for unspecified. This is
                the circumscribed diameter of a shaped opening.
            shape: Opening shape; None is a plain circle.

        Raises:
            ValueError: If the gap index is out of range, the diameter is
                non-positive, or the shape is invalid.
        """
        from .validation import validate_diameter

        if not isinstance(gap_index, int) or not 0 <= gap_index < len(self.air_gaps):
            raise ValueError(
                f"Stop gap index {gap_index} out of range " f"for {len(self.air_gaps)} air gap(s)"
            )
        if diameter is not None:
            validate_diameter(diameter, param_name="stop diameter")
        if shape is None:
            shape = ApertureShape()
        elif isinstance(shape, dict):
            shape = ApertureShape.from_dict(shape)
        self.aperture_stop_gap = gap_index
        self.aperture_stop_diameter = diameter
        self.aperture_stop_shape = shape
        self._bump_geometry_revision()
        self.modified_at = datetime.now().isoformat()

    def clear_aperture_stop(self) -> None:
        """Remove the aperture stop definition."""
        self.aperture_stop_gap = None
        self.aperture_stop_diameter = None
        self.aperture_stop_shape = ApertureShape()
        self._bump_geometry_revision()
        self.modified_at = datetime.now().isoformat()

    def set_casing(self, casing: Optional[Casing]) -> None:
        """Add, replace or remove the assembly casing.

        Raises:
            ValidationError: If the casing would intersect a lens or become
                the aperture stop.
        """
        if casing is not None:
            validate_casing(casing, self)
        self.casing = casing
        self.modified_at = datetime.now().isoformat()

    def clear_casing(self) -> None:
        """Remove the assembly casing."""
        self.set_casing(None)

    def casing_warning(self) -> Optional[str]:
        """Return a mechanical-interference warning for the current state."""
        return casing_interference(self.casing, self)

    def get_aperture_stop(self) -> Optional[Dict[str, Any]]:
        """Return the validated stop as a dict, or None if unset/stale.

        A stop goes stale when elements are added or removed so its gap
        index no longer exists; callers should treat that as unset.
        """
        if self.aperture_stop_gap is None:
            return None
        if not 0 <= self.aperture_stop_gap < len(self.air_gaps):
            return None
        gap = self.air_gaps[self.aperture_stop_gap]
        return {
            "gap_index": self.aperture_stop_gap,
            "position": gap.position,
            "diameter": self.aperture_stop_diameter,
            "shape": self.aperture_stop_shape,
        }

    def set_element_alignment(
        self,
        index: int,
        decenter_y: float = 0.0,
        decenter_z: float = 0.0,
        tilt_x: float = 0.0,
        tilt_y: float = 0.0,
        tilt_z: float = 0.0,
    ) -> bool:
        """Set decenter/tilt of one element (tree node + flat record).

        Args:
            index: Element index in ``elements``.

        Returns:
            True on success, False for an out-of-range index.
        """
        if not 0 <= index < len(self.elements):
            return False
        flat_nodes = self.root.get_flat_list()
        element_nodes = [node for node, _ in flat_nodes if getattr(node, "is_element", False)]
        if not 0 <= index < len(element_nodes):
            return False
        node = element_nodes[index]
        node.position.y = float(decenter_y)
        node.position.z = float(decenter_z)
        node.rotation.x = float(tilt_x)
        node.rotation.y = float(tilt_y)
        node.rotation.z = float(tilt_z)
        # Re-derive the flat lists so element records match the tree.
        self._rebuild_from_tree()
        self.modified_at = datetime.now().isoformat()
        return True

    def add_lens(
        self,
        lens: Lens,
        air_gap_before: float = 0.0,
        decenter_y: float = 0.0,
        decenter_z: float = 0.0,
        tilt_x: float = 0.0,
        tilt_y: float = 0.0,
        tilt_z: float = 0.0,
    ):
        """Add a lens element to the system"""
        # Calculate new position based on last element in flat list
        last_pos = 0.0
        last_thick = 0.0

        # Ensure flat list is up to date before adding
        if not self.elements and len(self.root.children) > 0:
            self._rebuild_from_tree()

        # Use existing elements list (which is up to date) to find last position
        if self.elements:
            last_elem = self.elements[-1]
            last_pos = last_elem.position
            last_thick = last_elem.lens.thickness

        new_pos = last_pos + last_thick + air_gap_before

        # Create Hierarchical Node
        # Add to root (flat hierarchy by default)
        node = OpticalElement(element_model=lens, name=lens.name)
        node.position = vec3(new_pos, decenter_y, decenter_z)
        node.rotation = vec3(tilt_x, tilt_y, tilt_z)
        self.root.add_child(node)

        # Rebuild flat lists from tree to maintain compatibility
        self._rebuild_from_tree()

    def add_assembly(self, assembly: OpticalAssembly, position: float = 0.0):
        """Add an optical assembly to the system."""
        # Add to hierarchical tree
        assembly.position = vec3(position, 0, 0)
        self.root.add_child(assembly)

        # Rebuild flat lists from tree to maintain compatibility
        self._rebuild_from_tree()

    def move_element(self, index: int, delta: int) -> bool:
        """Move an element one place earlier or later in the system.

        The node tree is the authority: the element's node is moved inside
        its parent and the flat list is rebuilt from it. Swapping entries in
        the flat list alone left the tree in the old order, so the
        tree-based tracer, the visualisation and the flat-list analyses
        disagreed about the system - and the element positions no longer
        increased along the axis.

        Args:
            index: Index of the element in the flat element list.
            delta: -1 to move it earlier, +1 to move it later.

        Returns:
            True when the element was moved.
        """
        elements = self.elements
        if not 0 <= index < len(elements) or delta not in (-1, 1):
            return False
        target = index + delta
        if not 0 <= target < len(elements):
            return False

        # The nodes of the two elements, matched by the lens model they hold
        # - the same identity match the rest of the model uses.
        nodes = {}
        for node, _pos in self.root.get_flat_list():
            model = getattr(node, "element_model", None)
            if model is not None:
                nodes.setdefault(id(model), node)

        node = nodes.get(id(elements[index].lens))
        other = nodes.get(id(elements[target].lens))
        if node is None or other is None:
            return False
        parent = node.parent
        if parent is None or other.parent is not parent:
            # The neighbour lives in another parent (a nested assembly), so
            # there is no single place to swap the two.
            logger.warning("Cannot move element %d: its neighbour is in another assembly", index)
            return False

        children = parent.children
        first = children.index(node)
        second = children.index(other)
        children[first], children[second] = children[second], children[first]

        # The two elements exchange their axial stations: the one that moves
        # up takes the place of the one it passes, and the spacing between
        # the stations - the air gaps - stays what it was. Only the axial
        # component moves: the lateral offset and the tilt belong to the
        # element and travel with it.
        node.position.x, other.position.x = other.position.x, node.position.x

        self._rebuild_from_tree()
        self._update_positions()
        self.modified_at = datetime.now().isoformat()
        return True

    def remove_lens(self, index: int) -> bool:
        """Remove a lens element by index"""
        if not 0 <= index < len(self.elements):
            return False

        # Find all element nodes in the tree
        flat_nodes = self.root.get_flat_list()
        element_nodes = []
        for node, _ in flat_nodes:
            if getattr(node, "is_element", False):
                element_nodes.append(node)

        if 0 <= index < len(element_nodes):
            node_to_remove = element_nodes[index]
            # Find the parent of this node and remove it
            # In a flat hierarchy, it's self.root
            if node_to_remove in self.root.children:
                self.root.children.remove(node_to_remove)
                self._rebuild_from_tree()
                return True
            else:
                # Search deeper if nested (though currently flat by add_lens)
                def find_and_remove(parent, target):
                    if target in parent.children:
                        parent.children.remove(target)
                        return True
                    for child in parent.children:
                        if not getattr(child, "is_element", False):
                            if find_and_remove(child, target):
                                return True
                    return False

                if find_and_remove(self.root, node_to_remove):
                    self._rebuild_from_tree()
                    return True

        return False

    def refresh_references(self, lens_lookup: dict) -> None:
        """Update all lens elements with the latest lens references from the lookup table"""
        for element in self.elements:
            element.refresh(lens_lookup)
        # The tree is the authority for geometry: _rebuild_from_tree reads each
        # element's lens from its node's element_model, and _update_positions
        # matches nodes to elements by the identity of the lens model they
        # wrap. Refreshing only the flat list left the tree pointing at the
        # old Lens, so the flat/2D calculations and the tree-based 3D tracer
        # analysed different optics - and the identity match could no longer
        # pair the two.
        element_nodes = [
            node for node, _ in self.root.get_flat_list() if getattr(node, "is_element", False)
        ]
        for element, node in zip(self.elements, element_nodes):
            model = getattr(node, "element_model", None)
            if model is not None and model is not element.lens:
                node.element_model = element.lens
        self._update_positions()

    def _rebuild_from_tree(self):
        """Rebuild legacy flat lists from hierarchical tree."""
        self._bump_geometry_revision()
        # Get flattened list of (node, global_pos)
        flat_nodes = self.root.get_flat_list()

        new_elements = []
        new_gaps = []

        # Filter for elements
        element_nodes = []
        for node, pos in flat_nodes:
            if getattr(node, "is_element", False):
                element_nodes.append((node, pos))

        for i, (node, global_pos) in enumerate(element_nodes):
            lens = getattr(node, "element_model", None)
            if not lens:
                continue

            # Create LensElement wrapper. Axial position comes from the
            # global frame; decenter/tilt are the node's local offsets
            # (identical to global for the flat hierarchies that the
            # database round-trips).
            le = LensElement(
                lens=lens,
                position=global_pos.x,
                decenter_y=node.position.y,
                decenter_z=node.position.z,
                tilt_x=node.rotation.x,
                tilt_y=node.rotation.y,
                tilt_z=node.rotation.z,
            )
            new_elements.append(le)

            # Calculate gap to next element
            if i < len(element_nodes) - 1:
                next_node, next_global_pos = element_nodes[i + 1]

                # Gap starts after current lens
                gap_start = global_pos.x + lens.thickness

                # Gap ends at start of next lens
                gap_end = next_global_pos.x

                gap_thickness = gap_end - gap_start
                # Ensure non-negative gap, allowing zero (but not negative)
                if gap_thickness < -1e-12:
                    gap_thickness = 0
                elif abs(gap_thickness) < 1e-12:
                    gap_thickness = 0.0

                gap = AirGap(thickness=gap_thickness, position=gap_start)
                new_gaps.append(gap)

        self.elements = new_elements
        self.air_gaps = new_gaps
        if hasattr(self, "configurations"):
            self._ensure_configurations()

    def _update_positions(self) -> None:
        """Update positions of all elements.

        The flat ``elements`` list and the node tree are kept in step, but they
        are not index-aligned: ``elements`` is flattened (assemblies expanded)
        while ``root.children`` may hold OpticalAssembly nodes, so element *i*
        is generally not child *i*. Writing child positions by flat index
        therefore moved unrelated nodes - a standalone lens was rewritten with
        a nested element's position, leaving the flat list and the tree
        disagreeing, and so the 2D/ABCD tracer and the 3D tracer analysing
        different geometry.

        Nodes are matched to elements by identity of the lens model they wrap.
        The layout starts where the first element stands rather than at zero:
        an assembly inserted at 50 mm keeps its 50 mm, so the flat list and
        the tree describe one geometry. Nested nodes store an offset inside
        their assembly, so they take the layout shifted by their parent's
        global position.
        """
        self._bump_geometry_revision()
        # Element nodes in flat order, with their global positions.
        element_nodes = [
            (node, position)
            for node, position in self.root.get_flat_list()
            if getattr(node, "is_element", False)
        ]

        nodes_by_model: Dict[int, OpticalNode] = {}
        for node, _global_pos in element_nodes:
            model = getattr(node, "element_model", None)
            if model is not None:
                nodes_by_model.setdefault(id(model), node)

        # Anchor the layout at the first element's global position. Starting
        # at zero re-laid a nested system from the origin, leaving the flat
        # list (2D/ABCD tracing) over the top of the assembly while the tree
        # (3D tracing) kept its global positions.
        current_pos = element_nodes[0][1].x if element_nodes else 0.0

        for i, element in enumerate(self.elements):
            element.position = current_pos

            # Preserve lateral offsets: only the axial position is managed
            # here; decenter lives on the node.
            node = nodes_by_model.get(id(element.lens))
            if node is not None:
                if node.parent is self.root:
                    node_x = current_pos
                else:
                    # A nested node's x is relative to its assembly. The flat
                    # layout is axial, so the parent's global x is the
                    # reference - the same approximation _rebuild_from_tree
                    # makes when it reads global positions.
                    node_x = current_pos - node.parent.get_global_position().x
                node.position = vec3(node_x, node.position.y, node.position.z)

            current_pos += element.thickness

            if i < len(self.air_gaps):
                self.air_gaps[i].position = current_pos
                current_pos += self.air_gaps[i].thickness

        # Keep the active config's live view in sync when callers mutate
        # air_gaps directly then call _update_positions().
        if getattr(self, "configurations", None):
            self._normalize_configurations()
            self.configurations[self.active_config]["air_gaps"] = self._air_gap_thicknesses()

    def get_total_length(self) -> float:
        """Get total system length"""
        if not self.elements:
            return 0.0

        last_element = self.elements[-1]
        return last_element.position + last_element.thickness

    def calculate_optical_power(self) -> Optional[float]:
        """Calculate the total optical power of the system in diopters."""
        efl = self.get_system_focal_length()
        if efl is None or abs(efl) < 1e-10:
            return 0.0
        return 1000.0 / efl

    # --- Multi-configuration (zoom/varifocal) -----------------------------

    def _air_gap_thicknesses(self) -> List[float]:
        return [float(g.thickness) for g in self.air_gaps]

    def _normalize_configurations(self) -> None:
        """Ensure at least one config exists and matches the current gap count."""
        gap_count = len(self.air_gaps)
        if not self.configurations:
            self.configurations = [
                {"name": DEFAULT_CONFIG_NAME, "air_gaps": self._air_gap_thicknesses()}
            ]
        normalized: List[Dict[str, Any]] = []
        for idx, cfg in enumerate(self.configurations):
            if not isinstance(cfg, dict):
                cfg = {}
            name = str(cfg.get("name") or f"Configuration {idx + 1}")
            raw_gaps = cfg.get("air_gaps")
            gaps: List[float] = []
            if isinstance(raw_gaps, list):
                for g in raw_gaps:
                    if isinstance(g, dict):
                        val = g.get("thickness", 0.0)
                    else:
                        val = g
                    try:
                        gaps.append(float(val))
                    except (TypeError, ValueError):
                        gaps.append(0.0)
            if len(gaps) < gap_count:
                live = self._air_gap_thicknesses()
                for i in range(len(gaps), gap_count):
                    gaps.append(live[i] if i < len(live) else 0.0)
            elif len(gaps) > gap_count:
                gaps = gaps[:gap_count]
            normalized.append({"name": name, "air_gaps": gaps})
        self.configurations = normalized
        if not (0 <= self.active_config < len(self.configurations)):
            self.active_config = 0

    def _sync_active_config_from_air_gaps(self) -> None:
        self._normalize_configurations()
        self.configurations[self.active_config]["air_gaps"] = self._air_gap_thicknesses()

    def _ensure_configurations(self) -> None:
        self._normalize_configurations()
        self._sync_active_config_from_air_gaps()

    def _apply_active_configuration(self) -> None:
        self._normalize_configurations()
        thicknesses = self.configurations[self.active_config].get("air_gaps", [])
        for i, gap in enumerate(self.air_gaps):
            if i < len(thicknesses):
                try:
                    gap.thickness = float(thicknesses[i])
                except (TypeError, ValueError):
                    gap.thickness = 0.0
        self._update_positions()

    def set_active_config(self, index: int) -> None:
        """Switch the active configuration, preserving element identities."""
        self._sync_active_config_from_air_gaps()
        self._normalize_configurations()
        if not isinstance(index, int) or not 0 <= index < len(self.configurations):
            raise ValueError(f"Configuration index {index} out of range")
        if index == self.active_config:
            return
        self.active_config = index
        self._apply_active_configuration()
        self.modified_at = datetime.now().isoformat()

    def add_configuration(
        self, name: Optional[str] = None, source_index: Optional[int] = None
    ) -> int:
        """Add a configuration copied from source (default: active)."""
        self._sync_active_config_from_air_gaps()
        src = self.active_config if source_index is None else int(source_index)
        if not 0 <= src < len(self.configurations):
            raise ValueError(f"Configuration index {src} out of range")
        cfg = {
            "name": str(name or f"Configuration {len(self.configurations) + 1}"),
            "air_gaps": list(self.configurations[src]["air_gaps"]),
        }
        self.configurations.append(cfg)
        self.modified_at = datetime.now().isoformat()
        return len(self.configurations) - 1

    def remove_configuration(self, index: int) -> None:
        """Remove a configuration; at least one must remain."""
        self._sync_active_config_from_air_gaps()
        if not isinstance(index, int) or not 0 <= index < len(self.configurations):
            raise ValueError(f"Configuration index {index} out of range")
        if len(self.configurations) <= 1:
            raise ValueError("Cannot remove the last configuration")
        del self.configurations[index]
        if self.active_config == index:
            self.active_config = min(index, len(self.configurations) - 1)
            self._apply_active_configuration()
        elif self.active_config > index:
            self.active_config -= 1
        self.modified_at = datetime.now().isoformat()

    def rename_configuration(self, index: int, name: str) -> None:
        self._normalize_configurations()
        if not isinstance(index, int) or not 0 <= index < len(self.configurations):
            raise ValueError(f"Configuration index {index} out of range")
        new_name = str(name or "").strip()
        if not new_name:
            raise ValueError("Configuration name cannot be empty")
        self.configurations[index]["name"] = new_name
        self.modified_at = datetime.now().isoformat()

    def _load_configurations(self, data: Dict[str, Any]) -> None:
        """Load multi-config data, defaulting to legacy single-config behavior."""
        configs = data.get("configurations")
        if isinstance(configs, list) and configs:
            self.configurations = []
            for idx, cfg in enumerate(configs):
                if not isinstance(cfg, dict):
                    continue
                name = str(cfg.get("name") or f"Configuration {idx + 1}")
                raw_gaps = cfg.get("air_gaps", [])
                gaps: List[float] = []
                if isinstance(raw_gaps, list):
                    for g in raw_gaps:
                        if isinstance(g, dict):
                            val = g.get("thickness", 0.0)
                        else:
                            val = g
                        try:
                            gaps.append(float(val))
                        except (TypeError, ValueError):
                            gaps.append(0.0)
                self.configurations.append({"name": name, "air_gaps": gaps})
        if not self.configurations:
            self.configurations = [
                {"name": DEFAULT_CONFIG_NAME, "air_gaps": self._air_gap_thicknesses()}
            ]
        try:
            self.active_config = int(data.get("active_config", 0))
        except (TypeError, ValueError):
            self.active_config = 0
        self._normalize_configurations()
        self._apply_active_configuration()

    def get_system_focal_length(self) -> Optional[float]:
        """
        Calculate the system effective focal length (EFL).

        A single lens returns its own (thick-lens) focal length. Any
        multi-element system — including two-lens systems — uses the exact
        paraxial value EFL = -1/C from the system ABCD matrix (reduced
        glass thickness d/n, air gaps included). The old two-lens
        thin-combination 1/f = 1/f1 + 1/f2 - d/(f1*f2) ignored
        principal-plane offsets and disagreed with the matrix by ~10%
        for thick/cemented pairs, so it was removed.
        """
        if not self.elements:
            return None

        # For single lens, return its focal length
        if len(self.elements) == 1:
            return self.elements[0].lens.calculate_focal_length()

        # Exact matrix method for all multi-element systems
        matrix = self._calculate_system_matrix()
        if not matrix:
            return None

        A, B, C, D = matrix

        # System Focal Length f = -1 / C
        if abs(C) < 1e-10:
            return None  # Infinite focal length (afocal)

        return -1.0 / C

    def get_system_f_number(self) -> Optional[float]:
        """System F-number (photographic convention: :math:`\\lvert EFL \\rvert/D`)."""
        f = self.get_system_focal_length()
        if f is None:
            return None

        if not self.elements:
            return None

        # Approximation: Use first lens diameter as entrance pupil
        entrance_pupil = self.elements[0].lens.diameter
        if entrance_pupil <= 1e-9:
            return None

        return abs(f) / entrance_pupil

    def save(self, filename: str) -> bool:
        """Save optical system to JSON file"""
        try:
            with atomic_write_text(filename) as f:
                # A flat surface is an infinite radius in the model and null
                # in JSON: the bare ``Infinity`` literal is not valid JSON and
                # the reader below rejects it, so a plano system could never be
                # loaded back. ``allow_nan=False`` makes any *other*
                # non-finite value fail the write instead of producing a file
                # that cannot be read.
                json.dump(json_safe_radii(self.to_dict()), f, indent=2, allow_nan=False)
            return True
        except Exception as e:
            logger.error("Error saving optical system: %s", e)
            return False

    def to_dict(self) -> Dict[str, Any]:
        """Convert system to dictionary for serialization"""
        self._sync_active_config_from_air_gaps()
        return {
            "id": self.id,
            "name": self.name,
            "type": "OpticalSystem",
            "created_at": self.created_at,
            "modified_at": self.modified_at,
            "aperture_stop_gap": self.aperture_stop_gap,
            "aperture_stop_diameter": self.aperture_stop_diameter,
            "aperture_stop_shape": self.aperture_stop_shape.to_dict(),
            "thermal_state_temperature": self.thermal_state_temperature,
            "image_plane_x_mm": self.image_plane_x_mm,
            "fields": [field.to_dict() for field in self.fields],
            "object_distance_mm": self.object_distance_mm,
            "elements": [
                {
                    "lens": e.lens.to_dict(),
                    "lens_id": e.lens_id or getattr(e.lens, "id", None),
                    "position": e.position,
                    "decenter_y": e.decenter_y,
                    "decenter_z": e.decenter_z,
                    "tilt_x": e.tilt_x,
                    "tilt_y": e.tilt_y,
                    "tilt_z": e.tilt_z,
                }
                for e in self.elements
            ],
            "air_gaps": [{"thickness": g.thickness, "position": g.position} for g in self.air_gaps],
            "casing": self.casing.to_dict() if self.casing is not None else None,
            # The nesting itself.
            #
            # "elements" above is the *flattened* list, which is what every
            # existing consumer reads: the database stores it, the GUI's Save As
            # writes it, and LensStorage reads it. It cannot express which node
            # is a child of which, so a doublet built inside a sub-assembly came
            # back as two flat root-level elements and the structure the user
            # built was gone - silently, and re-saved in the flattened form.
            #
            # Written alongside rather than instead of, so old readers keep
            # working and old files keep loading.
            "node_tree": self.root.to_dict(),
            # A copy, so the exported dict is not a live handle on the model.
            "metadata": dict(self.metadata),
            "configurations": [
                {
                    "name": str(c.get("name", DEFAULT_CONFIG_NAME)),
                    "air_gaps": list(c.get("air_gaps", [])),
                }
                for c in self.configurations
            ],
            "active_config": int(self.active_config),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any], lens_lookup: Optional[dict] = None) -> "OpticalSystem":
        """Create optical system from dictionary.

        If ``lens_lookup`` is provided, elements with a matching ``lens_id``
        reuse the shared Lens instance instead of deserializing a fresh copy.
        """
        system = cls(
            name=data.get("name", "Optical System"),
            metadata={
                k: v
                for k, v in (data.get("metadata") or {}).items()
                if k not in _SYSTEM_SERIALIZED_KEYS
            },
        )
        system.id = data.get("id", system.id)
        system.created_at = data.get("created_at", system.created_at)
        system.modified_at = data.get("modified_at", system.modified_at)
        system.aperture_stop_gap = data.get("aperture_stop_gap")
        system.aperture_stop_diameter = data.get("aperture_stop_diameter")
        try:
            system.aperture_stop_shape = ApertureShape.from_dict(data.get("aperture_stop_shape"))
        except (TypeError, ValueError) as error:
            # A hand-edited file must not make the whole assembly unloadable.
            logger.warning("Ignoring invalid aperture stop shape: %s", error)
            system.aperture_stop_shape = ApertureShape()
        system.thermal_state_temperature = data.get(
            "thermal_state_temperature", DEFAULT_TEMPERATURE
        )
        system.image_plane_x_mm = validate_image_plane_x(data.get("image_plane_x_mm"))
        system.fields = normalize_fields(data.get("fields"))
        system.object_distance_mm = validate_object_distance(data.get("object_distance_mm"))
        casing_data = data.get("casing")
        system.casing = Casing.from_dict(casing_data) if isinstance(casing_data, dict) else None

        # Clear default tree/flat state to avoid duplication.
        system.elements = []
        system.root.children = []

        elements_data = data.get("elements", [])
        gaps_data = data.get("air_gaps", [])

        for i, elem_data in enumerate(elements_data):
            lens_id = elem_data.get("lens_id")
            if lens_lookup and lens_id in lens_lookup:
                lens = lens_lookup[lens_id]
            else:
                lens = Lens.from_dict(elem_data["lens"])

            gap_before = 0.0
            if i > 0 and i - 1 < len(gaps_data):
                gap_before = gaps_data[i - 1].get("thickness", 0.0)

            system.add_lens(
                lens,
                air_gap_before=gap_before,
                decenter_y=float(elem_data.get("decenter_y", 0.0) or 0.0),
                decenter_z=float(elem_data.get("decenter_z", 0.0) or 0.0),
                tilt_x=float(elem_data.get("tilt_x", 0.0) or 0.0),
                tilt_y=float(elem_data.get("tilt_y", 0.0) or 0.0),
                tilt_z=float(elem_data.get("tilt_z", 0.0) or 0.0),
            )

        # Restore the absolute positions to_dict saved. add_lens places each
        # element relative to the one before it, so the gaps alone reproduce
        # the *spacing* but not the offset: a system whose first element sits
        # at x = 15 came back at x = 0, and an assembly at x = 20 came back
        # root-level at x = 0. The saved position was ignored data.
        #
        # The tree is the authority for positions (_rebuild_from_tree reads
        # them from it), so set each child's position and rebuild. This format
        # is flat - it stores a list of elements and cannot represent a nested
        # assembly tree - so a nested assembly still comes back flattened.
        node_tree = data.get("node_tree")
        if node_tree:
            system._restore_node_tree(node_tree, lens_lookup)
            system._load_configurations(data)
            return system

        saved_positions = [elem_data.get("position") for elem_data in elements_data]
        if any(position is not None for position in saved_positions):
            for node, saved in zip(system.root.children, saved_positions):
                if saved is None:
                    continue
                node.position = vec3(float(saved), node.position.y, node.position.z)
            system._rebuild_from_tree()

        system._load_configurations(data)
        return system

    def _restore_node_tree(self, tree: Dict[str, Any], lens_lookup: Optional[dict] = None):
        """Rebuild the nesting recorded by :meth:`to_dict`.

        Only used when ``node_tree`` is present. A file without it is an older
        export and takes the flat path above, which is unchanged.

        Args:
            tree: The serialized root node.
            lens_lookup: Optional shared Lens instances, matched on id.

        Returns:
            None
        """
        from .optical_node import OpticalAssembly, OpticalElement

        def build(node_data: Dict[str, Any], parent):
            kind = node_data.get("type")
            position = node_data.get("position") or (0.0, 0.0, 0.0)
            rotation = node_data.get("rotation") or (0.0, 0.0, 0.0)

            if kind == "OpticalElement":
                model_data = node_data.get("element_model")
                model = Lens.from_dict(model_data) if model_data else Lens()
                if lens_lookup:
                    shared = lens_lookup.get(getattr(model, "id", None))
                    if shared is not None:
                        model = shared
                node = OpticalElement(model, name=node_data.get("name", "Element"))
            else:
                # Anything that is not an element is a container. Defaulting
                # this way means an unknown future node type round-trips as a
                # group rather than being dropped - losing the subtree silently
                # would be worse than not knowing its exact class.
                node = OpticalAssembly(name=node_data.get("name", "Root"))

            node.position = vec3(*(float(v) for v in position))
            node.rotation = vec3(*(float(v) for v in rotation))
            node.parent = parent
            if isinstance(node, OpticalElement):
                node.modifiers = [
                    modifier_from_dict(entry) for entry in node_data.get("modifiers") or []
                ]
            for child_data in node_data.get("children") or []:
                node.children.append(build(child_data, node))
            return node

        rebuilt = build(tree, None)
        # The saved root is a plain container. Reuse the system's own root so
        # anything holding a reference to it keeps working.
        self.root.children = list(rebuilt.children)
        for child in self.root.children:
            child.parent = self.root
        self.root.position = rebuilt.position
        self.root.rotation = rebuilt.rotation
        self._rebuild_from_tree()

    @staticmethod
    def load(filename: str) -> Optional["OpticalSystem"]:
        """Load optical system from JSON file.

        The file is size-capped and every number is checked for NaN/Infinity:
        ``json.load`` accepts the non-standard bare literals, and a NaN that
        reaches the model compares false against every sanity threshold and
        silently disables downstream checks.

        A file written by an older version spells a flat surface as the bare
        ``Infinity`` literal. Those radii are converted to the JSON spelling
        (null) before the check, so such a file still loads while every other
        non-finite value is still rejected.
        """
        try:
            reject_oversized_file(filename)
            with open(filename, "r") as f:
                data = json.load(f)
            data = json_safe_radii(data)
            reject_non_finite_numbers(data, "optical system")
            return OpticalSystem.from_dict(data)
        except Exception as e:
            logger.error("Error loading optical system: %s", e)
            return None

    def calculate_chromatic_aberration(self) -> Dict[str, Any]:
        """Calculate system longitudinal chromatic aberration using standard F, d, C lines.

        For each line the system matrix is rebuilt with wavelength-correct
        indices, giving both the back focal length (BFL = -A/C, the
        observable focus position) and the effective focal length
        (EFL = -1/C). The ``f_*`` keys are true EFLs, not copies of BFL.
        """
        # Standard Fraunhofer lines in nm
        lines = {
            "F": WAVELENGTH_F_LINE,  # Blue
            "d": WAVELENGTH_D_LINE,  # Yellow (Reference)
            "C": WAVELENGTH_C_LINE,  # Red
        }

        bfls: Dict[str, Optional[float]] = {}
        efls: Dict[str, Optional[float]] = {}
        for line, wl in lines.items():
            n_map = {i: el.lens.refractive_index_at(wl) for i, el in enumerate(self.elements)}
            matrix = self._calculate_system_matrix(n_overrides=n_map)
            if matrix and abs(matrix[2]) > 1e-10:
                A, B, C, D = matrix
                bfls[line] = -A / C
                efls[line] = -1.0 / C
            else:
                bfls[line] = None
                efls[line] = None

        if bfls["F"] is not None and bfls["C"] is not None:
            longitudinal = bfls["C"] - bfls["F"]
            return {
                "longitudinal": longitudinal,
                "bfl_F": bfls["F"],
                "bfl_d": bfls["d"],
                "bfl_C": bfls["C"],
                "f_F": efls["F"],
                "f_d": efls["d"],
                "f_C": efls["C"],
                "corrected": abs(longitudinal) < 0.1,
            }
        return {"longitudinal": 0.0, "corrected": False}

    def _calculate_system_matrix(self, n_overrides=None):
        """Calculate the system ray-transfer (ABCD) matrix surface-by-surface.

        Treats each surface and thickness individually (thick-lens model):
        for each element, apply refraction at the first surface, propagation
        through the glass at the reduced thickness d/n, refraction at the
        second surface, then propagation through the following air gap.

        Convention: the ray vector is (y, n·theta) throughout, so refraction
        is [[1, 0], [-P, 1]] with P = (n_out - n_in)/R and propagation is
        [[1, d/n], [0, 1]]. The d/n is NOT a bug: it is the correct reduced
        distance for this vector, and the air-to-air total (what EFL/BFL
        read off) is identical to the (y, theta) chain with propagation d.
        Cemented (zero-gap) pairs are exact too: the glass|air|glass pair
        with zero propagation between collapses to the glass|glass power.

        Args:
            n_overrides: Optional dict mapping element index → refractive
                index to use instead of ``element.lens.refractive_index``.
        """
        if not self.elements:
            return None

        # Ray vector (y, n·theta); M = [[A, B], [C, D]], start at identity.
        A, B, C, D = 1.0, 0.0, 0.0, 1.0
        n_current = 1.0  # start in air

        for i, element in enumerate(self.elements):
            lens = element.lens
            n_lens = n_overrides[i] if n_overrides and i in n_overrides else lens.refractive_index

            # Refraction at first surface (n_current → n_lens), using the
            # vertex radius so parabolic surfaces get their true power.
            # Non-finite radii (flat, incl. zero-sag parabolic) carry no
            # power and are skipped; R == 0 cannot occur (Lens maps it to
            # inf) and is guarded anyway.
            R1 = lens.get_effective_radius_1()
            if R1 != 0 and math.isfinite(R1):
                P1 = (n_lens - n_current) / R1
                A, B, C, D = (A, B, C - P1 * A, D - P1 * B)

            # Propagation inside the glass: reduced thickness d/n.
            d = lens.thickness / n_lens if n_lens else lens.thickness
            A, B, C, D = (A + d * C, B + d * D, C, D)

            # Refraction at second surface (n_lens → air).
            R2 = lens.get_effective_radius_2()
            if R2 != 0 and math.isfinite(R2):
                P2 = (1.0 - n_lens) / R2
                A, B, C, D = (A, B, C - P2 * A, D - P2 * B)

            n_current = 1.0

            # Air gap to next element
            if i < len(self.elements) - 1 and i < len(self.air_gaps):
                d_gap = self.air_gaps[i].thickness
                A, B, C, D = (A + d_gap * C, B + d_gap * D, C, D)

        return A, B, C, D

    def to_standalone_lens(self) -> Optional[Lens]:
        """Return an independent Lens when this system adds no system-level data.

        A one-element system is not automatically reducible: a stop, casing,
        decenter/tilt, a non-zero first position, extra air gaps, multiple
        configurations or a nested assembly are things a Lens cannot hold.
        Only a configuration that loses none of those is converted.

        The returned lens is a copy with its own id. Image plane, fields,
        object distance and metadata are carried over, and the system name
        becomes the lens name.

        Returns:
            A standalone Lens, or None when this system is not reducible.
        """
        if len(self.elements) != 1:
            return None
        if self.aperture_stop_gap is not None or self.casing is not None:
            return None
        if len(self.configurations) > 1:
            return None
        if any(abs(gap.thickness) > EPSILON for gap in self.air_gaps):
            return None
        if any(
            abs(float(gap)) > EPSILON
            for config in self.configurations
            for gap in config.get("air_gaps", [])
        ):
            return None

        element = self.elements[0]
        if abs(element.position) > EPSILON:
            return None
        if any(
            abs(value) > EPSILON
            for value in (
                element.decenter_y,
                element.decenter_z,
                element.tilt_x,
                element.tilt_y,
                element.tilt_z,
            )
        ):
            return None
        # A flat element list cannot tell a root element from one nested in an
        # assembly; the node tree can.
        if len(self.root.children) != 1 or not self.root.children[0].is_element:
            return None

        data = element.lens.to_dict()
        data["id"] = uuid.uuid4().hex
        data["name"] = self.name or data.get("name", "Lens")
        data["image_plane_x_mm"] = self.image_plane_x_mm
        data["fields"] = [field.to_dict() for field in self.fields]
        data["object_distance_mm"] = self.object_distance_mm
        metadata = dict(data.get("metadata") or {})
        metadata.update(self.metadata)
        data["metadata"] = metadata
        return Lens.from_dict(data)

    def calculate_back_focal_length(self, n_overrides=None) -> Optional[float]:
        """Calculate Back Focal Length (BFL) of the system."""
        matrix = self._calculate_system_matrix(n_overrides=n_overrides)
        if not matrix:
            return None
        A, B, C, D = matrix
        if abs(C) < 1e-10:
            return None
        return -A / C

    def get_numerical_aperture(self) -> float:
        """System numerical aperture from the entrance pupil and system EFL.

        Paraxial NA = D / (2 * :math:`\\lvert EFL \\rvert`), with D the
        first-element diameter (entrance-pupil estimate, same convention as
        get_f_number).
        """
        if not self.elements:
            return 0.0
        first_lens = self.elements[0].lens
        f = self.get_system_focal_length()
        if f is None or f == 0 or first_lens.diameter <= 0:
            return 0.0
        return first_lens.diameter / (2 * abs(f))

    def get_f_number(self) -> Optional[float]:
        """System f-number (photographic convention: :math:`\\lvert EFL \\rvert/D`)."""
        f = self.get_system_focal_length()
        if f is None:
            return None
        if not self.elements:
            return None
        entrance_pupil = self.elements[0].lens.diameter
        if entrance_pupil <= 0:
            return None
        return abs(f) / entrance_pupil

    def is_achromatic(self) -> bool:
        """True if the system is corrected for longitudinal chromatic aberration."""
        chrom = self.calculate_chromatic_aberration()
        return bool(chrom.get("corrected", False))


class AchromaticDoubletDesigner:
    """Design achromatic doublets"""

    @staticmethod
    def design_cemented_doublet(
        focal_length: float,
        diameter: float,
        crown_material: str = "BK7",
        flint_material: str = "SF11",
    ) -> OpticalSystem:
        """
        Design a cemented achromatic doublet

        Uses the achromatic condition:
        f1/ν1 + f2/ν2 = 0
        1/f = 1/f1 + 1/f2

        where ν is the Abbe number
        """
        db = get_material_database() if HAS_MATERIAL_DATABASE else None

        crown = db.get_material(crown_material) if db else None
        flint = db.get_material(flint_material) if db else None

        if not crown or not flint:
            raise ValueError(f"Materials not found: {crown_material}, {flint_material}")

        # Achromatic condition
        v1 = crown.vd
        v2 = flint.vd

        # Power distribution for achromat:
        # P1 = P * V1 / (V1 - V2)
        # P2 = P * V2 / (V2 - V1)
        # f1 = 1/P1, f2 = 1/P2

        if v1 == v2:
            # Impossible to achromatize with same Abbe number
            f1 = focal_length * 2
            f2 = focal_length * 2
        else:
            f1 = focal_length * (v1 - v2) / v1
            f2 = focal_length * (v2 - v1) / v2

        # Calculate radii for each element
        # Crown (Equiconvex approximation)
        n1 = crown.nd
        n2 = flint.nd

        # Lensmaker: 1/f = (n-1)(1/R1 - 1/R2)
        # Equiconvex: R1 = -R2 = 2*f*(n-1)

        R1_crown = 2 * f1 * (n1 - 1)
        R2_crown = -R1_crown

        # Flint element (negative)
        # Cemented: R1_flint = R2_crown
        R1_flint = R2_crown

        # Calculate R2_flint to satisfy f2
        # P2 = 1/f2 = (n2-1)(1/R1_flint - 1/R2_flint)
        # 1/f2 / (n2-1) = 1/R1_flint - 1/R2_flint
        # 1/R2_flint = 1/R1_flint - 1/(f2*(n2-1))

        term = 1.0 / (f2 * (n2 - 1))
        inv_R2 = (1.0 / R1_flint) - term

        if abs(inv_R2) < 1e-10:
            R2_flint = float("inf")  # Planar? Or infinite?
        else:
            R2_flint = 1.0 / inv_R2

        # Create lenses. The refractive index must be the one the radii were
        # solved with: Lens.__init__ otherwise falls back to
        # DEFAULT_MATERIAL_INDICES (SF11 -> 1.78), not the catalog nd
        # (1.78472) used above, leaving the doublet built to a different index
        # than its geometry assumes. Lens.for_material is no substitute: it
        # re-evaluates Sellmeier and lands on yet another value (1.785107).
        crown_lens = Lens(
            name=f"{crown_material} Element",
            radius_of_curvature_1=R1_crown,
            radius_of_curvature_2=R2_crown,
            thickness=diameter * 0.15,  # ~15% of diameter
            diameter=diameter,
            material=crown_material,
            refractive_index=n1,
            wavelength=WAVELENGTH_D_LINE,
        )

        flint_lens = Lens(
            name=f"{flint_material} Element",
            radius_of_curvature_1=R1_flint,
            radius_of_curvature_2=R2_flint,
            thickness=diameter * 0.08,  # Thinner flint
            diameter=diameter,
            material=flint_material,
            refractive_index=n2,
            wavelength=WAVELENGTH_D_LINE,
        )

        # Create system
        system = OpticalSystem(name="Achromatic Doublet")
        system.add_lens(crown_lens, air_gap_before=0.0)
        system.add_lens(flint_lens, air_gap_before=0.0)  # Cemented (no gap)

        return system

    @staticmethod
    def design_air_spaced_doublet(
        focal_length: float,
        diameter: float,
        spacing: float,
        material1: str = "BK7",
        material2: str = "SF11",
    ) -> OpticalSystem:
        """Design an air-spaced achromatic doublet"""

        # Start with cemented design
        system = AchromaticDoubletDesigner.design_cemented_doublet(
            focal_length, diameter, material1, material2
        )

        # Modify to add air gap
        if len(system.air_gaps) > 0:
            system.air_gaps[0].thickness = spacing

        system._update_positions()
        system.name = "Air-Spaced Achromatic Doublet"

        return system


def create_doublet(focal_length: float = 100.0, diameter: float = 50.0) -> OpticalSystem:
    """Quick function to create an achromatic doublet"""
    return AchromaticDoubletDesigner.design_cemented_doublet(focal_length, diameter)


def create_triplet(focal_length: float = 100.0, diameter: float = 50.0) -> OpticalSystem:
    """Create a simple triplet (Cooke triplet approximation)"""

    # Simplified Cooke triplet design
    # Powers chosen to roughly sum to 1/f with spacing

    f1 = focal_length * 0.75
    f2 = -focal_length * 0.5

    # Calculate radii
    # Lens 1 (BK7): Equiconvex
    n_bk7 = DEFAULT_MATERIAL_INDICES["BK7"]
    r1_crown = 2 * f1 * (n_bk7 - 1)

    # Lens 2 (SF11): Equiconcave
    n_sf11 = DEFAULT_MATERIAL_INDICES["SF11"]
    r_flint = 2 * abs(f2) * (n_sf11 - 1)

    lens1 = Lens(
        name="Front Crown",
        radius_of_curvature_1=r1_crown,
        radius_of_curvature_2=-r1_crown,
        thickness=diameter * 0.1,
        diameter=diameter,
        material="BK7",
    )

    lens2 = Lens(
        name="Flint",
        radius_of_curvature_1=-r_flint,
        radius_of_curvature_2=r_flint,
        thickness=diameter * 0.05,
        diameter=diameter * 0.8,
        material="SF11",
    )

    lens3 = Lens(
        name="Rear Crown",
        radius_of_curvature_1=r1_crown,
        radius_of_curvature_2=-r1_crown,
        thickness=diameter * 0.1,
        diameter=diameter,
        material="BK7",
    )

    system = OpticalSystem(name="Triplet")

    # Air gaps roughly 10% of focal length or based on diameter
    gap = focal_length * 0.05

    system.add_lens(lens1, air_gap_before=0)
    system.add_lens(lens2, air_gap_before=gap)
    system.add_lens(lens3, air_gap_before=gap)

    return system


def as_system(
    target: Any,
    *,
    copy_system: bool = False,
    name: Optional[str] = None,
) -> OpticalSystem:
    """Return *target* as an OpticalSystem, wrapping a bare Lens if needed.

    The main window and the analysis tabs all need an OpticalSystem to trace,
    but the active model may be a single lens. They each had their own copy of
    this wrapper; the copies disagreed about whether to hand out the live
    object.

    Args:
        target: A Lens, or an OpticalSystem.
        copy_system: Deep-copy the result before returning it. A caller that
            perturbs the system from a worker thread must set this: the window
            keeps drawing, refreshing and saving the live object.
        name: Name for a wrapper around a bare Lens. Defaults to the lens name.
            Ignored when *target* already is a system.

    Returns:
        The original system, or a new one-element system around the lens.

    Raises:
        TypeError: If *target* is neither a Lens nor an OpticalSystem.
    """
    if isinstance(target, OpticalSystem):
        return copy.deepcopy(target) if copy_system else target
    if not isinstance(target, Lens):
        raise TypeError(f"expected a Lens or OpticalSystem, got {type(target).__name__}")

    lens = copy.deepcopy(target) if copy_system else target
    system = OpticalSystem(name=name or lens.name)
    system.add_lens(lens)
    # The detector plane is part of the design; a wrapper that dropped it
    # would measure the same lens at a different plane from the one the user
    # chose.
    system.image_plane_x_mm = getattr(lens, "image_plane_x_mm", None)
    system.fields = normalize_fields(getattr(lens, "fields", None))
    system.object_distance_mm = getattr(lens, "object_distance_mm", None)
    return system
