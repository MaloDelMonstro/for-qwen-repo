"""Точка входа ASCII Studio."""

import sys


def run():
    # Если приложение запущено из AppImage — добавим bundled ffmpeg в PATH
    import os
    here = os.path.dirname(os.path.abspath(__file__))
    for cand in (os.path.join(here, "bin"),
                 os.path.join(os.environ.get("APPDIR", ""), "usr", "bin")):
        if os.path.isdir(cand):
            os.environ["PATH"] = cand + os.pathsep + os.environ.get("PATH", "")

    from ascii_studio.gui import main
    main()


if __name__ == "__main__":
    run()
