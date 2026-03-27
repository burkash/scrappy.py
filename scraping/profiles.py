
import json
import os

PROFILES_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "websites_saved")


def _ensure_dir():
    os.makedirs(PROFILES_DIR, exist_ok=True)


def save_profile(name: str, config_dict: dict) -> None:
    _ensure_dir()
    config_dict["name"] = name
    path = os.path.join(PROFILES_DIR, f"{name}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(config_dict, f, indent=2, ensure_ascii=False)


def load_profile(name: str) -> dict:
    path = os.path.join(PROFILES_DIR, f"{name}.json")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def list_profiles() -> list[str]:
    _ensure_dir()
    profiles = []
    for fname in sorted(os.listdir(PROFILES_DIR)):
        if fname.endswith(".json"):
            profiles.append(fname[:-5])
    return profiles


def delete_profile(name: str) -> None:
    path = os.path.join(PROFILES_DIR, f"{name}.json")
    if os.path.exists(path):
        os.remove(path)
