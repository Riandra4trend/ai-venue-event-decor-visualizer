"""Client share & collaboration services (B7; DV-FR-51/52/53/54/94).

Modules: ``common`` (constants, text cleaning, signed URLs), ``links`` (vendor share-link management, QR),
``view`` (what a link exposes + the share page), ``pins`` (PIN unlock with lockout), ``voters``, ``votes``
(upsert + summary), ``comments`` (public / vendor comments, change requests, inbox), ``favorites`` and
``proposal``.

This package module deliberately imports nothing: ``app.schemas.share`` imports ``common`` and the service
modules import the schemas.
"""
