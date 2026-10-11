"""Feature message catalogues (``app/i18n/<feature>.py``), imported automatically at start-up.

Each module either calls ``app.core.i18n.register_messages({...})`` or defines ``MESSAGES = {...}``::

    MESSAGES = {"venue.not_found": {"en": "Venue not found", "id": "Venue tidak ditemukan"}}
"""
