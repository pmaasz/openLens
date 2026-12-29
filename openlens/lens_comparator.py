#!/usr/bin/env python3
"""
Lens Comparison Tool
Side-by-side comparison of multiple lens designs
"""

import csv
from typing import List, Dict, Any, Optional
from dataclasses import dataclass, field

from .atomic import atomic_write_text
from .constants import MIN_EDGE_THICKNESS
from .lens import Lens
from .performance_metrics import PerformanceMetrics
from .aberrations import AberrationsCalculator
from .optical_system import as_system
from .validation import check_physical_feasibility

#: ``(label, attribute, number format, display scale)`` for the text table and
#: the GUI. A value of ``None`` is shown as ``N/A`` - never as zero, which is a
#: real measurement.
COMPARISON_COLUMNS = (
    ("Focal Length (mm)", "focal_length", ".2f", 1.0),
    ("Back Focal (mm)", "back_focal_length", ".2f", 1.0),
    ("F-number", "f_number", ".2f", 1.0),
    ("Numerical Aperture", "numerical_aperture", ".4f", 1.0),
    ("RMS Spot (um)", "rms_spot", ".2f", 1000.0),
    ("Spherical (mm)", "spherical_aberration", ".4f", 1.0),
    ("Coma (mm)", "coma", ".4f", 1.0),
    ("Astigmatism (mm)", "astigmatism", ".4f", 1.0),
    ("Field Curv. (mm)", "field_curvature", ".4f", 1.0),
    ("Distortion (mm)", "distortion", ".4f", 1.0),
    ("Chromatic (mm)", "chromatic_aberration", ".4f", 1.0),
    ("Edge Thickness (mm)", "edge_thickness", ".2f", 1.0),
    ("Diameter (mm)", "diameter", ".2f", 1.0),
    ("Thickness (mm)", "thickness", ".2f", 1.0),
    ("Material", "material", "s", 1.0),
    ("Airy Disk (um)", "airy_disk_radius", ".2f", 1000.0),
)


def _call_or_none(calculation) -> Optional[float]:
    """Run a metric calculation, treating a failure as "not measured"."""
    try:
        return calculation()
    except Exception:  # noqa: BLE001 - a failed metric is reported as missing
        return None


def _prefer(value: Optional[float], fallback: Optional[float]) -> Optional[float]:
    """Keep a measured value (including zero) over the fallback."""
    return value if value is not None else fallback


def format_comparison_value(value: Any, number_format: str, scale: float = 1.0) -> str:
    """Format one comparison cell, keeping a missing value visibly missing."""
    if value is None:
        return "N/A"
    if number_format == "s" or isinstance(value, str):
        return str(value)
    try:
        return format(value * scale, number_format)
    except (TypeError, ValueError):
        return "N/A"


@dataclass
class ComparisonResult:
    """Results of comparing one lens.

    Numeric fields are ``None`` when the measurement could not be made. They
    used to be zeroed, which made a failed trace look like a perfect lens.
    """

    name: str
    focal_length: Optional[float]
    f_number: Optional[float]
    numerical_aperture: Optional[float]
    spherical_aberration: Optional[float]
    chromatic_aberration: Optional[float]
    coma: Optional[float]
    diameter: float
    thickness: float
    material: str
    airy_disk_radius: Optional[float]
    back_focal_length: Optional[float] = None
    rms_spot: Optional[float] = None
    astigmatism: Optional[float] = None
    field_curvature: Optional[float] = None
    distortion: Optional[float] = None
    edge_thickness: Optional[float] = None
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        return {
            "name": self.name,
            "focal_length": self.focal_length,
            "back_focal_length": self.back_focal_length,
            "f_number": self.f_number,
            "numerical_aperture": self.numerical_aperture,
            "rms_spot": self.rms_spot,
            "spherical_aberration": self.spherical_aberration,
            "chromatic_aberration": self.chromatic_aberration,
            "coma": self.coma,
            "astigmatism": self.astigmatism,
            "field_curvature": self.field_curvature,
            "distortion": self.distortion,
            "edge_thickness": self.edge_thickness,
            "diameter": self.diameter,
            "thickness": self.thickness,
            "material": self.material,
            "airy_disk_radius": self.airy_disk_radius,
            "warnings": "; ".join(self.warnings),
        }


