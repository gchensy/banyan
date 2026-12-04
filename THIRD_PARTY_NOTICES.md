# Third-party notices

Banyan is MIT-licensed (see `LICENSE`). It includes, or is tested against, the following
third-party material. Each keeps its own license.

| Component | Where | License | Notes |
| --- | --- | --- | --- |
| BoardUI | `web/components/{base,application,foundations}/` | MIT, see `web/components/BOARDUI-LICENSE` | UI components copied as source |
| twitter-text-parser 3.0.0 (Copyright (c) 2019 swen128) | `backend/banyan/platforms/vendor/twitter_text/` | MIT, see `LICENSE` in that directory | X's weighted character count. Modified: the `pkg_resources` call in `regexp/emoji.py` now uses `importlib.resources`, and package imports are relative. Its emoji list (`regexp/emoji-test.txt`) is the 2020 Unicode data |
| twitter-text conformance data (Copyright Twitter, Inc.) | `backend/tests/fixtures/twitter_text_weighted.json` | Apache License 2.0 | The weighted-length sections of `conformance/validate.yml`, unmodified, used only in tests |
| Electron (Copyright (c) Electron contributors, Copyright (c) 2013-2020 GitHub Inc.) | the desktop installers | MIT; Chromium's and its dependencies' licences ship in each installer as `LICENSES.chromium.html` | The shell's runtime, unmodified |
| electron-updater and the npm packages it uses | bundled into `dist/main.js` of the desktop app | MIT or ISC; each text is in `dist/THIRD_PARTY_LICENSES.txt` inside the app, written by `desktop/scripts/bundle.mjs` | Unmodified, bundled by esbuild |
| CPython 3.12 | the desktop sidecar (`resources/sidecar/`) | Python Software Foundation License | The interpreter frozen by PyInstaller |
| PyInstaller bootloader | the desktop sidecar | GPL-2.0 with the bootloader exception | The exception allows shipping the frozen program under its own licence |
| The backend's Python dependencies (`backend/uv.lock`) | the desktop sidecar, as in the Docker image | Each its own: MIT, BSD, Apache-2.0, PSF, HPND (Pillow), Unlicense (email-validator) | Unmodified. psycopg (LGPL-3.0) is left out of the sidecar: desktop mode always uses SQLite |

Platform names and trademarks belong to their owners; Banyan is not affiliated with any platform.
If code from MultiPost's open-source repositories is ever reused (docs/05 §5.2), it is listed here
with its license.
