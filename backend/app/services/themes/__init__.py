"""Theme studio data (package B3, DV-FR-20/21/22/23/26/27).

Modules (import the one you need; this package ``__init__`` stays import-light on purpose):

* :mod:`.vocab` – zones, palette roles, densities, moods, adat, style tags, materials, decor colors (EN + ID);
* :mod:`.element_schema` – element control definitions per element type (``GET /elements/schema``) and
  ``validate_params``;
* :mod:`.presets` – the 15 global theme presets; :mod:`.seed` – their idempotent start-up upsert;
* :mod:`.coerce` – lenient conversion of untrusted brief data (LLM output, stored JSON) into
  :class:`app.schemas.themes.DesignBriefStructured`;
* :mod:`.rules_parser` – deterministic Indonesian + English free-text parser;
* :mod:`.builder` – theme → brief, rules merge, reference hints;
* :mod:`.catalog_match` – deterministic mapping of brief elements to catalog items (``search_catalog``);
* :mod:`.gemini_brief` – Gemini path of ``POST /briefs/parse`` (function calling to ``search_catalog``);
* :mod:`.briefs`, :mod:`.themes`, :mod:`.references` – orchestration used by the router (and by other
  packages, e.g. B6 creating a scene brief from a theme);
* :mod:`.describe` – English/Indonesian phrases of briefs and elements for prompts and proposals.
"""
