"""Venue segmentation providers (``kind = "segmentation"``, ARCHITECTURE §2.9, DV-FR-10).

* ``heuristic`` (priority 10, CPU, always available) — classical computer vision for event venues:
  vanishing point / horizon from line segments, a box-room layout fitted with colour likelihoods
  (ceiling / walls / floor), then decor-relevant objects (aisle, stage or pelaminan, backdrop, pillars,
  windows, doors, entrance, tables, chairs, carpet vs. floor). See :mod:`.heuristic`.
* ``gpu_http`` (priority 100) — SAM 3 text prompts on the optional GPU server (``POST /v1/segment``).

Both return :class:`~app.ai.base.ZoneMask` objects (uint8 0/255 masks at the input size). The heuristic
provider returns :class:`~app.ai.segmentation.common.SegmentedZone` (a ``ZoneMask`` with a ``meta`` dict:
instance geometry, stage elevation …) and records the estimated horizon in ``provider.last_meta``-free
results via :func:`app.ai.segmentation.heuristic.segment_venue` for callers that need it.
"""
