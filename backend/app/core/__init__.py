"""Cross-cutting backend core: settings, errors, security, dependencies, permissions, i18n, …

Modules here must stay import-light (no routers, no feature services) so that every other
package can depend on them without import cycles.
"""
