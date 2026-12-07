User Guide
==========

This guide covers the current PySide6 application: the library, lens and
assembly editors, simulation, image quality, optimization, tolerancing, and
export. For installation, see :doc:`getting_started`; for the physics behind a
number, see :doc:`scientific/index`.

.. contents:: Table of Contents
   :local:
   :depth: 2

Scope and Limitations
---------------------

OpenLens models rotationally symmetric, refractive lens systems: single lenses
and multi-element assemblies with spherical, conic, even-polynomial asphere,
parabolic-sag, and Fresnel surfaces, an aperture stop, decentre/tilt, coatings,
and camera mounts. Ray tracing is sequential through those elements, including
total internal reflection and ghost paths.

It is not a general optical design package. Out of scope:

- reflective surfaces used as designed elements (mirrors), prisms, and other
  folded or non-sequential components;
- freeform and Zernike surfaces;
- a CAD kernel or a plugin system;
- full OpticStudio interoperability: the ``.zmx`` dialect is simplified and
  documented under Persistence and Interchange below.

The interactive simulation launches a parallel ray fan at one field angle per
run. The model and analysis API accept a field list and a finite object
distance, but the Simulation tab has no field-list editor.

The scope decision and any future expansion are recorded in
`#791 <https://github.com/pmaasz/openLens/issues/791>`_.

GUI Overview
------------

The main window keeps one active target: either a single lens or an optical
assembly. Selecting a library row loads that target into the editor tabs.

Selection Tab
^^^^^^^^^^^^^

The **Selection** tab is the library browser. It supports:

- browsing and filtering lenses and assemblies;
- loading a row into the active-target tabs;
- creating, duplicating, renaming, and deleting library records;
- saving to the SQLite library;
- importing/exporting JSON for interchange.

The default library is a per-user SQLite database. The status bar reports save
and load failures; a failed save is never presented as a success.

**New from Preset...** in the Selection tab or **File → New from Preset...**
opens the stock/preset browser. Presets are read-only catalogue entries: filter
by category or search by name, inspect the summary, and choose **Create**. The
result is an independent copy. A single-lens preset opens in the Lens Editor
and an assembly preset opens in the Assembly Editor; either remains unsaved
until you use **Save**.

Prescription Tab
^^^^^^^^^^^^^^^^

The **Prescription** tab shows the active lens or assembly as a read-only
surface table with radius, conic/parabolic term, thickness or air gap, material,
clear and mechanical semi-diameters, coating, and aperture-stop rows. The last
row's thickness is the distance from the rear surface to the image plane, not
an inter-surface gap; hover the column for the same note.

**Copy as CSV** puts the table on the clipboard and **Export CSV** writes it to
a file. The table is a view of the model, so edit values in the Lens Editor or
Assembly Editor.

Lens Editor Tab
^^^^^^^^^^^^^^^

The **Lens Editor** edits a single element and shows calculated properties as
the prescription changes.

**Surface parameters**

- Radius of curvature for each surface, in millimetres.
- Optional conic constant for each surface.
- Legacy parabolic sag control where a measured sag is preferred.
- Clear aperture and bevel for each surface.

**Geometry and material**

- Centre thickness and mechanical diameter.
- Material from the catalog, or a model glass defined by ``nd``/``Vd``.
- Design wavelength and operating temperature.
- Refractive index, either resolved from the selected glass or entered for a
  model glass.

**Coatings**

Each surface can carry a thin-film stack. Coating presets can be loaded from
the coating tools; the stack modulates reflected/transmitted energy while the
geometric ray direction continues to follow Snell's law.

**Calculated properties**

The panel updates focal length, optical power, back and front focal lengths,
working flange distance, edge thickness, and feasibility warnings. Thin or
negative edge thickness warnings mean the surfaces intersect inside the clear
aperture and the shape is not manufacturable as drawn.

Camera Mounts
^^^^^^^^^^^^^

The **Mount** group assigns a camera mount to the lens. It reports the
**working flange distance**, measured from the rear lens vertex to the sensor
plane:

.. code-block:: text

   working flange distance = back focal length + mount flange distance

