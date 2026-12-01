# Re-export sub-package modules under the old flat namespace so that repair
# modules written against ``pipeline.eval.whitebox.core`` continue to work
# after the whitebox package was split into sub-packages.
#
# Imports are deferred to __getattr__ to avoid circular imports: plan/record/etc
# import from core.llm and core.paths at module level, so importing them here
# at package-init time creates a cycle.

_SUBMODULE_MAP = {
    # plan sub-package
    "plan":                   "..plan.plan",
    "coverage_plan":          "..plan.coverage_plan",
    "playable_rules":         "..plan.playable_rules",
    "unity_authored_builder": "...repair.unity_authored_builder",
    "unity_authored_scene":   "...repair.unity_authored_scene",
    "unity_natural_entry":    "...repair.unity_natural_entry",
    "unity_input":            "engine_adapters.unity3d.playtest.unity_input",
    "unity_editor":           "engine_adapters.unity3d.playtest.unity_editor",
    # record sub-package
    "capture":    "..record.capture",
    "native_log": "..record.native_log",
    "record":     "..record.record",
    "state_entry":"..record.state_entry",
    # judge sub-package
    "judge": "..judge.judge",
    # evidence sub-package
    "evidence":          "..evidence.evidence",
    "image_transport":   "..evidence.image_transport",
    "request_transport": "..evidence.request_transport",
    "action_links":      "..evidence.action_links",
}

__all__ = list(_SUBMODULE_MAP)


def __getattr__(name: str):
    if name in _SUBMODULE_MAP:
        import importlib
        mod = importlib.import_module(_SUBMODULE_MAP[name], package=__name__)
        globals()[name] = mod
        return mod
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
