"""Refresh presence diagnostics without a second scoring/judge route."""


def evaluate(out, manifest):
    from . import import_presence
    # Presence supports discovery/capture planning, never formal score credit.
    import_presence.evaluate(out)
