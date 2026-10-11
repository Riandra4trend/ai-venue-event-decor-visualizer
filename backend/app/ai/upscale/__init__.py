"""Upscale providers (kind ``upscale``) for the 2× detail zoom (DV-FR-41).

``gpu_http`` (Real-ESRGAN on the GPU server, priority 100) → ``dnn_superres`` (OpenCV FSRCNN ×2 from
``MODELS_DIR``, priority 50) → ``lanczos`` (Lanczos + unsharp mask, priority 10, always available).
"""
