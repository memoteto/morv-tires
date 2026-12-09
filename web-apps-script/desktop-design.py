"""Read the pinned desktop design directly without importing Qt."""
import ast
import base64
import io
import json
import re
import subprocess
import sys
from pathlib import Path

from PIL import Image

REF = "1a9337a833920aeb7d67b29607942ab66164c051"
ROOT = Path(sys.argv[1]).resolve()


def read(name):
    return subprocess.check_output(["git", "-C", str(ROOT), "show", f"{REF}:morv/ui/{name}"])


def constants(filename, *names):
    result = {}
    for node in ast.parse(read(filename)).body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id in names:
                value = node.value
                if isinstance(value, ast.Call):
                    assert isinstance(value.func, ast.Name) and value.func.id == "dict" and not value.args
                    result[target.id] = {arg.arg: ast.literal_eval(arg.value) for arg in value.keywords}
                else:
                    result[target.id] = ast.literal_eval(value)
    assert set(result) == set(names), filename
    return result


def img_data(name):
    i = Image.open(io.BytesIO(read(name))).convert("RGBA")
    i.thumbnail((200, 108))
    out = io.BytesIO()
    i.save(out, "WEBP", quality=88)
    return "data:image/webp;base64," + base64.b64encode(out.getvalue()).decode("ascii")


def desktop_font():
    theme = constants("theme.py", "DEFAULT_FONT", "DEFAULT_SIZE", "BUNDLED")
    name = theme["DEFAULT_FONT"]
    assert re.fullmatch(r"[a-zA-Z ]+", name)
    for f in theme["BUNDLED"][name]:
        assert re.fullmatch(r"[a-zA-Z0-9.-]+\.ttf", f)
    return {"name": name, "size": theme["DEFAULT_SIZE"], "files": theme["BUNDLED"][name]}


tokens = constants("tokens.py", "LIGHT", "DARK", "LAYOUT")
shell = constants("shell.py", "NAV", "SIDE_WIDE", "SIDE_NARROW", "LOGO_HEIGHT")
placement = constants("placement.py", "SECTIONS", "DOMAIN_OWNER")
assert [x[0] for x in shell["NAV"]] == list(placement["SECTIONS"])
assert placement["DOMAIN_OWNER"]["pos"] == "sales"
paths = constants("icons.py", "PATHS")["PATHS"]
icons = {icon: paths[icon] for _, _, icon, _ in shell["NAV"]}
assert all(re.fullmatch(r"[<>=a-zA-Z0-9.' /,\-]+", v) for v in icons.values())
refresh = read("assets/fa6-arrows-rotate.svg").decode()
assert "Font Awesome Free 6.7.2" in refresh and "CC BY 4.0" in refresh
out = dict(source=REF, **tokens, **shell, posOwner=placement["DOMAIN_OWNER"]["pos"],
           paths=icons, logo=img_data("assets/sidebar_logo.png"), refresh=refresh, font=desktop_font())
print(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
