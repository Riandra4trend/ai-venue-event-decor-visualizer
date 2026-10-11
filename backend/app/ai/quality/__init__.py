"""Quality providers (kind ``quality``): structure check (ARCHITECTURE §5.7, DV-FR-71) and catalog fidelity.

* ``classic`` (CPU, priority 10): SSIM + Canny edge F1 over protected pixels; similarity from OKLab color
  histograms, HOG shape descriptors and silhouette overlap of alpha-masked crops.
* ``gpu_http`` (priority 100): SigLIP 2 similarity on the GPU server; structure delegates to ``classic``.
"""
