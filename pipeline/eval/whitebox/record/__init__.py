def __getattr__(name):
    if name in ('VERSION', '_collect', 'three_js_plan'):
        from .record import VERSION, _collect, three_js_plan
        g = {'VERSION': VERSION, '_collect': _collect, 'three_js_plan': three_js_plan}
        globals().update(g)
        return g[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
