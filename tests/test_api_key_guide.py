"""Unit tests for BYO API key setup guides and CSS helpers."""

import unittest
import api_key_guide
from job_api_clients import AGGREGATOR_PROVIDERS


class TestApiKeyGuide(unittest.TestCase):
    """Verifies guide resolution, HTML escaping, and circular '?' CSS."""

    # Verifies provider label resolution returns JSearch and Adzuna guides.
    def test_get_api_key_guide_for_all_providers(self):
        """Resolves official UI labels and falls back to JSearch safely."""
        jsearch_guide = api_key_guide.get_api_key_guide(
            AGGREGATOR_PROVIDERS[0]
        )
        self.assertIn("JSearch", jsearch_guide["title"])
        self.assertTrue(
            jsearch_guide["link_url"].startswith("https://rapidapi.com/")
        )
        self.assertGreaterEqual(len(jsearch_guide["steps"]), 3)

        adzuna_guide = api_key_guide.get_api_key_guide(
            AGGREGATOR_PROVIDERS[1]
        )
        self.assertIn("Adzuna", adzuna_guide["title"])
        self.assertTrue(
            adzuna_guide["link_url"].startswith(
                "https://developer.adzuna.com/"
            )
        )
        self.assertGreaterEqual(len(adzuna_guide["steps"]), 3)

        fallback_guide = api_key_guide.get_api_key_guide("unknown-provider")
        self.assertEqual(fallback_guide, jsearch_guide)

    # Verifies HTML escaping, safe target links, and privacy note output.
    def test_render_api_guide_html_escapes_content(self):
        """Escapes unsafe HTML chars while rendering links and steps."""
        custom_guide = {
            "title": "Test <script>alert(1)</script>",
            "summary": "Summary & details",
            "link_label": "Open <Portal>",
            "link_url": "https://example.com/keys?a=1&b=2",
            "steps": ("Step <b>one</b>",),
        }
        rendered = api_key_guide.render_api_guide_html(custom_guide)
        self.assertNotIn("<script>", rendered)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", rendered)
        self.assertIn("Summary &amp; details", rendered)
        self.assertIn("Step &lt;b&gt;one&lt;/b&gt;", rendered)
        self.assertIn('target="_blank"', rendered)
        self.assertIn('rel="noopener noreferrer"', rendered)
        self.assertIn("volatile session memory only", rendered)

    # Verifies circular blue '?' styling and open-state outline ring.
    def test_build_api_guide_css_toggles_active_outline(self):
        """Applies Fluent brand blue and toggles active outline on open."""
        closed_css = api_key_guide.build_api_guide_css(is_open=False)
        self.assertIn(".st-key-byo_api_help_btn button", closed_css)
        self.assertIn("border-radius: 50%", closed_css)
        self.assertIn(api_key_guide.BRAND_BLUE, closed_css)
        self.assertNotIn("outline: 2px solid", closed_css)

        open_css = api_key_guide.build_api_guide_css(is_open=True)
        self.assertIn("outline: 2px solid", open_css)


if __name__ == "__main__":
    unittest.main()
