"""Privacy providers (``kind = "privacy"``): detect faces and people before anything is stored or sent.

* ``gpu_http`` (priority 100) — GPU server ``/v1/segment`` with text prompts (person, face), plus local
  face detection for defense in depth; available only when ``GPU_SERVER_URL`` is set and healthy.
* ``yunet`` (priority 50) — OpenCV YuNet face detector (``MODELS_DIR/face_detection_yunet_2023mar.onnx``,
  ``python -m app.scripts.download_models --only yunet``) + HOG people detector.
* ``haar`` (priority 10) — bundled Haar cascades (frontal default + alt2 + profile, mirrored profile) +
  HOG people detector. Always available.

The CPU providers only report a HOG person when it is confident or contains a detected face
(:func:`app.ai.privacy.detectors.corroborate_persons`): venue structure such as aisle runners and chair
backs otherwise produces weak person candidates that would permanently blur decor in stored photos.

Use :func:`app.services.privacy.mask_people` rather than calling providers directly.
"""
