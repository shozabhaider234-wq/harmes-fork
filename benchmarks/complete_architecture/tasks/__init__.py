"""Task registry. Modules listed here define TASKS (independent track) and WORKFLOWS (continual track)."""
import importlib

_MODS = ["t_poly", "t_swe", "t_gaia", "t_term", "t_longcot", "t_oolong"]


def all_tasks():
    out = []
    for m in _MODS:
        try:
            mod = importlib.import_module(f".{m}", __package__)
        except ModuleNotFoundError as exc:
            if exc.name and exc.name.endswith(m):
                continue
            raise
        out.extend(mod.TASKS)
    return out


def dev_tasks():
    return importlib.import_module(".t_dev", __package__).TASKS


def workflows():
    return importlib.import_module(".t_workflows", __package__).WORKFLOWS
