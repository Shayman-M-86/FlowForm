"""Discard application inference between snapshots, retaining dependency ASTs."""

import astroid
from astroid.context import InferenceContext
from astroid.inference_tip import clear_inference_tip_cache
from astroid.nodes._base_nodes import LookupMixIn


def reset() -> None:
    for name in list(astroid.MANAGER.astroid_cache):
        if name == "app" or name.startswith("app."):
            del astroid.MANAGER.astroid_cache[name]
    # A previous snapshot may have deleted, added or moved a module. Retain
    # dependency trees, but never their cached file lookup failures or paths.
    astroid.MANAGER._mod_file_cache.clear()
    InferenceContext().inferred.clear()
    clear_inference_tip_cache()
    LookupMixIn.lookup.cache_clear()
    astroid.nodes.ClassDef._metaclass_lookup_attribute.cache_clear()


def activate(project) -> None:
    reset()
    astroid.MANAGER.astroid_cache.update(project.modules)