Built-in mounts are C, CS, M42, M39, T, Fujifilm X, Leica M, Canon EF, and
Nikon F. Use **Manage mounts…** to add a custom mount from its flange
distance. Custom mounts are shared by every lens and stored in ``mounts.json``
under the per-user OpenLens data directory; ``OPENLENS_MOUNTS_PATH`` overrides
the file location.

.. code-block:: python

   from openlens.lens import Lens

   lens = Lens(radius_of_curvature_1=50.0, radius_of_curvature_2=-50.0)
   lens.mount_type = "M42"
   print(lens.calculate_working_flange_distance())

If the lens is afocal or the mount is unknown, the distance is ``None``. The
mount is saved with the lens in the SQLite library.

Assembly Tab
^^^^^^^^^^^^

The **Assembly** tab edits a multi-element ``OpticalSystem``:

- add, remove, reorder, and nest lens elements;
- set the air gap before each element;
- place an aperture stop in a gap and set its diameter and opening shape
  (circular, polygonal iris blades with a rotation, an annular obscuration,
  and optional spider vanes);
- apply decenter and tilt to individual elements;
- inspect the optical layout and element positions;
- edit tolerances and alignment values for the assembly.

Assembly edits are undoable. The window-level undo/redo controls follow the
active lens editor or assembly stack.

Simulation Tab
^^^^^^^^^^^^^^

The **Simulation** tab traces rays through a lens or assembly:

- choose a parallel fan and set its field angle, source height, and ray count;
- trace at one or more wavelengths;
- enable ghost reflections to inspect unwanted paths;
- place the detector at an absolute image plane, or leave it on **Auto** for
  the paraxial focus. The view marks a configured plane and reports the RMS
  spot measured there in either mode; the Performance spot metric and the
  optimizer's RMS-spot target use the same plane;
- switch between 2-D and 3-D views;
- clear the trace and reset the view without changing the optical model.

Vignetted rays are dropped at clear apertures or the system stop. The status
area reports the trace result; a failed trace is not replaced by an empty
“perfect” image.

Performance Tab
^^^^^^^^^^^^^^^

The **Performance** tab calculates the image-quality dashboard:

- first-order values (EFL, BFL, f-number, numerical aperture);
- Seidel spherical, coma, astigmatism, field curvature, and distortion;
- axial and lateral chromatic estimates;
- RMS spot size and AIRY disk diameter;
- Strehl ratio and RMS wavefront error;
- MTF cutoff;
- relative illumination per field, split into natural cos⁴ falloff,
  geometric vignetting and the fraction of rays lost, normalized to 100% on
  axis;
- spot diagram, ray fan, field curves, PSF, MTF, wavefront, ghost, and bokeh
  views. The **Wavefront** dialog shows the OPD map, a bar chart and a table
  of the Zernike coefficients in waves (Noll or OSA/ANSI indexing, 15 terms by
  default), with the residual RMS and the fraction of the pupil that was
  fitted; obscured and vignetted samples are excluded rather than producing
  NaN coefficients. **Bokeh** renders the out-of-focus image of the stop at
  the defocus entered in the calculation parameters, so iris blades, an
  annular obscuration, and spider vanes change the visible blur shape.

Enable **Ray Aiming** in the calculation parameters to launch each ray at the
aperture stop instead of the paraxial entrance pupil. This preserves wide-angle
bundles that the paraxial grid would otherwise clip at the stop, and the spot
and wavefront results report how many rays fell back to the paraxial launch.
Aiming is off by default, so existing results are unchanged.

Expensive calculations run in background workers. If a trace or wavefront
sample fails, the affected field is reported as unavailable or invalid instead
of zero. See :doc:`scientific/image_quality` for the definitions and limits of
each metric.

Optimization Tab
^^^^^^^^^^^^^^^^

The **Optimization** tab builds a merit function from variables and targets:

- choose radii, thicknesses, air gaps, and selected system parameters as
  variables;
- target focal length, back focal length, aberration values, or other metrics;
- run the default simplex optimizer, or choose damped least squares (the
  standard local solver for lens design) or a global search;
- inspect the merit value, iteration and evaluation counts, and variable
  values after convergence.

