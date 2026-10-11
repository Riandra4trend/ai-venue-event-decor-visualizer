"""Procedural decor renderer — the CPU ``edit`` provider ``compositor`` (B5).

Without a GPU this is what users see, so it dresses venue photos convincingly with deterministic,
seeded procedural rendering:

* :mod:`.canvas` — float canvas that tracks every modified pixel (the returned ``edited_mask``);
* :mod:`.sprites` — cached flower / leaf / petal sprites (roses, peonies, hydrangeas, orchids, daisies,
  baby's breath, pampas …) with radial shading;
* :mod:`.florals` — arrangements, garlands, flower stands, floral arches, centerpieces, flower walls;
* :mod:`.fabric` — wall drapes and backdrops with sinusoidal folds, swag valances, ceiling canopy/swags,
  table linens with pleated skirts, pillar wraps, stage skirting;
* :mod:`.lighting` — evening grade, colored uplights, fairy lights, chandeliers, candle glows;
* :mod:`.surfaces` — instant-recolor based surface changes, aisle runners (texture, trims, petals);
* :mod:`.objects` — catalog cut-outs pasted at their placements with contact shadows and color
  harmonization, signage;
* :mod:`.region` — rule-based region edits ("make the carpet white", "tambahkan gapura bunga …");
* :mod:`.render` — composes one variation from the zone plan; :mod:`.provider` registers the provider.
"""
