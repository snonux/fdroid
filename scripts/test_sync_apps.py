"""Tests for sync_apps.py; run with: python3 -B -m unittest discover -s scripts"""

import contextlib
import io
import json
import tempfile
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

import sync_apps

APPS_YML = r"""
keep_releases: 2
apps:
  - {id: demo, github: o/demo, assets: '^demo\.apk$', fastlane: fastlane}
"""


def release(tag, prerelease=False):
    asset = {"name": "demo.apk", "size": 3, "url": f"{sync_apps.API}/assets/{tag}"}
    return {"tag_name": tag, "draft": False, "prerelease": prerelease,
            "assets": [asset]}


BETAS = [release(f"v3-beta{n}", prerelease=True) for n in range(30)]


def fake_urlopen(pages):
    """Serve `pages` like GitHub's releases API; an int stands for an HTTP error."""

    def urlopen(req):
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(req.full_url).query)
        number = int(query.get("page", ["1"])[0])
        page = pages[number - 1]
        if isinstance(page, int):
            error = urllib.error.HTTPError(req.full_url, page, "", {}, io.BytesIO())
            error.close()  # Only its status is read; left open it would warn.
            raise error
        resp = io.BytesIO(json.dumps(page).encode())
        links = [f'<{sync_apps.API}/repositories/1/releases?per_page=30&page={n}>; '
                 f'rel="{rel}"'
                 for rel, n in (("prev", number - 1), ("next", number + 1))
                 if 1 <= n <= len(pages)]
        resp.headers = {"Link": ", ".join(links)} if links else {}
        return resp

    return urlopen


class ReleasePaginationTest(unittest.TestCase):

    def sync(self, pages, published):
        """Run main() over `pages` with the APKs of the `published` tags in place.

        Returns the APKs left afterwards and the tags metadata was taken from.
        """
        with tempfile.TemporaryDirectory() as tmp:
            root, repo = Path(tmp), Path(tmp, "repo")
            repo.mkdir()
            (root / "apps.yml").write_text(APPS_YML)
            for tag in published:
                (repo / f"demo_{tag}_demo.apk").write_text("apk")
            with (mock.patch.multiple(sync_apps, ROOT=root, REPO_DIR=repo,
                                      METADATA_DIR=root / "metadata"),
                  mock.patch.object(sync_apps, "sync_fastlane") as sync_fastlane,
                  mock.patch("urllib.request.urlopen", fake_urlopen(pages)),
                  contextlib.redirect_stdout(io.StringIO())):
                sync_apps.main()
            return (sorted(apk.name for apk in repo.iterdir()),
                    [call.args[1] for call in sync_fastlane.call_args_list])

    def test_stable_release_behind_a_page_of_prereleases_is_kept(self):
        self.assertEqual(self.sync([BETAS, [release("v1")]], published=["v1"]),
                         (["demo_v1_demo.apk"], ["v1"]))

    def test_keep_is_filled_from_later_pages_but_not_exceeded(self):
        # Page 3 fails if requested: with v2 and v1 found there is no need to.
        pages = [[release("v2")], [release("v1"), release("v0")], 500]
        self.assertEqual(self.sync(pages, published=["v0", "v1", "v2"]),
                         (["demo_v1_demo.apk", "demo_v2_demo.apk"], ["v2"]))

    def test_release_repeated_on_the_next_page_counts_once(self):
        # A release published between the two requests pushes v2 onto page 2.
        pages = [[release("v2")], [release("v2"), release("v1")]]
        self.assertEqual(self.sync(pages, published=["v1", "v2"]),
                         (["demo_v1_demo.apk", "demo_v2_demo.apk"], ["v2"]))

    def test_nothing_is_pruned_when_a_later_page_fails(self):
        self.assertEqual(self.sync([[release("v2")], 502], published=["v1", "v2"]),
                         (["demo_v1_demo.apk", "demo_v2_demo.apk"], []))

    def test_apk_is_pruned_when_no_page_has_its_release(self):
        self.assertEqual(self.sync([BETAS, BETAS[:1]], published=["v1"]), ([], []))


if __name__ == "__main__":
    unittest.main()