The merit function penalizes invalid geometry such as negative edge thickness.
Optimization runs on a copy of the model until the result is applied, so a
cancelled run does not leave a half-mutated assembly behind.

Tolerancing Tab
^^^^^^^^^^^^^^^

The **Tolerancing** tab studies manufacturing and environmental variation:

- define tolerance sets for radii, thickness, gaps, decentre, tilt, and index;
- run sensitivity or Monte Carlo analysis;
- inspect the distribution of spot, MTF, or other image-quality metrics;
- save tolerance sets with the lens or assembly metadata.

A nominal design with a small spot but no tolerance margin is not yet a
manufacturable design. Compensators and focus adjustment should be included
explicitly.

Startup and Updates
-------------------

The welcome screen checks the latest GitHub release in the background while the
rest of the window stays responsive. Under the title it reports one of:

- the running version is up to date;
- a newer version is available;
- the newer release has no build for the current operating system and
  architecture;
- the check could not reach GitHub.

The check is advisory. A network failure never blocks startup and never opens
an error dialog; use **Retry** on the welcome screen to check again.

When a compatible newer release exists, the available action depends on how
OpenLens was installed:

Standalone Linux and Windows build
    **Download and install** fetches the release asset, waits for the current
    process to exit, replaces the executable, and starts the new version. If
    the replacement cannot be written, the old executable is started again and
    the reason is written to ``openlens-update-error.log`` beside the
    downloaded file.

Standalone macOS build
    **Download and install** fetches the matching ``macOS-arm64`` or
    ``macOS-x64`` archive, extracts it under ``~/Downloads``, and opens the new
    application bundle. Drag that bundle to **Applications** to keep it, then
    close the old copy.

Source checkout or pip install
    **Download from GitHub** opens the release page. OpenLens does not replace
    a Python-managed installation behind the package manager's back.

After a standalone update restarts, the new version opens the SQLite library
normally. Schema migrations run as part of database initialization, so an
update that changes the schema upgrades the existing library in place. Back up
the database before skipping several major versions.

.. note::

   The update check contacts the public GitHub Releases API at startup. It
   sends no library data, only a request for the latest release metadata. Set
   ``OPENLENS_NO_UPDATE_CHECK=1`` to skip the request; the welcome screen then
   shows only the running version.

Lens Types and Sign Convention
------------------------------

OpenLens uses the standard Cartesian convention: positive radius means the
centre of curvature is to the right, and positive distances are to the right.
A biconvex lens in air therefore has ``R1 > 0`` and ``R2 < 0``.

.. list-table:: Common shapes
   :header-rows: 1
   :widths: 22 34 44

   * - Shape
     - Radii
     - Behaviour
   * - Biconvex
     - ``R1 > 0``, ``R2 < 0``
     - Positive (converging) power.
   * - Plano-convex
     - one radius flat/infinite, the other curved
     - Positive power.
   * - Biconcave
     - ``R1 < 0``, ``R2 > 0``
     - Negative (diverging) power.
   * - Meniscus
     - both radii same sign
     - Positive or negative depending on the relative magnitudes.

A flat surface is represented by an infinite radius; the model treats a zero
radius as flat in the property setters. Use ``conic_constant_1`` or
``conic_constant_2`` for an aspheric surface when a sphere is not sufficient.
For a general even-order polynomial asphere, set ``asphere_coefficients_1`` or
``asphere_coefficients_2`` to an ordered ``A4..A16`` list; the sag is the conic
sag plus ``A4*r^4 + A6*r^6 + ...``.

.. code-block:: python

   lens.asphere_coefficients_1 = [-1e-6, 2e-9]  # A4, A6

Material Database
-----------------

The material catalog stores refractive index, Abbe number, Sellmeier
coefficients, thermal expansion, and Schott TIE-19 temperature coefficients
where available. Common entries include BK7, SF11, F2, and fused silica.

.. code-block:: python

   from openlens.material_database import MaterialDatabase

   db = MaterialDatabase()
   bk7 = db.get_material("BK7")
   print(f"BK7 nd: {bk7.nd:.4f}, Vd: {bk7.vd:.1f}")

   lens = Lens.for_material("BK7", radius_of_curvature_1=50.0,
                            radius_of_curvature_2=-50.0)
   print(f"Index at 550 nm: {lens.refractive_index_at(550.0):.4f}")

