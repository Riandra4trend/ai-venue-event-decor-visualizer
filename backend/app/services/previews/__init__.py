"""Preview pipeline services (B5): themed photo previews, region edits, instant recolor, structure check,
catalog fidelity, labels & provenance (XMP, C2PA on export), 2× detail zoom and ratings.

Modules:

* :mod:`.common` — constants, storage keys, org-scoped lookups, response builders;
* :mod:`.briefs` — effective design brief (brief → theme fallback → scene data → request overrides) and the
  zones a request decorates;
* :mod:`.references` — catalog reference cut-outs (brief matches, element items, photo placements);
* :mod:`.prompts` — editing prompts from the brief (Gemini "lite" polishing, template fallback);
* :mod:`.create` — ``POST /previews`` validation and enqueueing;
* :mod:`.pipeline` — the ``preview.generate`` job (edit → structure check → fidelity → label → store);
* :mod:`.storing` — labeled / clean / thumbnail files with XMP provenance;
* :mod:`.recolor`, :mod:`.zoom`, :mod:`.export`, :mod:`.manage` (list/get/delete/ratings).
"""
