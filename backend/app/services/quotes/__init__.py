"""B8 — bill of materials, quotes, proposal PDF, setup guide & checklist, availability (DV-FR-60..64).

Modules:

* :mod:`~app.services.quotes.bom` — BOM inputs, quantity rules, lines, warnings, overrides (§5.4)
* :mod:`~app.services.quotes.quote_math` — pure quote arithmetic (§5.5)
* :mod:`~app.services.quotes.quotes` — quote numbering, CRUD, status transitions, event funnel
* :mod:`~app.services.quotes.availability` — inventory reservations per date (DV-FR-64)
* :mod:`~app.services.quotes.proposal` — proposal text (Gemini *lite* + bilingual template) and job logic
* :mod:`~app.services.quotes.pdf` — reportlab documents (proposal, setup guide)
* :mod:`~app.services.quotes.positions` — human-readable item positions for the crew
* :mod:`~app.services.quotes.setup` — setup guide, checklist, progress (DV-FR-63)
* :mod:`~app.services.quotes.views` — API response builders

Prices, quantities and availability are always computed here, never by an LLM.
"""

from __future__ import annotations

import app.i18n.quotes  # noqa: F401  (registers every message used by this package, also in workers)
