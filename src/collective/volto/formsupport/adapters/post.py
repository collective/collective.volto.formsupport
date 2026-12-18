from collective.volto.formsupport import _
from collective.volto.formsupport.interfaces import ICaptchaSupport
from collective.volto.formsupport.interfaces import IPostAdapter
from collective.volto.formsupport.utils import get_blocks
from collective.volto.otp.utils import validate_email_token
from copy import deepcopy
from plone import api
from plone.restapi.deserializer import json_body
from plone.schema.email import _isemail
from zExceptions import BadRequest
from zope.component import adapter
from zope.component import getMultiAdapter
from zope.i18n import translate
from zope.interface import implementer
from zope.interface import Interface

import base64
import math
import os


@implementer(IPostAdapter)
@adapter(Interface, Interface)
class PostAdapter:
    block_id = None
    block = {}

    def __init__(self, context, request):
        self.context = context
        self.request = request
        self.form_data = self.extract_data_from_request()
        self.block_id = self.form_data.get("block_id", "")
        if self.block_id:
            self.block = self.get_block_data(block_id=self.block_id)

    def __call__(self):
        """
        Avoid XSS injections and other attacks.

        - cleanup HTML with plone transform
        - remove from data, fields not defined in form schema
        """

        self.validate_form()

        return self.form_data

    def extract_data_from_request(self):
        form_data = json_body(self.request)

        fixed_fields = []
        transforms = api.portal.get_tool(name="portal_transforms")

        block = self.get_block_data(block_id=form_data.get("block_id", ""))
        block_fields = [x.get("field_id", "") for x in block.get("subblocks", [])]

        for form_field in form_data.get("data", []):
            if form_field.get("field_id", "") not in block_fields:
                # unknown field, skip it
                continue
            new_field = deepcopy(form_field)
            value = new_field.get("value", "")

            if isinstance(value, str):
                stream = transforms.convertTo("text/plain", value, mimetype="text/html")
                new_field["value"] = stream.getData().strip()
            fixed_fields.append(new_field)

        form_data["data"] = self.normalize_checkbox_fields(
            block=block,
            fields=fixed_fields,
            raw_fields=form_data.get("data", []),
        )

        return form_data

    def normalize_checkbox_fields(self, block, fields, raw_fields):
        """
        Single checkbox fields (field_type == "checkbox") are always returned,
        even if not sent by the frontend (unchecked checkboxes are not sent),
        and their value is converted to a translated "Yes" / "No".

        The frontend sends an unchecked (toggled off) checkbox with the
        subblock "id" instead of its "field_id", so we look for both.
        """

        CHECKBOX_LABEL_TRUE = _("checkbox_value_true", default="Yes")
        CHECKBOX_LABEL_FALSE = _("checkbox_value_false", default="No")

        checkbox_subblocks = [
            x
            for x in block.get("subblocks", [])
            if x.get("field_type", "") == "checkbox" and x.get("field_id", "")
        ]
        if not checkbox_subblocks:
            return fields

        checkbox_ids = [x["field_id"] for x in checkbox_subblocks]
        result = [x for x in fields if x.get("field_id", "") not in checkbox_ids]

        raw_by_id = {}
        for item in raw_fields:
            item_id = item.get("field_id", "")
            if item_id and item_id not in raw_by_id:
                raw_by_id[item_id] = item

        for subblock in checkbox_subblocks:
            field_id = subblock["field_id"]
            raw = raw_by_id.get(field_id) or raw_by_id.get(subblock.get("id", "")) or {}
            # the frontend sends checkbox values as JSON booleans
            checked = raw.get("value", False) is True
            new_field = deepcopy(raw)
            new_field["field_id"] = field_id
            new_field["label"] = (
                subblock.get("label", "") or raw.get("label", "") or field_id
            )
            new_field["value"] = translate(
                CHECKBOX_LABEL_TRUE if checked else CHECKBOX_LABEL_FALSE,
                context=self.request,
            )
            result.append(new_field)

        return result

    def get_block_data(self, block_id):
        blocks = get_blocks(self.context)
        if not blocks:
            return {}
        for id, block in blocks.items():
            if id != block_id:
                continue
            block_type = block.get("@type", "")
            if block_type != "form":
                continue
            return block
        return {}

    def validate_form(self):
        """
        check all required fields and parameters
        """
        if not self.block_id:
            raise BadRequest(
                translate(
                    _("missing_blockid_label", default="Missing block_id"),
                    context=self.request,
                )
            )
        if not self.block:
            raise BadRequest(
                translate(
                    _(
                        "block_form_not_found_label",
                        default='Block with @type "form" and id "$block" not found in this context: $context',
                        mapping={
                            "block": self.block_id,
                            "context": self.context.absolute_url(),
                        },
                    ),
                    context=self.request,
                ),
            )

        if not self.block.get("store", False) and not self.block.get("send", []):
            raise BadRequest(
                translate(
                    _(
                        "missing_action",
                        default='You need to set at least one form action between "send" and "store".',  # noqa
                    ),
                    context=self.request,
                )
            )

        if not self.form_data.get("data", []) and not self.form_data.get("attachments"):
            raise BadRequest(
                translate(
                    _(
                        "empty_form_data",
                        default="Empty form data.",
                    ),
                    context=self.request,
                )
            )

        self.validate_attachments()
        if self.block.get("captcha", False):
            getMultiAdapter(
                (self.context, self.request),
                ICaptchaSupport,
                name=self.block["captcha"],
            ).verify(self.form_data.get("captcha"))

        self.validate_email_fields()
        self.validate_bcc()

    def validate_email_fields(self):
        email_fields = [
            x.get("field_id", "")
            for x in self.block.get("subblocks", [])
            if x.get("field_type", "") == "from"
        ]
        for form_field in self.form_data.get("data", []):
            if form_field.get("field_id", "") not in email_fields:
                continue
            value = form_field.get("value", "")
            if value and not _isemail(value):
                raise BadRequest(
                    translate(
                        _(
                            "wrong_email",
                            default='Email not valid in "${field}" field.',
                            mapping={
                                "field": form_field.get("label", ""),
                            },
                        ),
                        context=self.request,
                    )
                )

    def validate_bcc(self):
        """
        If otp validation is enabled, check if is valid
        """
        bcc_fields = []
        email_otp_verification = self.block.get("email_otp_verification", False)
        block_id = self.form_data.get("block_id", "")
        for field in self.block.get("subblocks", []):
            if field.get("use_as_bcc", False):
                field_id = field.get("field_id", "")
                if field_id not in bcc_fields:
                    bcc_fields.append(field_id)
        if not bcc_fields:
            return
        if not email_otp_verification:
            return
        for data in self.form_data.get("data", []):
            value = data.get("value", "")
            if not value:
                continue
            if data.get("field_id", "") not in bcc_fields:
                continue
            otp = data.get("otp", "")
            if not otp:
                raise BadRequest(
                    api.portal.translate(
                        _(
                            "otp_validation_missing_value",
                            default="Missing OTP value. Unable to submit the form.",
                        )
                    )
                )
            if not validate_email_token(block_id, value, otp):
                raise BadRequest(
                    api.portal.translate(
                        _(
                            "otp_validation_wrong_value",
                            default="${email}'s OTP is wrong",
                            mapping={"email": data["value"]},
                        )
                    )
                )

    def validate_attachments(self):
        """
        * validate attachments size (total size of all attachments must be less
          than FORM_ATTACHMENTS_LIMIT)
        """
        attachments_limit = os.environ.get("FORM_ATTACHMENTS_LIMIT", "")
        if not attachments_limit:
            return
        attachments = self.form_data.get("attachments", {})
        attachments_len = 0
        for value in attachments.values():
            data = value.get("data", "")
            if value.get("encoding") == "base64":
                attachments_len += len(base64.b64decode(data))
            else:
                attachments_len += len(data)
        if attachments_len > float(attachments_limit) * pow(1024, 2):
            size_name = ("B", "KB", "MB", "GB", "TB", "PB", "EB", "ZB", "YB")
            i = int(math.floor(math.log(attachments_len, 1024)))
            p = math.pow(1024, i)
            s = round(attachments_len / p, 2)
            uploaded_str = f"{s} {size_name[i]}"
            raise BadRequest(
                translate(
                    _(
                        "attachments_too_big",
                        default="Attachments too big. You uploaded ${uploaded_str},"
                        " but limit is ${max} MB. Try to compress files.",
                        mapping={
                            "max": attachments_limit,
                            "uploaded_str": uploaded_str,
                        },
                    ),
                    context=self.request,
                )
            )

    def filter_parameters(self):
        """
        do not send attachments fields.
        Used for email message body, and xml attachment (?)
        """
        result = []

        for field in self.block.get("subblocks", []):
            if field.get("field_type", "") == "attachment":
                continue

            for item in self.form_data.get("data", []):
                if item.get("field_id", "") == field.get("field_id", ""):
                    result.append(item)

        return result

    def format_fields(self):
        fields = self.filter_parameters()
        formatted_fields = []
        field_ids = [field.get("field_id") for field in self.block.get("subblocks", [])]

        for field in fields:
            field_data = deepcopy(field)
            field_id = field_data.get("field_id", "")

            if field_id:
                field_index = field_ids.index(field_id)
                value = field_data.get("value", "")
                if isinstance(value, list):
                    field_data["value"] = ", ".join(value)
                if self.block["subblocks"][field_index].get("field_type") == "date":
                    field_data["value"] = api.portal.get_localized_time(value)

            formatted_fields.append(field_data)

        return formatted_fields
