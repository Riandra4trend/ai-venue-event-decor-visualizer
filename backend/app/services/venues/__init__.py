"""Package B1 – venues & capture services (DV-FR-01/02/03/04/74/90/94/95/100/102).

Modules:

* :mod:`.venues` – venue library CRUD, listing and ``VenueOut`` serialization;
* :mod:`.shotlists` – guided capture shot lists per event type;
* :mod:`.photos` – privacy-first photo upload pipeline, listing, edits, ``photo.analyze`` jobs;
* :mod:`.rights` – photo ownership / reuse permission and the permission document;
* :mod:`.sharing` – venue shares with other organizations;
* :mod:`.markers` / :mod:`.posters` – alignment markers, poster PNG and A4 print PDF;
* :mod:`.alignment` – two-point alignment points and the venue frame;
* :mod:`.twins` – 3D twin (GLB) upload and visibility.

Helpers other packages may reuse: :func:`.markers.default_pose`, :func:`.markers.marker_out`,
:func:`.posters.ar_url`, :func:`.twins.visible_twin` / :func:`.twins.twin_out`, :func:`.photos.photo_out`.
"""

from __future__ import annotations

import app.i18n.venues  # noqa: F401  (registers the B1 messages for non-HTTP callers as well)
