"""Job handler modules (one per feature, e.g. ``photo.py``, ``assets.py``, ``previews.py``, ``quotes.py``).

Every module in this package is imported automatically by :func:`app.jobs.registry.autodiscover`;
handlers register with ``@job_handler("<type>")``.
"""
