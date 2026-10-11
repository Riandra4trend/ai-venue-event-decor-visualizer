"""Package B6 services: clients, events, options (scenes), versions, placed items, templates, compare, search.

Modules:

* :mod:`.placements` – placed-item validation, item operations and serialization (shared with B9 live sync);
* :mod:`.clients` – client validation (E.164 phones), UU PDP erase and export;
* :mod:`.lifecycle` – event and scene status transitions, approval;
* :mod:`.scenes` – option creation (blank / theme / template / duplicate), labels, scene data merge;
* :mod:`.templates` – save-as-template and re-fit math;
* :mod:`.areas` – venue areas (photos) in shot-list order, image resolution for compare / thumbnails;
* :mod:`.serializers` – response builders shared by the router.

Import the submodules directly (``from app.services.events.placements import apply_item_op``).
"""
