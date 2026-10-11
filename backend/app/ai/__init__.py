"""AI provider layer (ARCHITECTURE §2.9–2.11).

* :mod:`app.ai.base` — shared dataclasses (``ZoneMask``, ``CameraModel``, ``EditRequest`` …) and the
  ``Provider`` base classes per kind.
* :mod:`app.ai.registry` — ``@register_provider`` / ``get_provider(kind)`` / ``providers_status()``.
  Every module under ``app/ai/**`` is imported automatically on first registry use, so a feature
  package only has to drop a module (e.g. ``app/ai/segmentation/classical.py``) that registers its
  provider classes.
* :mod:`app.ai.licenses` — model license register + ``enforce_commercial_license``.
* :mod:`app.ai.gpu_client` — HTTP client for the optional GPU inference server.
* :mod:`app.ai.gemini` — Gemini client (JSON mode, function calling, privacy guard).

Keep this package ``__init__`` free of imports: the registry imports every submodule.
"""
