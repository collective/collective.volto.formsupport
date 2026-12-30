from collective.volto.formsupport.interfaces import IPostAdapter
from collective.volto.formsupport.testing import (
    VOLTO_FORMSUPPORT_API_FUNCTIONAL_TESTING,
)
from email.parser import Parser
from plone import api
from plone.app.testing import setRoles
from plone.app.testing import SITE_OWNER_NAME
from plone.app.testing import SITE_OWNER_PASSWORD
from plone.app.testing import TEST_USER_ID
from plone.registry.interfaces import IRegistry
from plone.restapi.testing import RelativeSession
from Products.MailHost.interfaces import IMailHost
from zope.component import getMultiAdapter
from zope.component import getUtility

import re
import transaction
import unittest


class TestCheckboxFields(unittest.TestCase):
    layer = VOLTO_FORMSUPPORT_API_FUNCTIONAL_TESTING

    def setUp(self):
        self.app = self.layer["app"]
        self.portal = self.layer["portal"]
        self.request = self.layer["request"]
        self.portal_url = self.portal.absolute_url()
        setRoles(self.portal, TEST_USER_ID, ["Manager"])

        self.mailhost = getUtility(IMailHost)

        registry = getUtility(IRegistry)
        registry["plone.email_from_address"] = "site_addr@plone.com"
        registry["plone.email_from_name"] = "Plone test site"

        self.api_session = RelativeSession(self.portal_url)
        self.api_session.headers.update({"Accept": "application/json"})
        self.api_session.auth = (SITE_OWNER_NAME, SITE_OWNER_PASSWORD)

        self.document = api.content.create(
            type="Document",
            title="Example context",
            container=self.portal,
        )
        self.document.blocks = {
            "text-id": {"@type": "text"},
            "form-id": {"@type": "form"},
        }
        self.document_url = self.document.absolute_url()

        transaction.commit()

    def tearDown(self):
        self.api_session.close()

        # set default block
        self.document.blocks = {
            "text-id": {"@type": "text"},
            "form-id": {"@type": "form"},
        }

        transaction.commit()

    def submit_form(self, data):
        url = f"{self.document_url}/@submit-form"
        response = self.api_session.post(
            url,
            json=data,
        )
        transaction.commit()
        return response

    def test_format_fields_translate_checkbox_true(self):
        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "send": ["recipient"],
                "subblocks": [
                    {
                        "field_id": "privacy",
                        "field_type": "checkbox",
                    },
                ],
            },
        }
        self.request["BODY"] = (
            b'{"data": [{"field_id": "privacy", "value": true}], "block_id": "form-id"}'
        )
        adapter = getMultiAdapter((self.document, self.request), IPostAdapter)

        assert adapter.format_fields()[0]["value"] == "Yes"

    def test_format_fields_translate_checkbox_false(self):
        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "send": ["recipient"],
                "subblocks": [
                    {
                        "field_id": "privacy",
                        "field_type": "checkbox",
                    },
                ],
            },
        }
        self.request["BODY"] = (
            b'{"data": [{"field_id": "privacy", "value": false}], "block_id": "form-id"}'
        )
        adapter = getMultiAdapter((self.document, self.request), IPostAdapter)

        assert adapter.format_fields()[0]["value"] == "No"

    def test_send_checkbox_true(self):
        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "default_subject": "Newsletter: ${newsletter_123}",
                "send": ["recipient"],
                "subblocks": [
                    {
                        "field_id": "123",
                        "field_type": "checkbox",
                    },
                ],
            },
        }
        transaction.commit()

        response = self.submit_form(
            data={
                "from": "john@doe.com",
                "data": [
                    {"field_id": "123", "label": "Newsletter", "value": True},
                ],
                "block_id": "form-id",
            },
        )
        transaction.commit()
        assert response.status_code == 200
        msg = self.mailhost.messages[0]
        if isinstance(msg, bytes) and bytes is not str:
            # Python 3 with Products.MailHost 4.10+
            msg = msg.decode("utf-8")
        msg = re.sub(r"\s+", " ", msg)
        assert "Subject: Newsletter: Yes" in msg
        assert "<strong>Newsletter:</strong> Yes" in msg

    def test_send_checkbox_false(self):
        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "default_subject": "Newsletter: ${newsletter_123}",
                "send": ["recipient"],
                "subblocks": [
                    {
                        "field_id": "123",
                        "field_type": "checkbox",
                    },
                ],
            },
        }
        transaction.commit()

        response = self.submit_form(
            data={
                "from": "john@doe.com",
                "data": [
                    {"field_id": "123", "label": "Newsletter", "value": False},
                ],
                "block_id": "form-id",
            },
        )
        transaction.commit()
        assert response.status_code == 200
        msg = self.mailhost.messages[0]
        if isinstance(msg, bytes) and bytes is not str:
            # Python 3 with Products.MailHost 4.10+
            msg = msg.decode("utf-8")
        msg = re.sub(r"\s+", " ", msg)
        assert "Subject: Newsletter: No" in msg
        assert "<strong>Newsletter:</strong> No" in msg

    def test_send_checkbox_translated_in_site_language(self):
        registry = getUtility(IRegistry)
        registry["plone.available_languages"] = ["it"]
        registry["plone.default_language"] = "it"
        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "default_subject": "Newsletter: ${newsletter_123}",
                "send": ["recipient"],
                "subblocks": [
                    {
                        "field_id": "123",
                        "field_type": "checkbox",
                    },
                ],
            },
        }
        transaction.commit()

        response = self.submit_form(
            data={
                "from": "john@doe.com",
                "data": [
                    {"field_id": "123", "label": "Newsletter", "value": True},
                ],
                "block_id": "form-id",
            },
        )
        transaction.commit()
        assert response.status_code == 200
        msg = self.mailhost.messages[0]
        if isinstance(msg, bytes) and bytes is not str:
            # Python 3 with Products.MailHost 4.10+
            msg = msg.decode("utf-8")

        # 1st index is the html part
        body = Parser().parsestr(msg).get_payload()[1].get_payload(decode=True)
        body = re.sub(r"\s+", " ", body.decode("utf-8"))
        # non-ascii chars are encoded in mail headers
        assert "Subject: Newsletter: =?utf-8?q?S=C3=AC?=" in msg
        assert "<strong>Newsletter:</strong> Sì" in body

    def test_send_empty_date(self):
        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "send": ["recipient"],
                "subblocks": [
                    {
                        "field_id": "date_field_empty",
                        "field_type": "date",
                    },
                    {
                        "field_id": "date_field_null",
                        "field_type": "date",
                    },
                ],
            },
        }
        transaction.commit()

        response = self.submit_form(
            data={
                "from": "john@doe.com",
                "data": [
                    {
                        "field_id": "date_field_empty",
                        "label": "Empty date",
                        "value": "",
                    },
                    {
                        "field_id": "date_field_null",
                        "label": "Null date",
                        "value": None,
                    },
                ],
                "subject": "test subject",
                "block_id": "form-id",
            },
        )
        transaction.commit()
        assert response.status_code == 200
        msg = self.mailhost.messages[0]
        if isinstance(msg, bytes) and bytes is not str:
            # Python 3 with Products.MailHost 4.10+
            msg = msg.decode("utf-8")

        # 1st index is the html part
        body = Parser().parsestr(msg).get_payload()[1].get_payload(decode=True)
        body = re.sub(r"\s+", " ", body.decode("utf-8"))
        assert "Subject: test subject" in msg
        assert "<strong>Empty date:</strong> </p>" in body
        assert "<strong>Null date:</strong> </p>" in body

    def test_store_checkbox_as_boolean(self):
        """checkboxes are translated only in the email, not in stored data"""
        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "store": True,
                "send": ["recipient"],
                "subblocks": [
                    {
                        "field_id": "newsletter",
                        "label": "Newsletter",
                        "field_type": "checkbox",
                    },
                    {
                        "field_id": "privacy",
                        "label": "Privacy",
                        "field_type": "checkbox",
                    },
                ],
            },
        }
        transaction.commit()

        response = self.submit_form(
            data={
                "from": "john@doe.com",
                "data": [
                    {"field_id": "newsletter", "label": "Newsletter", "value": False},
                    {"field_id": "privacy", "label": "Privacy", "value": True},
                ],
                "subject": "test subject",
                "block_id": "form-id",
            },
        )
        transaction.commit()
        assert response.status_code == 200
        assert len(self.mailhost.messages) == 1

        response = self.api_session.get(f"{self.document_url}/@form-data")
        data = response.json()
        assert len(data["items"]) == 1
        assert data["items"][0]["newsletter"] == {
            "label": "Newsletter",
            "value": False,
            "field_type": "checkbox",
        }
        assert data["items"][0]["privacy"] == {
            "label": "Privacy",
            "value": True,
            "field_type": "checkbox",
        }
