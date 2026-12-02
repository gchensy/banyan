"""Platforms as data: the capability registry and the validation rules (docs/02 §4, docs/05 §3).

``vendor/twitter_text`` is a vendored copy of the MIT-licensed twitter-text-parser 3.0.0 (X's
weighted character count), with its ``pkg_resources`` call replaced by ``importlib.resources``.
It passes the official twitter-text conformance cases; see THIRD_PARTY_NOTICES.md. Its emoji list
(``regexp/emoji-test.txt``) dates from 2020: emoji added to Unicode since then are not recognised
as one emoji and are weighted per code point, so counts for them run slightly high. Refreshing
that data file from unicode.org needs no code change.
"""
