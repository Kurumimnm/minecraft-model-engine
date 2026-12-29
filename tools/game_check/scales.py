"""The same model at sizes from 1/4 to 16 and ten million blocks from the middle of the world, seen from distances in
proportion, must give the same picture apart from fog; a large model must stay visible while its feet are outside the picture.

  python tools/game_check/scales.py plan run/check/scales.txt
  ./gradlew runClient -Pworld=flat -PgameCheck=run/check/scales.txt
  python tools/game_check/scales.py compare run/screenshots

Needs a render distance of at least 10 chunks, because servers do not send anything from further away.
"""
import sys
from pathlib import Path

import numpy as np
from PIL import Image

SIZES = (0.25, 1, 4, 16)
FAR = 10_000_000


def plan():
    out = ["/kill @e[type=!player]", "/gamemode spectator @a", "/time set noon", "/tick freeze"]
    for name, x, size in [*(("%g" % s, 0, s) for s in SIZES), ("far", FAR, 1)]:
        cam = f"{x + 0.5} {100 + 1.5 * size} {0.5 - 8 * size}"
        out += [f"/tp @a {cam}", f"camera {cam} 0 0", "seconds 3" if x else "seconds 0.5",
                f'/summon model_engine_test:display {x + 0.5} 100 0.5 {{model:"example:gallery",size:{size}f,Rotation:[180f,0f]}}',
                "seconds 1.5", f"shot scale-{name}", "/kill @e[type=!player]", "seconds 0.5", f"shot scale-{name}-empty"]
    out += ['/tp @a 0.5 140 -20', 'camera 0.5 140 -20 0 0', "seconds 2",
            '/summon model_engine_test:display 0.5 100 0.5 {model:"example:gallery",size:16f,Rotation:[180f,0f]}', "seconds 1",
            "shot scale-top", "bench seen 20", "camera 0.5 140 -40 180 0", "seconds 0.3", "bench behind 20",
            "/kill @e[type=!player]", "camera 0.5 140 -20 0 0", "seconds 0.5", "shot scale-top-empty"]
    return "\n".join(out) + "\n"


def picture(folder, name):
    a, b = (np.asarray(Image.open(folder / f"scale-{name}{e}.png").convert("RGB")).astype(int) for e in ("", "-empty"))
    return a, np.abs(a - b).max(2) > 12


def compare(folder):
    good = True
    base, mask = picture(folder, "1")
    for name in [*("%g" % s for s in SIZES), "far"]:
        a, m = picture(folder, name)
        iou = (m & mask).sum() / (m | mask).sum()
        # Minecraft mixes in its fog colour with the distance: find how much, then compare the rest
        both, haze = m & mask, a[-1, 0]
        towards = haze - base[both]
        fog = float(((a[both] - base[both]) * towards).sum() / (towards ** 2).sum())
        error = np.median(np.abs(base[both] + fog * towards - a[both]).max(1)) / 255
        ok = iou > 0.99 and error < 0.02
        good &= ok
        print(f"scale={name} pixels={m.sum()} iou={iou:.4f} fog={fog:.3f} colour_error_median={error:.4f} ok={ok}")
    top = picture(folder, "top")[1].sum()
    good &= top > 5000
    print(f"feet outside the picture: pixels={top} ok={top > 5000}")
    return good


if sys.argv[1] == "plan":
    Path(sys.argv[2]).write_text(plan())
else:
    sys.exit(0 if compare(Path(sys.argv[2])) else 1)
