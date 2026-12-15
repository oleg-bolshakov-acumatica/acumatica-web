import unittest

from acumatica_contract import OperationError, validate_arguments
from acumatica_proxy.sites import base_for, help_url, metadata, parse_url, screen_id


class SiteContractTests(unittest.TestCase):
    def test_window_route_and_inquiry_identity(self):
        base = "https://example.test/Training/"
        self.assertEqual(base_for(base + "(W(4))/Main?ScreenId=PM3010PL"), base)
        self.assertEqual(screen_id("pm3010pl"), "PM3010PL")

    def test_help_navigation_keeps_only_document_parameters(self):
        base = "https://example.test/Training/"
        self.assertEqual(help_url(base + "Wiki/ShowWiki.aspx?pageID=guide&token=secret#Billing", base),
                         base + "Wiki/ShowWiki.aspx?pageID=guide#Billing")
        self.assertEqual(help_url(base + "(W(4))/Help?PageID=guide", base),
                         base + "(W(4))/Help?PageID=guide")
        route = "(W(4))/Main?ScreenID=ShowWiki&pageid=guide"
        self.assertEqual(help_url(base + route + "&token=secret", base), base + route)
        self.assertIsNone(help_url(base + route + "&screenId=PM301000", base))
        self.assertIsNone(help_url(base + route + "&PageId=another", base))
        self.assertIsNone(help_url(base + "Main?ScreenID=PM301000&pageid=guide", base))
        self.assertIsNone(help_url("https://example.test/Other/" + route, base))
        self.assertIsNone(help_url("https://example.test/Other/Wiki/ShowWiki.aspx?pageID=guide", base))
        self.assertIsNone(help_url("https://beacon.acumatica.com.other.test/guide", base))

    def test_login_base_preserves_port_and_ignores_return_url(self):
        host = "http://bel-hyp-qa-065.int.adds.acumatica.com:30257"
        path = "/Frames/Login.aspx?ReturnUrl=%2f"
        self.assertEqual(base_for(host + path), host + "/")
        self.assertEqual(base_for(host + "/Demo" + path), host + "/Demo/")
        self.assertEqual(base_for(host + "/Demo" + path + "%2fother.example"), host + "/Demo/")

    def test_configured_instance_scope(self):
        configured = ("https://example.test/Training/",)
        self.assertEqual(base_for("https://example.test/Training/", configured), configured[0])
        self.assertIsNone(base_for("https://example.test/TrainingElsewhere/", configured))
        for value in ("file:///tmp/test", "http://user:pass@example.test", "https://example.test:0"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_url(value)

    def test_version_fields_are_independent(self):
        response = metadata({"version": {"acumaticaBuildVersion": "25.201.0050",
                                         "databaseVersion": "25.201.0042"}})
        self.assertEqual(response["application_build"]["value"], "25.201.0050")
        self.assertEqual(response["database_version"]["value"], "25.201.0042")
        fallback = metadata({"reason": "entity_http_403"}, "25.201.0050")
        self.assertEqual(fallback["application_build"]["source"], "about")
        self.assertIsNone(fallback["database_version"]["value"])
        self.assertEqual(fallback["database_version"]["unknown_reason"], "entity_http_403")

    def test_shared_contract_applies_defaults_and_rejects_bad_types(self):
        self.assertEqual(validate_arguments("get_site_info", {"tab_id": "id"}),
                         {"tab_id": "id", "refresh": False})
        with self.assertRaises(OperationError):
            validate_arguments("get_site_info", {"tab_id": "id", "refresh": 1})