class LensComparator:
    """Compare multiple lens designs"""

    def __init__(self):
        self.lenses: List[Lens] = []
        self.results: List[ComparisonResult] = []

    def add_lens(self, lens: Lens):
        """Add a lens to comparison"""
        self.lenses.append(lens)

    def clear(self):
        """Clear all lenses"""
        self.lenses = []
        self.results = []

    def compare(self) -> List[ComparisonResult]:
        """Compare all added lenses.

        A lens that cannot be measured still gets a row: its unavailable
        values are ``None`` (shown as ``N/A``) and the reason is kept in
        ``warnings``. One bad record never stops the others.
        """
        self.results = []

        for lens in self.lenses:
            warnings: List[str] = []
            aberrations: Dict[str, Any] = {}
            try:
                aberrations = AberrationsCalculator(as_system(lens)).calculate_all_aberrations()
            except Exception as e:  # noqa: BLE001 - one bad lens must not stop the table
                warnings.append(f"aberration calculation failed: {e}")
            if aberrations.get("valid") is False:
                warnings.append(aberrations.get("error") or "some metrics could not be measured")

            metrics_valid = aberrations.get("valid") is not False

            def measured(key: str) -> Optional[float]:
                """A measured value, or None when the aberration pass failed.

                The error path fills its dictionary with placeholder zeros;
                publishing those as measurements is what made a failed trace
                look like a perfect lens.
                """
                if not metrics_valid:
                    return None
                value = aberrations.get(key)
                return value if isinstance(value, (int, float)) else None

            metrics = PerformanceMetrics(lens)
            try:
                edge_thickness = lens.calculate_edge_thickness()
            except Exception as e:  # noqa: BLE001 - reported as a warning
                edge_thickness = None
                warnings.append(f"edge thickness unavailable: {e}")

            feasible, reason = check_physical_feasibility(
                lens.radius_of_curvature_1,
                lens.radius_of_curvature_2,
                lens.thickness,
                lens.diameter,
                is_parabolic_1=lens.is_parabolic_1,
                parabolic_sag_1=lens.parabolic_sag_1,
                is_parabolic_2=lens.is_parabolic_2,
                parabolic_sag_2=lens.parabolic_sag_2,
                clear_aperture_1=lens.clear_aperture_1,
                clear_aperture_2=lens.clear_aperture_2,
                conic_constant_1=lens.conic_constant_1,
                conic_constant_2=lens.conic_constant_2,
                asphere_coefficients_1=lens.asphere_coefficients_1,
                asphere_coefficients_2=lens.asphere_coefficients_2,
            )
            if not feasible and reason:
                warnings.append(reason)
            if edge_thickness is not None and edge_thickness < MIN_EDGE_THICKNESS:
                warnings.append(
                    f"edge thickness {edge_thickness:.2f} mm is below the "
                    f"{MIN_EDGE_THICKNESS:.2f} mm manufacturing floor"
                )

            spherical = measured("spherical")
            chromatic = measured("chromatic")
            coma = measured("coma")
            focal_length = _prefer(
                measured("focal_length"), _call_or_none(lens.calculate_focal_length)
            )
            airy_radius = _prefer(
                measured("airy_disk_diameter"),
                _call_or_none(metrics.calculate_airy_disk_radius),
            )
            airy_diameter = measured("airy_disk_diameter")
            if airy_diameter is not None:
                airy_radius = airy_diameter / 2.0
            result = ComparisonResult(
                name=lens.name,
                focal_length=focal_length,
                f_number=_prefer(measured("f_number"), _call_or_none(metrics.calculate_f_number)),
                numerical_aperture=_prefer(
                    measured("numerical_aperture"),
                    _call_or_none(metrics.calculate_numerical_aperture),
                ),
                spherical_aberration=abs(spherical) if spherical is not None else None,
                chromatic_aberration=chromatic,
                coma=abs(coma) if coma is not None else None,
                diameter=lens.diameter,
                thickness=lens.thickness,
                material=lens.material,
                airy_disk_radius=airy_radius,
                back_focal_length=_call_or_none(lens.calculate_back_focal_length),
                rms_spot=measured("spot_rms"),
                astigmatism=measured("astigmatism"),
                field_curvature=measured("field_curvature"),
                distortion=measured("distortion"),
                edge_thickness=edge_thickness,
                warnings=warnings,
            )

            self.results.append(result)

        return self.results

    def get_parameter_differences(self) -> Dict[str, Dict[str, float]]:
        """Get differences for each parameter across all lenses"""
        if len(self.results) < 2:
            return {}

        diffs = {}

        # Compare each numeric parameter
        params = [
            "focal_length",
            "f_number",
            "numerical_aperture",
            "spherical_aberration",
            "chromatic_aberration",
            "coma",
            "diameter",
            "thickness",
            "airy_disk_radius",
        ]

        for param in params:
            values = [
                value
                for value in (getattr(r, param) for r in self.results)
                if isinstance(value, (int, float))
            ]
            if len(values) < 2:
                diffs[param] = {
                    "min": None,
                    "max": None,
                    "range": None,
                    "percent_diff": None,
                }
                continue
            min_val = min(values)
            max_val = max(values)

            diffs[param] = {
                "min": min_val,
                "max": max_val,
                "range": max_val - min_val,
                "percent_diff": (((max_val - min_val) / max_val * 100) if max_val != 0 else 0),
            }

        return diffs

    def rank_by_parameter(self, parameter: str, ascending: bool = True) -> List[ComparisonResult]:
        """Sort measured values and keep unmeasurable rows last in either direction."""
        measured = []
        missing = []
        for result in self.results:
            if getattr(result, parameter) is None:
                missing.append(result)
            else:
                measured.append(result)

        measured.sort(key=lambda row: getattr(row, parameter), reverse=not ascending)
        return measured + missing

    def get_best_overall(
        self, weights: Optional[Dict[str, float]] = None
    ) -> Optional[ComparisonResult]:
        """Return the highest-scoring lens with all weighted measurements.

        Zero weights disable a criterion. Return None if no criteria are active
        or no lens has all the required measurements.
        """
        if weights is None:
            weights = {
                "spherical_aberration": -1.0,  # Negative = lower is better
                "chromatic_aberration": -1.0,
                "coma": -1.0,
                "numerical_aperture": 1.0,  # Positive = higher is better
                "airy_disk_radius": -1.0,
            }

        criteria = {name: weight for name, weight in weights.items() if weight != 0}
        if not criteria:
            return None

        best = None
        best_score = 0.0
        for result in self.results:
            score = 0.0
            for param, weight in criteria.items():
                value = getattr(result, param, None)
                if not isinstance(value, (int, float)):
                    break
                score += value * weight
            else:
                if best is None or score > best_score:
                    best, best_score = result, score
        return best

    def generate_comparison_table(self) -> str:
        """Generate text table of comparison"""
        if not self.results:
            return "No lenses to compare"

        lines = []
        lines.append("=" * 80)
        lines.append("LENS COMPARISON")
        lines.append("=" * 80)
        lines.append("")

        # Header
        lines.append(f"{'Parameter':<25} " + " ".join(f"{r.name[:12]:>12}" for r in self.results))
        lines.append("-" * 80)

        # Rows
        for label, attr, fmt, scale in COMPARISON_COLUMNS:
            values = [
                f"{format_comparison_value(getattr(r, attr), fmt, scale):>12}" for r in self.results
            ]
            lines.append(f"{label:<25} " + " ".join(values))

        lines.append("Warnings")
        for result in self.results:
            note = "; ".join(result.warnings) if result.warnings else "-"
            lines.append(f"  {result.name}: {note}")

        lines.append("=" * 80)

        return "\n".join(lines)

    def export_to_csv(self, filename: str) -> Optional[str]:
        """Export comparison to CSV file.

        Returns:
            ``"No lenses to compare"`` when no comparison has run, otherwise
            ``None``.
        """
        if not self.results:
            return "No lenses to compare"

        fieldnames = self.results[0].to_dict().keys()
        with atomic_write_text(filename, newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            for result in self.results:
                row = {
                    key: ("N/A" if value is None else value)
                    for key, value in result.to_dict().items()
                }
                writer.writerow(row)
        return None
