from collective.volto.formsupport.testing import (  # noqa: E501,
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
from zope.component import getUtility

import base64
import os
import re
import transaction
import unittest
import xml.etree.ElementTree as ET


def _get_text_from_message(msg):
    parsed_msgs = Parser().parsestr(msg)
    email_message = parsed_msgs.get_payload()[0]

    if not email_message.is_multipart():
        return re.sub(r"\s+", " ", email_message.get_payload())

    text_message = next(
        message
        for message in email_message.get_payload()
        if message.get_content_subtype() == "plain"
    )
    return re.sub(r"\s+", " ", text_message.get_payload())


class TestMailSend(unittest.TestCase):
    layer = VOLTO_FORMSUPPORT_API_FUNCTIONAL_TESTING

    def setUp(self):
        self.app = self.layer["app"]
        self.portal = self.layer["portal"]
        self.portal_url = self.portal.absolute_url()
        setRoles(self.portal, TEST_USER_ID, ["Manager"])

        self.mailhost = getUtility(IMailHost)

        registry = getUtility(IRegistry)
        registry["plone.email_from_address"] = "site_addr@plone.com"
        registry["plone.email_from_name"] = "Plone test site"

        self.api_session = RelativeSession(self.portal_url)
        self.api_session.headers.update({"Accept": "application/json"})
        self.api_session.auth = (SITE_OWNER_NAME, SITE_OWNER_PASSWORD)
        self.anon_api_session = RelativeSession(self.portal_url)
        self.anon_api_session.headers.update({"Accept": "application/json"})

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
        self.anon_api_session.close()

        # set default block
        self.document.blocks = {
            "text-id": {"@type": "text"},
            "form-id": {"@type": "form"},
        }

        os.environ["FORM_ATTACHMENTS_LIMIT"] = ""

        transaction.commit()

    def submit_form(self, data):
        url = f"{self.document_url}/@submit-form"
        response = self.api_session.post(
            url,
            json=data,
        )
        transaction.commit()
        return response

    def test_email_not_send_if_block_id_is_not_given(self):
        response = self.submit_form(
            data={"from": "john@doe.com", "message": "Just want to say hi."},
        )
        transaction.commit()

        res = response.json()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(res["message"], "Missing block_id")

    def test_email_not_send_if_block_id_is_incorrect_or_not_present(self):
        response = self.submit_form(
            data={
                "from": "john@doe.com",
                "message": "Just want to say hi.",
                "block_id": "unknown",
            },
        )
        transaction.commit()

        res = response.json()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            res["message"],
            'Block with @type "form" and id "unknown" not found in this context: {}'.format(  # noqa
                self.document_url
            ),
        )

        response = self.submit_form(
            data={
                "from": "john@doe.com",
                "message": "Just want to say hi.",
                "block_id": "text-id",
            },
        )
        transaction.commit()

        res = response.json()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            res["message"],
            'Block with @type "form" and id "text-id" not found in this context: {}'.format(  # noqa
                self.document_url
            ),
        )

    def test_email_not_send_if_no_action_set(self):
        response = self.submit_form(
            data={"from": "john@doe.com", "block_id": "form-id"},
        )
        transaction.commit()
        res = response.json()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            res["message"],
            'You need to set at least one form action between "send" and "store".',  # noqa
        )

    def test_email_not_send_if_block_id_is_correct_but_form_data_missing(self):
        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "send": ["recipient"],
            },
        }
        transaction.commit()

        response = self.submit_form(
            data={
                "from": "john@doe.com",
                "subject": "test subject",
                "block_id": "form-id",
            },
        )
        transaction.commit()
        res = response.json()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            res["message"],
            "Empty form data.",
        )

    def test_email_not_send_if_block_id_is_correct_but_required_fields_missing(self):
        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "send": ["recipient"],
                "subblocks": [
                    {
                        "field_id": "xxx",
                        "field_type": "text",
                    },
                ],
            },
        }
        transaction.commit()

        response = self.submit_form(
            data={
                "from": "john@doe.com",
                "block_id": "form-id",
                "data": [{"field_id": "xxx", "label": "foo", "value": "bar"}],
            },
        )
        transaction.commit()
        res = response.json()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            res["message"],
            "Missing required field: subject or from.",
        )

    def test_email_not_send_if_all_fields_are_not_in_form_schema(self):
        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "send": ["recipient"],
            },
        }
        transaction.commit()

        response = self.submit_form(
            data={
                "from": "john@doe.com",
                "block_id": "form-id",
                "data": [{"label": "foo", "value": "bar"}],
            },
        )
        transaction.commit()
        res = response.json()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(res["message"], "Empty form data.")

    def test_email_sent_with_only_fields_from_schema(self):
        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "send": ["recipient"],
                "subblocks": [
                    {
                        "field_id": "xxx",
                        "field_type": "text",
                    },
                ],
            },
        }
        transaction.commit()

        response = self.submit_form(
            data={
                "from": "john@doe.com",
                "block_id": "form-id",
                "subject": "test subject",
                "data": [
                    {"label": "foo", "value": "foo", "field_id": "xxx"},
                    {"label": "bar", "value": "bar", "field_id": "yyy"},
                ],
            },
        )
        transaction.commit()
        res = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            res, {"data": [{"field_id": "xxx", "label": "foo", "value": "foo"}]}
        )

        msg = self.mailhost.messages[0]
        if isinstance(msg, bytes) and bytes is not str:
            # Python 3 with Products.MailHost 4.10+
            msg = msg.decode("utf-8")
        msg = re.sub(r"\s+", " ", msg)
        self.assertIn("Subject: test subject", msg)
        self.assertIn("From: john@doe.com", msg)
        self.assertIn("To: site_addr@plone.com", msg)
        self.assertIn("Reply-To: john@doe.com", msg)
        self.assertIn("<strong>foo:</strong> foo", msg)
        self.assertNotIn("<strong>bar:</strong> bar", msg)

    def test_email_sent_with_site_recipient(self):
        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "send": ["recipient"],
                "subblocks": [
                    {
                        "field_id": "message",
                        "field_type": "text",
                    },
                    {
                        "field_id": "name",
                        "field_type": "text",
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
                        "field_id": "message",
                        "label": "Message",
                        "value": "just want to say hi",
                    },
                    {"field_id": "name", "label": "Name", "value": "John"},
                ],
                "subject": "test subject",
                "block_id": "form-id",
            },
        )
        transaction.commit()
        self.assertEqual(response.status_code, 200)
        msg = self.mailhost.messages[0]
        if isinstance(msg, bytes) and bytes is not str:
            # Python 3 with Products.MailHost 4.10+
            msg = msg.decode("utf-8")
        msg = re.sub(r"\s+", " ", msg)
        self.assertIn("Subject: test subject", msg)
        self.assertIn("From: john@doe.com", msg)
        self.assertIn("To: site_addr@plone.com", msg)
        self.assertIn("Reply-To: john@doe.com", msg)
        self.assertIn("<strong>Message:</strong> just want to say hi", msg)
        self.assertIn("<strong>Name:</strong> John", msg)

    def test_email_sent_with_forwarded_headers(self):
        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "send": True,
                "httpHeaders": [],
                "subblocks": [
                    {
                        "field_id": "message",
                        "field_type": "text",
                    },
                    {
                        "field_id": "name",
                        "field_type": "text",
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
                        "field_id": "message",
                        "label": "Message",
                        "value": "just want to say hi",
                    },
                    {"field_id": "name", "label": "Name", "value": "John"},
                ],
                "subject": "test subject",
                "block_id": "form-id",
            },
        )
        transaction.commit()
        self.assertEqual(response.status_code, 200)
        msg = self.mailhost.messages[0]
        if isinstance(msg, bytes) and bytes is not str:
            # Python 3 with Products.MailHost 4.10+
            msg = msg.decode("utf-8")
        msg = re.sub(r"\s+", " ", msg)
        self.assertIn("Subject: test subject", msg)
        self.assertIn("From: john@doe.com", msg)
        self.assertIn("To: site_addr@plone.com", msg)
        self.assertIn("Reply-To: john@doe.com", msg)
        self.assertIn("<strong>Message:</strong> just want to say hi", msg)
        self.assertIn("<strong>Name:</strong> John", msg)
        self.assertNotIn("REMOTE_ADDR", msg)

        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "send": True,
                "httpHeaders": [
                    "REMOTE_ADDR",
                    "PATH_INFO",
                ],
                "subblocks": [
                    {
                        "field_id": "message",
                        "field_type": "text",
                    },
                    {
                        "field_id": "name",
                        "field_type": "text",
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
                        "field_id": "message",
                        "label": "Message",
                        "value": "just want to say hi",
                    },
                    {"field_id": "name", "label": "Name", "value": "John"},
                ],
                "subject": "test subject",
                "block_id": "form-id",
            },
        )
        transaction.commit()
        self.assertEqual(response.status_code, 200)

        msg = self.mailhost.messages[1]
        if isinstance(msg, bytes) and bytes is not str:
            # Python 3 with Products.MailHost 4.10+
            msg = msg.decode("utf-8")
        msg = re.sub(r"\s+", " ", msg)
        self.assertIn("Subject: test subject", msg)
        self.assertIn("From: john@doe.com", msg)
        self.assertIn("To: site_addr@plone.com", msg)
        self.assertIn("Reply-To: john@doe.com", msg)
        self.assertIn("<strong>Message:</strong> just want to say hi", msg)
        self.assertIn("<strong>Name:</strong> John", msg)
        self.assertIn("REMOTE_ADDR", msg)
        self.assertIn("PATH_INFO", msg)

    def test_email_sent_ignore_passed_recipient(self):
        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "send": ["recipient"],
                "subblocks": [
                    {
                        "field_id": "message",
                        "field_type": "text",
                    },
                    {
                        "field_id": "name",
                        "field_type": "text",
                    },
                ],
            },
        }
        transaction.commit()

        response = self.submit_form(
            data={
                "from": "john@doe.com",
                "to": "to@spam.com",
                "data": [
                    {
                        "field_id": "message",
                        "label": "Message",
                        "value": "just want to say hi",
                    },
                    {"field_id": "name", "label": "Name", "value": "John"},
                ],
                "subject": "test subject",
                "block_id": "form-id",
            },
        )
        transaction.commit()
        self.assertEqual(response.status_code, 200)
        msg = self.mailhost.messages[0]
        if isinstance(msg, bytes) and bytes is not str:
            # Python 3 with Products.MailHost 4.10+
            msg = msg.decode("utf-8")
        msg = re.sub(r"\s+", " ", msg)
        self.assertIn("Subject: test subject", msg)
        self.assertIn("From: john@doe.com", msg)
        self.assertIn("To: site_addr@plone.com", msg)
        self.assertIn("Reply-To: john@doe.com", msg)
        self.assertIn("<strong>Message:</strong> just want to say hi", msg)
        self.assertIn("<strong>Name:</strong> John", msg)

    def test_email_sent_with_block_recipient_if_set(self):
        self.document.blocks = {
            "text-id": {"@type": "text"},
            "form-id": {
                "@type": "form",
                "default_to": "to@block.com",
                "send": ["recipient"],
                "subblocks": [
                    {
                        "field_id": "message",
                        "field_type": "text",
                    },
                    {
                        "field_id": "name",
                        "field_type": "text",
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
                        "field_id": "message",
                        "label": "Message",
                        "value": "just want to say hi",
                    },
                    {"field_id": "name", "label": "Name", "value": "John"},
                ],
                "subject": "test subject",
                "block_id": "form-id",
            },
        )
        transaction.commit()
        self.assertEqual(response.status_code, 200)
        msg = self.mailhost.messages[0]
        if isinstance(msg, bytes) and bytes is not str:
            # Python 3 with Products.MailHost 4.10+
            msg = msg.decode("utf-8")
        msg = re.sub(r"\s+", " ", msg)
        self.assertIn("Subject: test subject", msg)
        self.assertIn("From: john@doe.com", msg)
        self.assertIn("To: to@block.com", msg)
        self.assertIn("Reply-To: john@doe.com", msg)
        self.assertIn("<strong>Message:</strong> just want to say hi", msg)
        self.assertIn("<strong>Name:</strong> John", msg)

    def test_email_sent_with_block_subject_if_set_and_not_passed(self):
        self.document.blocks = {
            "text-id": {"@type": "text"},
            "form-id": {
                "@type": "form",
                "default_subject": "block subject",
                "send": ["recipient"],
                "subblocks": [
                    {
                        "field_id": "message",
                        "field_type": "text",
                    },
                    {
                        "field_id": "name",
                        "field_type": "text",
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
                        "field_id": "message",
                        "label": "Message",
                        "value": "just want to say hi",
                    },
                    {"field_id": "name", "label": "Name", "value": "John"},
                ],
                "block_id": "form-id",
            },
        )
        transaction.commit()

        self.assertEqual(response.status_code, 200)
        msg = self.mailhost.messages[0]
        if isinstance(msg, bytes) and bytes is not str:
            # Python 3 with Products.MailHost 4.10+
            msg = msg.decode("utf-8")
        msg = re.sub(r"\s+", " ", msg)
        self.assertIn("Subject: block subject", msg)
        self.assertIn("From: john@doe.com", msg)
        self.assertIn("To: site_addr@plone.com", msg)
        self.assertIn("Reply-To: john@doe.com", msg)
        self.assertIn("<strong>Message:</strong> just want to say hi", msg)
        self.assertIn("<strong>Name:</strong> John", msg)

    def test_email_with_use_as_reply_to(self):
        self.document.blocks = {
            "text-id": {"@type": "text"},
            "form-id": {
                "@type": "form",
                "default_subject": "block subject",
                "default_from": "john@doe.com",
                "send": ["recipient"],
                "subblocks": [
                    {
                        "field_id": "contact",
                        "field_type": "from",
                        "use_as_reply_to": True,
                    },
                    {
                        "field_id": "message",
                        "field_type": "text",
                    },
                    {
                        "field_id": "name",
                        "field_type": "text",
                    },
                ],
            },
        }
        transaction.commit()

        response = self.submit_form(
            data={
                "data": [
                    {
                        "field_id": "message",
                        "label": "Message",
                        "value": "just want to say hi",
                    },
                    {"field_id": "name", "label": "Name", "value": "Smith"},
                    {"field_id": "contact", "label": "Email", "value": "smith@doe.com"},
                ],
                "block_id": "form-id",
            },
        )
        transaction.commit()

        self.assertEqual(response.status_code, 200)
        msg = self.mailhost.messages[0]
        if isinstance(msg, bytes) and bytes is not str:
            # Python 3 with Products.MailHost 4.10+
            msg = msg.decode("utf-8")
        msg = re.sub(r"\s+", " ", msg)
        self.assertIn("Subject: block subject", msg)
        self.assertIn("From: john@doe.com", msg)
        self.assertIn("To: site_addr@plone.com", msg)
        self.assertIn("Reply-To: smith@doe.com", msg)
        self.assertIn("<strong>Message:</strong> just want to say hi", msg)
        self.assertIn("<strong>Name:</strong> Smith", msg)

    def test_email_field_used_as_bcc_without_otp(self):
        self.document.blocks = {
            "text-id": {"@type": "text"},
            "form-id": {
                "@type": "form",
                "default_subject": "block subject",
                "default_from": "john@doe.com",
                "send": False,
                "store": True,
                "subblocks": [
                    {
                        "field_id": "contact",
                        "field_type": "from",
                        "use_as_bcc": True,
                    },
                    {
                        "field_id": "message",
                        "field_type": "text",
                    },
                    {
                        "field_id": "name",
                        "field_type": "text",
                    },
                ],
            },
        }
        transaction.commit()

        response = self.submit_form(
            data={
                "data": [
                    {"label": "Message", "value": "just want to say hi"},
                    {"label": "Name", "value": "Smith"},
                    {
                        "field_id": "contact",
                        "label": "Email",
                        "value": "smith@doe.com",
                    },
                ],
                "block_id": "form-id",
            },
        )
        transaction.commit()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self.mailhost.messages), 1)

        bcc_msg = self.mailhost.messages[0]

        if isinstance(bcc_msg, bytes) and bytes is not str:
            bcc_msg = bcc_msg.decode("utf-8")

        self.assertNotIn("To: site_addr@plone.com", bcc_msg)
        self.assertIn("To: smith@doe.com", bcc_msg)

    def test_email_field_used_as_bcc_with_wrong_otp_raise_400(self):
        self.document.blocks = {
            "text-id": {"@type": "text"},
            "form-id": {
                "@type": "form",
                "default_subject": "block subject",
                "default_from": "john@doe.com",
                "send": False,
                "store": True,
                "email_otp_verification": True,
                "subblocks": [
                    {
                        "field_id": "contact",
                        "field_type": "from",
                        "use_as_bcc": True,
                    },
                    {
                        "field_id": "message",
                        "field_type": "text",
                    },
                    {
                        "field_id": "name",
                        "field_type": "text",
                    },
                ],
            },
        }
        transaction.commit()
        response = self.submit_form(
            data={
                "data": [
                    {"label": "Message", "value": "just want to say hi"},
                    {"label": "Name", "value": "Smith"},
                    {
                        "field_id": "contact",
                        "label": "Email",
                        "value": "smith@doe.com",
                        "otp": None,
                    },
                ],
                "block_id": "form-id",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["message"], "Missing OTP value. Unable to submit the form."
        )

    def test_email_field_used_as_bcc_without_otp_but_disabled_verification(self):
        self.document.blocks = {
            "text-id": {"@type": "text"},
            "form-id": {
                "@type": "form",
                "default_subject": "block subject",
                "default_from": "john@doe.com",
                "send": False,
                "store": True,
                "email_otp_verification": False,
                "subblocks": [
                    {
                        "field_id": "contact",
                        "field_type": "from",
                        "use_as_bcc": True,
                    },
                    {
                        "field_id": "message",
                        "field_type": "text",
                    },
                    {
                        "field_id": "name",
                        "field_type": "text",
                    },
                ],
            },
        }

        transaction.commit()

        response = self.submit_form(
            data={
                "data": [
                    {"label": "Message", "value": "just want to say hi"},
                    {"label": "Name", "value": "Smith"},
                    {
                        "field_id": "contact",
                        "label": "Email",
                        "value": "smith@doe.com",
                        "otp": 123,
                    },
                ],
                "block_id": "form-id",
            },
        )

        self.assertEqual(response.status_code, 200)

    def test_email_field_used_as_bcc_without_otp_but_enabled_verification_raise_400(
        self,
    ):
        self.document.blocks = {
            "text-id": {"@type": "text"},
            "form-id": {
                "@type": "form",
                "default_subject": "block subject",
                "default_from": "john@doe.com",
                "send": False,
                "store": True,
                "email_otp_verification": True,
                "subblocks": [
                    {
                        "field_id": "contact",
                        "field_type": "from",
                        "use_as_bcc": True,
                    },
                    {
                        "field_id": "message",
                        "field_type": "text",
                    },
                    {
                        "field_id": "name",
                        "field_type": "text",
                    },
                ],
            },
        }

        transaction.commit()

        response = self.submit_form(
            data={
                "data": [
                    {"label": "Message", "value": "just want to say hi"},
                    {"label": "Name", "value": "Smith"},
                    {
                        "field_id": "contact",
                        "label": "Email",
                        "value": "smith@doe.com",
                        "otp": 123,
                    },
                ],
                "block_id": "form-id",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["message"], "smith@doe.com's OTP is wrong")

    def test_send_attachment(self):
        self.document.blocks = {
            "text-id": {"@type": "text"},
            "form-id": {
                "@type": "form",
                "default_subject": "block subject",
                "default_from": "john@doe.com",
                "send": ["recipient"],
                "subblocks": [
                    {
                        "field_id": "test",
                        "field_type": "text",
                    },
                    {
                        "field_id": "message",
                        "field_type": "text",
                    },
                    {
                        "field_id": "name",
                        "field_type": "text",
                    },
                ],
            },
        }
        transaction.commit()

        filename = os.path.join(os.path.dirname(__file__), "file.pdf")
        with open(filename, "rb") as f:
            file_str = f.read()

        response = self.submit_form(
            data={
                "data": [
                    {
                        "field_id": "message",
                        "label": "Message",
                        "value": "just want to say hi",
                    },
                    {"field_id": "name", "label": "Name", "value": "Smith"},
                    {"field_id": "test", "label": "Test", "value": "test text"},
                ],
                "block_id": "form-id",
                "attachments": {"foo": {"data": base64.b64encode(file_str)}},
            },
        )
        transaction.commit()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self.mailhost.messages), 1)

    def test_send_attachment_validate_size(self):
        os.environ["FORM_ATTACHMENTS_LIMIT"] = "1"
        self.document.blocks = {
            "text-id": {"@type": "text"},
            "form-id": {
                "@type": "form",
                "default_subject": "block subject",
                "default_from": "john@doe.com",
                "send": ["recipient"],
                "subblocks": [
                    {
                        "field_id": "test",
                        "field_type": "text",
                    },
                    {
                        "field_id": "message",
                        "field_type": "text",
                    },
                    {
                        "field_id": "name",
                        "field_type": "text",
                    },
                ],
            },
        }
        transaction.commit()

        filename = os.path.join(os.path.dirname(__file__), "file.pdf")
        with open(filename, "rb") as f:
            file_str = f.read()
        # increase file dimension
        file_str = file_str * 100
        response = self.submit_form(
            data={
                "data": [
                    {
                        "field_id": "message",
                        "label": "Message",
                        "value": "just want to say hi",
                    },
                    {"field_id": "name", "label": "Name", "value": "Smith"},
                    {"field_id": "test", "label": "Test", "value": "test text"},
                ],
                "block_id": "form-id",
                "attachments": {"foo": {"data": base64.b64encode(file_str)}},
            },
        )
        transaction.commit()
        self.assertEqual(response.status_code, 400)
        self.assertIn(
            "Attachments too big. You uploaded 7.1 MB, but limit is 1 MB",
            response.json()["message"],
        )
        self.assertEqual(len(self.mailhost.messages), 0)

    def test_send_only_acknowledgement(self):
        self.document.blocks = {
            "text-id": {"@type": "text"},
            "form-id": {
                "@type": "form",
                "default_subject": "block subject",
                "default_from": "john@doe.com",
                "send": ["acknowledgement"],
                "acknowledgementFields": "contact",
                "acknowledgementMessage": {
                    "data": "<p>This message will be sent to the person filling in the form.</p><p>It is <strong>Rich Text</strong></p>"
                },
                "subblocks": [
                    {
                        "field_id": "contact",
                        "field_type": "from",
                    },
                    {
                        "field_id": "message",
                        "field_type": "text",
                    },
                    {
                        "field_id": "name",
                        "field_type": "text",
                    },
                ],
            },
        }
        transaction.commit()

        response = self.submit_form(
            data={
                "data": [
                    {
                        "field_id": "message",
                        "label": "Message",
                        "value": "just want to say hi",
                    },
                    {"field_id": "name", "label": "Name", "value": "Smith"},
                    {"field_id": "contact", "label": "Email", "value": "smith@doe.com"},
                ],
                "block_id": "form-id",
            },
        )
        transaction.commit()

        self.assertEqual(response.status_code, 200)
        msg = self.mailhost.messages[0]
        if isinstance(msg, bytes) and bytes is not str:
            # Python 3 with Products.MailHost 4.10+
            msg = msg.decode("utf-8")

        parsed_msg = Parser().parsestr(msg)
        self.assertEqual(parsed_msg.get("from"), "john@doe.com")
        self.assertEqual(parsed_msg.get("to"), "smith@doe.com")
        self.assertEqual(parsed_msg.get("subject"), "block subject")
        msg_body = parsed_msg.get_payload()[1].get_payload().replace("=\r\n", "")
        self.assertIn(
            "<p>This message will be sent to the person filling in the form.</p>",
            msg_body,
        )
        self.assertIn("<p>It is <strong>Rich Text</strong></p>", msg_body)

    def test_send_recipient_and_acknowledgement(self):
        self.document.blocks = {
            "text-id": {"@type": "text"},
            "form-id": {
                "@type": "form",
                "default_subject": "block subject",
                "default_from": "john@doe.com",
                "send": ["recipient", "acknowledgement"],
                "acknowledgementFields": "contact",
                "acknowledgementMessage": {
                    "data": "<p>This message will be sent to the person filling in the form.</p><p>It is <strong>Rich Text</strong></p>"
                },
                "subblocks": [
                    {
                        "field_id": "contact",
                        "field_type": "from",
                    },
                    {
                        "field_id": "message",
                        "field_type": "text",
                    },
                    {
                        "field_id": "name",
                        "field_type": "text",
                    },
                ],
            },
        }
        transaction.commit()

        response = self.submit_form(
            data={
                "data": [
                    {
                        "field_id": "message",
                        "label": "Message",
                        "value": "just want to say hi",
                    },
                    {"field_id": "name", "label": "Name", "value": "Smith"},
                    {"field_id": "contact", "label": "Email", "value": "smith@doe.com"},
                ],
                "block_id": "form-id",
            },
        )
        transaction.commit()

        self.assertEqual(response.status_code, 200)

        msg = self.mailhost.messages[0]
        if isinstance(msg, bytes) and bytes is not str:
            # Python 3 with Products.MailHost 4.10+
            msg = msg.decode("utf-8")
        parsed_msg = Parser().parsestr(msg)
        self.assertEqual(parsed_msg.get("from"), "john@doe.com")
        self.assertEqual(parsed_msg.get("to"), "site_addr@plone.com")
        self.assertEqual(parsed_msg.get("subject"), "block subject")

        msg_body = parsed_msg.get_payload()[1].get_payload()
        msg_body = re.sub(r"\s+", " ", msg_body)
        self.assertIn("<strong>Message:</strong> just want to say hi", msg_body)
        self.assertIn("<strong>Name:</strong> Smith", msg_body)

        acknowledgement_message = self.mailhost.messages[1]
        if isinstance(acknowledgement_message, bytes) and bytes is not str:
            # Python 3 with Products.MailHost 4.10+
            acknowledgement_message = acknowledgement_message.decode("utf-8")

        parsed_ack_msg = Parser().parsestr(acknowledgement_message)
        self.assertEqual(parsed_ack_msg.get("from"), "john@doe.com")
        self.assertEqual(parsed_ack_msg.get("to"), "smith@doe.com")
        self.assertEqual(parsed_ack_msg.get("subject"), "block subject")

        ack_msg_body = (
            parsed_ack_msg.get_payload()[1].get_payload().replace("=\r\n", "")
        )
        self.assertIn(
            "<p>This message will be sent to the person filling in the form.</p>",
            ack_msg_body,
        )
        self.assertIn("<p>It is <strong>Rich Text</strong></p>", ack_msg_body)

    def test_email_body_formated_as_table(self):
        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "send": True,
                "email_format": "table",
                "subblocks": [
                    {
                        "field_id": "message",
                        "field_type": "text",
                    },
                    {
                        "field_id": "name",
                        "field_type": "text",
                    },
                ],
            },
        }
        transaction.commit()

        subject = "test subject"
        name = "John"
        message = "just want to say hi"

        response = self.submit_form(
            data={
                "from": "john@doe.com",
                "data": [
                    {"field_id": "message", "label": "Message", "value": message},
                    {"field_id": "name", "label": "Name", "value": name},
                ],
                "subject": subject,
                "block_id": "form-id",
            },
        )
        transaction.commit()
        self.assertEqual(response.status_code, 200)
        msg = self.mailhost.messages[0]
        if isinstance(msg, bytes) and bytes is not str:
            # Python 3 with Products.MailHost 4.10+
            msg = msg.decode("utf-8")
        msg = re.sub(r"\s+", " ", msg).replace(" >", ">")

        self.assertIn(f"Subject: {subject}", msg)
        self.assertIn("From: john@doe.com", msg)
        self.assertIn("To: site_addr@plone.com", msg)
        self.assertIn("Reply-To: john@doe.com", msg)

        self.assertIn("""<table border="1">""", msg)
        self.assertIn("</table>", msg)
        self.assertIn(
            f"<caption>Form submission data for {self.document.title}</caption>", msg
        )
        self.assertIn(
            """<th align="left" role="columnheader" scope="col">Field</th>""",
            msg,
        )
        self.assertIn(
            """<th align="left" role="columnheader" scope="col">Value</th>""",
            msg,
        )

        self.assertIn(
            """<th align="left" role="rowheader" scope="row">Name</th>""",
            msg,
        )

        self.assertIn(f'<td align="left">{name}</td>', msg)
        self.assertIn(
            """<th align="left" role="rowheader" scope="row">""",
            msg,
        )
        self.assertIn(f'<td align="left">{message}</td>', msg)

    def test_email_body_formated_as_list(self):
        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "send": True,
                "email_format": "list",
                "subblocks": [
                    {
                        "field_id": "message",
                        "field_type": "text",
                    },
                    {
                        "field_id": "name",
                        "field_type": "text",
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
                        "field_id": "message",
                        "label": "Message",
                        "value": "just want to say hi",
                    },
                    {"field_id": "name", "label": "Name", "value": "John"},
                ],
                "subject": "test subject",
                "block_id": "form-id",
            },
        )
        transaction.commit()
        self.assertEqual(response.status_code, 200)
        msg = self.mailhost.messages[0]
        if isinstance(msg, bytes) and bytes is not str:
            # Python 3 with Products.MailHost 4.10+
            msg = msg.decode("utf-8")
        msg = re.sub(r"\s+", " ", msg)
        self.assertIn("Subject: test subject", msg)
        self.assertIn("From: john@doe.com", msg)
        self.assertIn("To: site_addr@plone.com", msg)
        self.assertIn("Reply-To: john@doe.com", msg)
        self.assertIn("<strong>Message:</strong> just want to say hi", msg)
        self.assertIn("<strong>Name:</strong> John", msg)

    def test_field_display_values_as_an_ordered_list(self):
        # display_values may also be an ordered list of {value, label}: the
        # options of a choice field, each with the value it submits and the
        # label a person reads. A list of answers is labelled answer by answer.
        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "send": True,
                "email_format": "list",
                "subblocks": [
                    {
                        "field_id": "nationality",
                        "label": "Nationality",
                        "field_type": "single_choice",
                        "display_values": [
                            {"value": "british", "label": "British"},
                            {"value": "other", "label": "Citizen of another country"},
                        ],
                    },
                    {
                        "field_id": "contact",
                        "label": "Contact",
                        "field_type": "multiple_choice",
                        "display_values": [
                            {"value": "email", "label": "By email"},
                            {"value": "phone", "label": "By phone"},
                        ],
                    },
                    {
                        "field_id": "extra",
                        "label": "Extra",
                        "field_type": "multiple_choice",
                        "display_values": {"a": "Option A"},
                    },
                ],
            }
        }
        transaction.commit()
        response = self.submit_form(
            data={
                "from": "john@doe.com",
                "data": [
                    {"field_id": "nationality", "label": "Nationality", "value": "other"},
                    {"field_id": "contact", "label": "Contact", "value": ["email", "phone"]},
                    {"field_id": "extra", "label": "Extra", "value": ["a", "b"]},
                ],
                "subject": "test subject",
                "block_id": "form-id",
            },
        )
        transaction.commit()
        self.assertEqual(response.status_code, 200)
        msg = self.mailhost.messages[0]
        if isinstance(msg, bytes) and bytes is not str:
            msg = msg.decode("utf-8")
        message_contents = _get_text_from_message(msg)
        self.assertIn("Nationality: Citizen of another country", message_contents)
        self.assertIn("Contact: By email, By phone", message_contents)
        # A map labels a list of answers too; an answer it does not name
        # stays as submitted.
        self.assertIn("Extra: Option A, b", message_contents)

    def test_field_custom_display_value(
        self,
    ):
        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "send": True,
                "email_format": "list",
                "subblocks": [
                    {
                        "field_id": "message",
                        "field_type": "text",
                    },
                    {
                        "field_id": "12345678",
                        "display_values": {"John": "Paul"},
                    },
                    {
                        "field_id": "000000002",
                        "field_type": "yes_no",
                        "widget": "single_choice",
                        "display_values": {"yes": "Correct", "no": "Incorrect"},
                    },
                    {
                        "label": "Yes/ no radio without display value",
                        "field_id": "000000003",
                        "field_type": "yes_no",
                        "widget": "single_choice",
                    },
                    {
                        "label": "My attachment field",
                        "field_id": "000000004",
                        "field_type": "attachment",
                    },
                ],
            }
        }
        transaction.commit()

        filename = os.path.join(os.path.dirname(__file__), "file.pdf")
        with open(filename, "rb") as f:
            file_str = f.read()
        response = self.submit_form(
            data={
                "from": "john@doe.com",
                "data": [
                    {
                        "field_id": "message",
                        "label": "Message",
                        "value": "just want to say hi",
                    },
                    {
                        "label": "Name",
                        "field_id": "12345678",
                        "value": "John",
                    },
                    {
                        "label": "Yes/ no",
                        "field_id": "000000002",
                        "value": True,
                    },
                    {
                        "field_id": "000000003",
                        "value": True,
                    },
                    {
                        "field_id": "000000004",
                        "value": "Attachments don't work this way normally, this is just to test",
                    },
                ],
                "attachments": {"foo": {"data": base64.b64encode(file_str)}},
                "subject": "test subject",
                "block_id": "form-id",
            },
        )
        transaction.commit()
        self.assertEqual(response.status_code, 200)
        msg = self.mailhost.messages[0]
        if isinstance(msg, bytes) and bytes is not str:
            # Python 3 with Products.MailHost 4.10+
            msg = msg.decode("utf-8")

        message_contents = _get_text_from_message(msg)

        self.assertIn("Message: just want to say hi", message_contents)
        self.assertIn("Name: Paul", message_contents)
        self.assertIn("Yes/ no: Correct", message_contents)
        self.assertIn("Yes/ no radio without display value: True", message_contents)
        self.assertNotIn("My attachment field:", message_contents)
        self.assertNotIn("foo", message_contents)

        response = self.submit_form(
            data={
                "from": "john@doe.com",
                "data": [
                    {
                        "label": "Yes/ no",
                        "field_id": "000000002",
                        "value": False,
                    },
                    {
                        "field_id": "000000003",
                        "value": False,
                    },
                ],
                "subject": "test subject",
                "block_id": "form-id",
            },
        )
        transaction.commit()

        msg = self.mailhost.messages[1]
        if isinstance(msg, bytes) and bytes is not str:
            # Python 3 with Products.MailHost 4.10+
            msg = msg.decode("utf-8")
        message_contents = _get_text_from_message(msg)

        self.assertIn("Yes/ no: Incorrect", message_contents)
        self.assertIn("Yes/ no radio without display value: False", message_contents)

    def test_send_custom_field_id(self):
        """Custom field IDs should still appear as their friendly names in the email"""
        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "send": True,
                "internal_mapped_name": "renamed-internal_mapped_name",
                "000000001": "submit_and_map_with_custom_field_id",
                "000000002": "submit_and_map_with_original_field_id",
                "subblocks": [
                    {
                        "field_id": "message",
                        "label": "Message",
                        "value": "just want to say hi",
                    },
                    {
                        "field_id": "000000001",
                        "label": "Other name",
                        "field_type": "text",
                    },
                    {
                        "field_id": "000000002",
                        "label": "Name with internal mapping",
                        "field_type": "text",
                    },
                ],
            },
        }
        transaction.commit()

        form_data = [
            {
                "label": "Name",
                "value": "John",
                "field_id": "message",
            },
            {
                "label": "Other name",
                "value": "Test",
                "custom_field_id": "submit_and_map_with_custom_field_id",
            },
            {
                "field_id": "000000002",
                "value": "Test",
            },
        ]

        response = self.submit_form(
            data={
                "from": "john@doe.com",
                "data": form_data,
                "subject": "test subject",
                "block_id": "form-id",
            },
        )
        transaction.commit()
        self.assertEqual(response.status_code, 200)
        msg = self.mailhost.messages[0]
        if isinstance(msg, bytes) and bytes is not str:
            # Python 3 with Products.MailHost 4.10+
            msg = msg.decode("utf-8")

        body = _get_text_from_message(msg)

        self.assertIn("Name", body)
        self.assertIn("John", body)
        self.assertNotIn("My custom field id", body)
        self.assertIn("Other name", body)
        self.assertIn("Test", body)
        self.assertIn("Name with internal mapping", body)

    def test_send_date(
        self,
    ):
        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "send": True,
                "email_format": "list",
                "subblocks": [
                    {
                        "field_id": "date_field_simple",
                        "field_type": "date",
                    },
                    {
                        "field_id": "date_field_iso",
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
                        "field_id": "date_field_simple",
                        "label": "Simple date",
                        "value": "2024-09-16",
                    },
                    {
                        "field_id": "date_field_iso",
                        "label": "ISO date",
                        "value": "2024-09-16T16:20:00Z",
                    },
                ],
                "subject": "test subject",
                "block_id": "form-id",
            },
        )
        transaction.commit()
        self.assertEqual(response.status_code, 200)
        msg = self.mailhost.messages[0]
        if isinstance(msg, bytes) and bytes is not str:
            # Python 3 with Products.MailHost 4.10+
            msg = msg.decode("utf-8")
        msg = re.sub(r"\s+", " ", msg)
        self.assertIn("Subject: test subject", msg)
        self.assertIn("From: john@doe.com", msg)
        self.assertIn("To: site_addr@plone.com", msg)
        self.assertIn("Reply-To: john@doe.com", msg)
        self.assertIn("<strong>Simple date:</strong> Sep 16, 2024", msg)
        self.assertIn("<strong>ISO date:</strong> Sep 16, 2024", msg)

    def test_send_xml(self):
        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "send": True,
                "attachXml": True,
                "custom_name": "renamed_custom_name",
                "subblocks": [
                    {
                        "field_id": "message",
                        "label": "Message",
                        "field_type": "text",
                    },
                    {
                        "field_id": "name",
                        "label": "Name",
                        "field_type": "text",
                    },
                    {
                        "field_id": "custom_name",
                        "label": "Name",
                        "field_type": "text",
                    },
                ],
            },
        }
        transaction.commit()

        form_data = [
            {"field_id": "message", "label": "Message", "value": "just want to say hi"},
            {"field_id": "name", "label": "Name", "value": "John"},
            {"field_id": "name", "label": "Name", "value": "Test"},
        ]

        response = self.submit_form(
            data={
                "from": "john@doe.com",
                "data": form_data,
                "subject": "test subject",
                "block_id": "form-id",
            },
        )
        transaction.commit()
        self.assertEqual(response.status_code, 200)
        msg = self.mailhost.messages[0]
        if isinstance(msg, bytes) and bytes is not str:
            # Python 3 with Products.MailHost 4.10+
            msg = msg.decode("utf-8")

        parsed_msgs = Parser().parsestr(msg)
        # 1st index is the XML attachment
        msg_contents = parsed_msgs.get_payload()[1].get_payload(decode=True)

        xml_tree = ET.fromstring(msg_contents)
        for index, field in enumerate(xml_tree):
            custom_field_id = form_data[index].get("custom_field_id")
            self.assertEqual(
                field.get("name"),
                custom_field_id if custom_field_id else form_data[index]["field_id"],
            )
            self.assertEqual(field.text, form_data[index]["value"])

    def test_send_xml_names_a_field_by_its_own_custom_field_id(self):
        """A field may hold its custom id itself (`custom_field_id` on the
        subblock), rather than in the block's id mapping: the XML names its
        value by it."""
        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "send": True,
                "attachXml": True,
                "subblocks": [
                    {
                        "field_id": "1669331907179",
                        "label": "Your email",
                        "field_type": "text",
                        "custom_field_id": "email",
                    },
                    {
                        "field_id": "1669331917947",
                        "label": "Your first name",
                        "field_type": "text",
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
                        "field_id": "1669331907179",
                        "label": "Your email",
                        "value": "john@doe.com",
                    },
                    {
                        "field_id": "1669331917947",
                        "label": "Your first name",
                        "value": "John",
                    },
                ],
                "subject": "test subject",
                "block_id": "form-id",
            },
        )
        transaction.commit()
        self.assertEqual(response.status_code, 200)
        msg = self.mailhost.messages[0]
        if isinstance(msg, bytes) and bytes is not str:
            msg = msg.decode("utf-8")
        parsed_msgs = Parser().parsestr(msg)
        xml_tree = ET.fromstring(parsed_msgs.get_payload()[1].get_payload(decode=True))
        self.assertEqual(
            [(field.get("name"), field.text) for field in xml_tree],
            [("email", "john@doe.com"), ("1669331917947", "John")],
        )

    def test_submit_return_400_if_malformed_email_in_email_field(self):
        """
        email fields in frontend are set as "from" field_type
        """
        self.document.blocks = {
            "text-id": {"@type": "text"},
            "form-id": {
                "@type": "form",
                "default_subject": "block subject",
                "default_from": "john@doe.com",
                "send": ["recipient"],
                "subblocks": [
                    {
                        "field_id": "contact",
                        "field_type": "from",
                    },
                    {
                        "field_id": "message",
                        "field_type": "text",
                    },
                    {
                        "field_id": "name",
                        "field_type": "text",
                    },
                ],
            },
        }
        transaction.commit()

        response = self.submit_form(
            data={
                "data": [
                    {
                        "field_id": "message",
                        "label": "Message",
                        "value": "just want to say hi",
                    },
                    {"field_id": "name", "label": "Name", "value": "Smith"},
                    {"field_id": "contact", "label": "Email", "value": "foo"},
                ],
                "block_id": "form-id",
            },
        )
        self.assertEqual(response.status_code, 400)
        # Errors are reported per field (the frontend shows each by its field).
        self.assertEqual(
            response.json()["error"]["errors"]["contact"],
            {"validation": 'Email not valid in "Email" field.'},
        )

        response = self.submit_form(
            data={
                "data": [
                    {
                        "field_id": "message",
                        "label": "Message",
                        "value": "just want to say hi",
                    },
                    {"field_id": "name", "label": "Name", "value": "Smith"},
                    {"field_id": "contact", "label": "Email", "value": "foo@"},
                ],
                "block_id": "form-id",
            },
        )
        self.assertEqual(response.status_code, 400)
        # Errors are reported per field (the frontend shows each by its field).
        self.assertEqual(
            response.json()["error"]["errors"]["contact"],
            {"validation": 'Email not valid in "Email" field.'},
        )

        response = self.submit_form(
            data={
                "data": [
                    {
                        "field_id": "message",
                        "label": "Message",
                        "value": "just want to say hi",
                    },
                    {"field_id": "name", "label": "Name", "value": "Smith"},
                    {"field_id": "contact", "label": "Email", "value": "foo@asd"},
                ],
                "block_id": "form-id",
            },
        )
        self.assertEqual(response.status_code, 400)
        # Errors are reported per field (the frontend shows each by its field).
        self.assertEqual(
            response.json()["error"]["errors"]["contact"],
            {"validation": 'Email not valid in "Email" field.'},
        )

    def test_submit_return_200_if_correct_email_in_email_field(self):
        """
        email fields in frontend are set as "from" field_type
        """
        self.document.blocks = {
            "text-id": {"@type": "text"},
            "form-id": {
                "@type": "form",
                "default_subject": "block subject",
                "default_from": "john@doe.com",
                "send": ["recipient"],
                "subblocks": [
                    {
                        "field_id": "contact",
                        "field_type": "from",
                    },
                    {
                        "field_id": "message",
                        "field_type": "text",
                    },
                    {
                        "field_id": "name",
                        "field_type": "text",
                    },
                ],
            },
        }
        transaction.commit()

        response = self.submit_form(
            data={
                "data": [
                    {
                        "field_id": "message",
                        "label": "Message",
                        "value": "just want to say hi",
                    },
                    {"field_id": "name", "label": "Name", "value": "Smith"},
                    {"field_id": "contact", "label": "Email", "value": "foo@plone.org"},
                ],
                "block_id": "form-id",
            },
        )
        self.assertEqual(response.status_code, 200)

    def test_submit_return_200_with_submitted_data(self):
        """
        This is needed for confirm message
        """
        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "send": ["recipient"],
                "subblocks": [
                    {
                        "field_id": "message",
                        "field_type": "text",
                    },
                    {
                        "field_id": "name",
                        "field_type": "text",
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
                        "field_id": "message",
                        "label": "Message",
                        "value": "just want to say hi",
                    },
                    {"field_id": "name", "label": "Name", "value": "John"},
                ],
                "subject": "test subject",
                "block_id": "form-id",
            },
        )
        transaction.commit()
        self.assertEqual(response.status_code, 200)
        msg = self.mailhost.messages[0]
        if isinstance(msg, bytes) and bytes is not str:
            # Python 3 with Products.MailHost 4.10+
            msg = msg.decode("utf-8")
        msg = re.sub(r"\s+", " ", msg)
        self.assertIn("Subject: test subject", msg)
        self.assertIn("From: john@doe.com", msg)
        self.assertIn("To: site_addr@plone.com", msg)
        self.assertIn("Reply-To: john@doe.com", msg)
        self.assertIn("<strong>Message:</strong> just want to say hi", msg)
        self.assertIn("<strong>Name:</strong> John", msg)

    def test_cleanup_html_in_submitted_data(self):
        """
        This is needed for confirm message
        """
        self.document.blocks = {
            "form-id": {
                "@type": "form",
                "send": ["recipient"],
                "subblocks": [
                    {
                        "field_id": "message",
                        "field_type": "text",
                    },
                    {
                        "field_id": "name",
                        "field_type": "text",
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
                        "field_id": "message",
                        "label": "Message",
                        "value": "<b onmouseover=\"alert('XSS testing!')\">click here</b><p><i>keep tags</i></p>",
                    },
                    {
                        "field_id": "name",
                        "label": "Name",
                        "value": "<script>alert(‘XSS’)</script> foo",
                    },
                ],
                "subject": "test subject",
                "block_id": "form-id",
            },
        )
        transaction.commit()
        self.assertEqual(response.status_code, 200)
        res = response.json()
        self.assertEqual(
            res,
            {
                "data": [
                    {
                        "field_id": "message",
                        "label": "Message",
                        "value": "click here keep tags",
                    },
                    {
                        "field_id": "name",
                        "label": "Name",
                        "value": "alert(‘XSS’)  foo",
                    },
                ]
            },
        )
        msg = self.mailhost.messages[0]
        if isinstance(msg, bytes) and bytes is not str:
            # Python 3 with Products.MailHost 4.10+
            msg = msg.decode("utf-8")
        msg = re.sub(r"\s+", " ", msg)
        self.assertIn(
            "<strong>Message:</strong> click here keep tags",
            msg,
        )
        self.assertIn("<strong>Name:</strong> alert(=E2=80=98XSS=E2=80=99) foo", msg)
