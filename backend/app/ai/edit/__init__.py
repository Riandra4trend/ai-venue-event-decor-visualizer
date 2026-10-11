"""Photo-preview editing providers (ARCHITECTURE §2.9, B5).

* :mod:`app.ai.edit.common` — shared vocabulary: design-brief parsing, zone-key matching, default elements
  per zone label, decor palettes, color words (EN/ID) and region-instruction parsing.
* :mod:`app.ai.edit.placement` — where catalog reference cut-outs go on a photo (explicit photo
  placements §5.3 or automatic placement by category and zone), shared by every editor and by the
  catalog-fidelity check.
* Providers (kind ``edit``): ``compositor`` (CPU procedural decor renderer, priority 10, always available),
  ``diffusers_local`` (in-process diffusers on CUDA, priority 50) and ``gpu_http`` (GPU server, priority 100).
"""
