# collective.volto.formsupport

Add helper routes and functionality for Volto sites using the `form` block
provided by [volto-form-block](https://github.com/collective/volto-form-block).
The supported `volto-form-block` version is 3.13.0 or later.

## Installation

Clone this repository and install the development environment:

```shell
git clone git@github.com:collective/collective.volto.formsupport.git
cd collective.volto.formsupport
make install
```

## REST API

### `@submit-form`

Submit form data to the context containing the form block:

```shell
curl -i -X POST http://localhost:8080/Plone/my-form/@submit-form \
    -H 'Accept: application/json' -H 'Content-Type: application/json' \
    --data '{"block_id":"123456789","data":[{"field_id":"name","value":"Jane Doe"}]}'
```

`block_id` identifies the form block and `data` contains the submitted fields.
The endpoint validates and cleans submitted values, then performs the actions
configured on the block: sending an email, storing the submission, or both.
Form attachments can be emailed and optionally stored as blobs.

A successful submission returns `200 OK` with the cleaned form data:

```json
{
  "data": [
    {"field_id": "name", "value": "Jane Doe"}
  ]
}
```

### `@form-data`

Users with `Modify portal content` permission can retrieve stored submissions.
The response includes `items`, `items_total`, and `expired_total`. Use
`block_id` to select a form on a page. Optional `start_date` and `end_date`
parameters filter submissions by date; date-only end dates include the full
day.

Pagination is enabled when both `b_size` and `b_start` are supplied. The
response then includes `batching` links and `items_total` reflects the filtered
result count.

For example, `GET /Plone/my-form/@form-data?block_id=123456789` can return:

```json
{
  "@id": "http://localhost:8080/Plone/my-form/@form-data",
  "items": [
    {
      "id": 912078826,
      "block_id": {"field_type": "", "label": "block_id", "value": "123456789"},
      "date": {"field_type": "", "label": "date", "value": "2026-01-15T12:25:24"},
      "name": {"field_type": "text", "label": "Name", "value": "Jane Doe"},
      "__expired": false
    }
  ],
  "items_total": 1,
  "expired_total": 0
}
```

### `@form-data-export` and `@form-data-clear`

`@form-data-export` downloads stored submissions as CSV. Current form fields
are listed first, followed by legacy fields and fixed columns. Access requires
`Modify portal content`.

`@form-data-clear` deletes stored submissions. Its payload can include
`block_id` to restrict the operation to one form, and `expired: true` to
remove only submissions older than the retention period configured on that
block.

## Form actions

Forms can send submissions to configured recipients or the site address.
Set the block's **Send to** option to include `acknowledgement` to send a
confirmation to the submitter. Set `acknowledgementFields` to the email field
and `acknowledgementMessage` to the confirmation text. Set `attachXml` to
attach a copy of the submitted data in the format used by
[`collective.easyform`](https://github.com/collective/collective.easyform).

### Email configuration

- **Content-transfer-encoding:** Set `MAIL_CONTENT_TRANSFER_ENCODING` in the
  backend environment (for example, to `base64`) to override the encoding of
  the plain-text and HTML email bodies. If unset, the email library selects
  the encoding.
- **Subject templating:** Use `${field_id}` to insert a submitted value into
  the email subject. For example, `Contact from ${name}` becomes
  `Contact from Jane Doe`.
- **Header forwarding:** Use the block's `httpHeaders` setting to copy selected
  submission request values into the notification email. Volto offers
  `HTTP_X_FORWARDED_FOR`, `HTTP_X_FORWARDED_PORT`, `REMOTE_ADDR`, `PATH_INFO`,
  `HTTP_USER_AGENT`, and `HTTP_REFERER`. Enable only the values your recipients
  need, since they can contain visitor information.

### Stored data

For stored data, only fields defined in the block are saved. The
`IFormDataStore` adapter can be overridden by integrations. Stored attachments
are available through the `saved_data/@@download` view to users who can edit
the context. The CSV export supports custom field labels and preserves the
field order captured with each submission.

Use the block's **Data ID Mapping** setting to give fields stable custom CSV
column names for downstream processing. The same mapping is used for field
names in XML email attachments.

## Data retention

Set `remove_data_after_days` on each form block that stores submissions.
A positive number marks submissions older than that many days as expired.
An unset value, zero, or a negative number disables expiry for that block.
To delete expired submissions for one block, send
`{"block_id": "123456789", "expired": true}` to `@form-data-clear`.

To scan all stored forms in a Plone site, run the data cleansing script in
the Zope instance. From the repository root, using the Cookieplone development
environment on Linux or macOS (stop the instance first if it uses local
FileStorage):

```shell
.venv/bin/zconsole run instance/etc/zope.conf /dev/stdin <<'PY'
from collective.volto.formsupport.scripts.cleansing import main
from zope.component.hooks import setSite

setSite(app["Plone"])
main(["--dryrun"], standalone_mode=False)
PY
```

Replace `Plone` with your site ID. The dry run reports what would be removed
without committing changes. Review its output before replacing `--dryrun`
with `--no-dryrun` to permanently delete the expired submissions.

## Captcha and honeypot support

Captcha implementations are provided for:

- [hCaptcha](https://github.com/plone/plone.formwidget.hcaptcha)
- [Google reCAPTCHA](https://github.com/plone/plone.formwidget.recaptcha)
- [Custom questions](https://github.com/collective/collective.z3cform.norobots)
- [Honeypot](https://github.com/collective/collective.honeypot)

Install the corresponding package extra: `hcaptcha`, `recaptcha`, `norobots`,
or `honeypot` and configure the provider before selecting it in the form block.
The available providers are listed at
`@vocabularies/collective.volto.formsupport.captcha.providers`. When a provider
is selected, the serialized form block includes its client configuration in
`captcha_props`. Users who cannot edit the context do not receive `default_`
settings such as the recipient address.

### Honeypot configuration

Install `collective.volto.formsupport[honeypot]` and select **Honeypot Support**
in the form block. The default hidden field is `protected_1`. To change its name,
set `HONEYPOT_FIELD` in the backend environment before starting Plone. The
frontend receives the configured field name in `captcha_props.id`. See the
[collective.honeypot configuration](https://github.com/collective/collective.honeypot#configuration)
for details.

## Attachment upload limits

Set `FORM_ATTACHMENTS_LIMIT` in the backend environment to cap the combined
size of all attachments in a single submission, in megabytes (1024² bytes).
There is no add-on limit when the variable is unset. The configured limit is
also sent to the frontend as `attachments_limit` in the serialized form block.

## Translations

Translations are available in Italian, Spanish, Brazilian Portuguese, and
German. Install GNU gettext and run `make i18n` from the repository root to
update the translation catalogs. See the
[locale contributor guide](https://github.com/collective/collective.volto.formsupport/blob/main/src/collective/volto/formsupport/locales/README.rst)
for details.

## Development

Run the test suite with `make test`. This repository follows the
[Cookieplone development workflow](https://6.docs.plone.org/install/create-project-cookieplone.html).
Issues and source are available on the
[project GitHub page](https://github.com/collective/collective.volto.formsupport).

## License

GPLv2.