An unknown material is not silently replaced by BK7 when an explicit
``refractive_index`` is stored on the lens. Model glass defined by ``nd`` and
``Vd`` uses an analytic dispersion model and has no catalog thermal
coefficients.

Ray Tracing
-----------

The UI ray tracer and the Python tracers share the same surface intersection
and refraction code. A parallel fan is launched relative to the front vertex;
the default fills the full aperture so rim aberration is included. Point
sources use a position and an angular range. Off-axis analysis rotates or
displaces the bundle instead of changing the lens model.

For a first-order check, use the paraxial matrix results (EFL, BFL, FFL).
For a real design, inspect the ray fans and spot diagrams at the intended
field and wavelength.

Mounts and Mechanical Output
----------------------------

**File → Export** provides:

- **STL** for lens solids and printable models;
- **STEP** for lenses plus suggested cells, spacers, and a barrel;
- **ISO 10110** for a manufacturing-style drawing;
- **Report** for a text/plot summary.

The STEP housing is derived from the current assembly and mount. Threads are
specified in the part name but are not modeled as helical solids without a CAD
kernel. Treat the suggested housing as a mechanical starting point and verify
it in CAD before manufacture.

Persistence and Interchange
---------------------------

SQLite is the application's source of truth. **Save** updates the active
library record; **Save As...** writes a JSON copy. JSON is also used for
import/export and for user preferences such as custom mounts, but it is not the
primary library.

A lens stores its mount type, wavelength, temperature, conic/parabolic terms,
clear apertures, bevels, coatings, and metadata. An assembly stores its element
order, air gaps, stop, alignment, and tolerance metadata. Round-tripping through
SQLite or JSON preserves those fields.

Zemax Prescription Import and Export
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

**File → Import → Zemax Prescription (.zmx, simplified dialect)...** reads a
sequential ``.zmx`` file into the assembly editor, and **File → Export** writes
the active lens or assembly in the same dialect. Lengths and curvatures are
converted from the file's ``UNIT`` header to millimetres on import.

The dialect covers the sequential prescription OpenLens models: ``SURF``
blocks with ``TYPE``, ``CURV``, ``DISZ``, ``DIAM``, ``GLAS``, ``CONIC``, and
``STOP``; asphere coefficients and coating labels are written when present.
It is a readable interchange format, not a full OpticStudio interchange. A
foreign file's unsupported constructs are skipped and reported in a warning
dialog with the source line, for example:

.. code-block:: text

   Zemax import: line 8: unsupported surface type 'COORDBRK' skipped

Import failures leave the current lens or assembly untouched. Coatings survive
as labels only: the thin-film stack itself is not represented in ``.zmx``.

Undo, Redo, and Safety
----------------------

- **Ctrl+Z / Ctrl+Y** (or the platform equivalents) undo and redo lens and
  assembly edits.
- Deleting a library row asks for confirmation; the last remaining lens cannot
  be deleted.
- Analysis runs in background workers and reports failures instead of freezing
  the window.
- Close with unsaved edits prompts before discarding them.
- Optional dependencies are guarded; missing plotting libraries disable those
  views without preventing startup.

Keyboard and Menu Reference
---------------------------

- **Ctrl+N** new lens, **Ctrl+O** open, **Ctrl+S** save, **Ctrl+Shift+S** save as.
- **Ctrl+D** duplicate the current lens.
- **Ctrl+0** reset the window layout.
- **Edit** provides undo, redo, duplicate, and delete.
- **Lens** lists library lenses and assemblies for quick switching.
- **View** switches the 2-D view orientation and resets the window.
- **Help** opens About and the keyboard-shortcut list.

Further Reading
---------------

- :doc:`scientific/optics` - sign conventions, surface sag, lens equations.
- :doc:`scientific/image_quality` - aberrations, PSF, MTF, Strehl.
- :doc:`scientific/thermal_mechanical` - thermal scaling, mounts, housings.
- :doc:`api/index` - Python API reference.
