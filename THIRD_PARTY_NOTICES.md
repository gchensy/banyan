# Third-party notices

Banyan is MIT-licensed (see `LICENSE`). It includes, or is tested against, the following
third-party material. Each keeps its own license.

| Component | Where | License | Notes |
| --- | --- | --- | --- |
| BoardUI | `web/components/{base,application,foundations}/` | MIT, see `web/components/BOARDUI-LICENSE` | UI components copied as source |
| twitter-text-parser 3.0.0 (Copyright (c) 2019 swen128) | `backend/banyan/platforms/vendor/twitter_text/` | MIT, see `LICENSE` in that directory | X's weighted character count. Modified: the `pkg_resources` call in `regexp/emoji.py` now uses `importlib.resources`, and package imports are relative. Its emoji list (`regexp/emoji-test.txt`) is the 2020 Unicode data |
| twitter-text conformance data (Copyright Twitter, Inc.) | `backend/tests/fixtures/twitter_text_weighted.json` | Apache License 2.0 | The weighted-length sections of `conformance/validate.yml`, unmodified, used only in tests |

Platform names and trademarks belong to their owners; Banyan is not affiliated with any platform.
If code from MultiPost's open-source repositories is ever reused (docs/05 §5.2), it is listed here
with its license.
