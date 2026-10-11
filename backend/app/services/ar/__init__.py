"""Persistent AR scenes, live sync, placement assist, offline manifests, captures and pilot metrics (B9).

Modules:

* :mod:`app.services.ar.common`   – share-link scene visibility, long-lived signed URLs, real sizes and the
  AR item shape (ARCHITECTURE §4.17);
* :mod:`app.services.ar.package`  – the AR package of a scene (vendor and share-link variants);
* :mod:`app.services.ar.ops`      – adapter to the scene placement service of B6 (validation + mutation);
* :mod:`app.services.ar.live`     – WebSocket rooms implementing the live sync protocol (§5.9);
* :mod:`app.services.ar.assist`   – typed/spoken placement requests → proposed ops (Gemini + EN/ID rules);
* :mod:`app.services.ar.manifest` – offline pre-cache manifest (DV-FR-110);
* :mod:`app.services.ar.captures` – "AR preview" screenshots (DV-FR-111);
* :mod:`app.services.ar.metrics`  – PRD pilot goal metrics.
"""
