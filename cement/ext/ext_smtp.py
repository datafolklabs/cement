"""
Cement smtp extension module.
"""

import os
import smtplib
from datetime import datetime, timezone
from email import encoders
from email.charset import BASE64, QP, Charset
from email.header import Header
from email.mime.base import MIMEBase
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import format_datetime, make_msgid
from typing import TYPE_CHECKING, Any

from ..core import mail
from ..core.deprecations import deprecate
from ..utils import fs
from ..utils.misc import is_true, minimal_logger

if TYPE_CHECKING:
    from ..core.foundation import App  # pragma: nocover  # TYPE_CHECKING import

LOG = minimal_logger(__name__)

# Public message-body shapes accepted by ``send()`` and the internal
# ``_build_body_parts`` / ``_make_message`` helpers. The dict form
# (``{'text': ..., 'html': ...}``) is accepted at runtime by
# ``_build_body_parts`` but was previously absent from the type alias.
_BodyType = str | tuple[str, str] | dict[str, str]


class SMTPMailHandler(mail.MailHandler):

    """
    This class implements the :ref:`IMail <cement.core.mail>`
    interface, and is based on the `smtplib
    <http://docs.python.org/dev/library/smtplib.html>`_ standard library.

    """

    class Meta(mail.MailHandler.Meta):

        """Handler meta-data."""

        #: Unique identifier for this handler
        label = 'smtp'

        #: Configuration default values
        config_defaults = {
            'to': [],
            'from_addr': 'noreply@localhost',
            'cc': [],
            'bcc': [],
            'subject': None,
            'subject_prefix': None,
            'host': 'localhost',
            'port': '25',
            'timeout': 30,
            'ssl': False,
            'tls': False,
            'auth': False,
            'username': None,
            'password': None,
            'files': None,
            # define controlling of mail encoding
            'charset': 'utf-8',
            'header_encoding': None,
            'body_encoding': None,
            'date_enforce': True,
            'msgid_enforce': True,
            'msgid_str': None,
            'msgid_domain': None,
        }

    _meta: Meta  # type: ignore

    def _get_params(self, **kw: Any) -> dict[str, Any]:
        params = dict()

        # some keyword args override configuration defaults
        for item in [
            'to', 'from_addr', 'cc', 'bcc', 'subject', 'subject_prefix', 'files',
            'charset', 'header_encoding', 'body_encoding',
            'date_enforce', 'msgid_enforce', 'msgid_str',
        ]:
            config_item = self.app.config.get(self._meta.config_section, item)
            params[item] = kw.get(item, config_item)

        # others don't
        for item in [
            'ssl', 'tls', 'host', 'port', 'auth', 'username', 'password',
            'timeout', 'msgid_domain'
        ]:
            params[item] = self.app.config.get(self._meta.config_section, item)

        # some are only set by message
        for item in ['date', 'message_id', 'return_path', 'reply_to']:
            value = kw.get(item, None)
            if value is not None and f'{value}'.strip() != '':
                params[item] = value

        # take all X-headers, normalizing the prefix to 'X-' and
        # converting underscores to hyphens in the header name
        for item in kw.keys():
            if len(item) > 2 and item.startswith(('x-', 'X-', 'x_', 'X_')):
                value = kw.get(item, None)
                if value is not None:
                    header_name = f'X-{item[2:].replace("_", "-")}'
                    params[header_name] = value

        return params

    def send(self, body: _BodyType, **kw: Any) -> bool:
        """
        Send an email message via SMTP.  Keyword arguments override
        configuration defaults (cc, bcc, etc).

        Args:
            body (tuple): The message body to send. Tuple is treated as:
                ``(<text>, <html>)``. If a single string is passed it will be
                converted to ``(<text>)``. At minimum, a text version is
                required.

        Keyword Args:
            to (list): List of recipients (generally email addresses)
            from_addr (str): Address (generally email) of the sender
            cc (list): List of CC Recipients
            bcc (list): List of BCC Recipients
            subject (str): Message subject line
            subject_prefix (str): Prefix for message subject line (useful to
                override if you want to remove/change the default prefix).
            files (list): List of file paths to attach to the message. Can be
                ``[ '/path/to/file.ext', ... ]`` or alternative filename can
                be defined by passing a list of tuples in the form of
                ``[ ('alt-name.ext', '/path/to/file.ext'), ...]``

        Returns:
            bool: ``True`` if message is sent successfully, ``False`` otherwise

        .. deprecated:: 3.0.16
            The ``bool`` return is deprecated and will change to the
            ``smtplib`` senderrs ``dict`` in Cement v3.2.0. See
            ``DEPRECATIONS['3.0.16-1']``.

        Example:

            .. code-block:: python

                # Using all configuration defaults
                app.mail.send('This is my message body')

                # Overriding configuration defaults
                app.mail.send('My message body'
                    from_addr='me@example.com',
                    to=['john@example.com'],
                    cc=['jane@example.com', 'rita@example.com'],
                    subject='This is my subject',
                    )

        """
        params = self._get_params(**kw)

        if is_true(params['ssl']):
            server = smtplib.SMTP_SSL(params['host'],
                                      params['port'],
                                      timeout=params['timeout'])
            LOG.debug(f"{self._meta.label} : initiating smtp over ssl")

        else:
            server = smtplib.SMTP(params['host'],  # type: ignore
                                  params['port'],
                                  timeout=params['timeout'])
            LOG.debug(f"{self._meta.label} : initiating smtp")

        try:
            if self.app.debug is True:
                server.set_debuglevel(9)

            if is_true(params['tls']):
                LOG.debug(f"{self._meta.label} : initiating tls")
                server.starttls()

            if is_true(params['auth']):
                server.login(params['username'], params['password'])

            msg = self._make_message(body, **params)
            res = server.send_message(msg)
        finally:
            server.quit()

        # Deprecation: bool return will change to senderrs dict
        # https://github.com/python/cpython/blob/3.13/Lib/smtplib.py#L899
        deprecate('3.0.16-1')

        if len(res) > 0:  # pragma: nocover  # defensive: unreachable - Mailpit accepts everything
            self.app.log.error(f"SMTPHandler Errors: {res}")
            return False
        else:
            return True

    def _header(self, value: str | None = None, _charset: Charset | None = None,
                **params: Any) -> Header:
        header = Header(value, charset=_charset) if params['header_encoding'] else value
        return header  # type: ignore

    def _build_charsets(self, **params: Any) -> tuple[Charset, Charset]:
        """Build charset objects for header and body encoding."""
        cs_header = Charset(params['charset'])
        if params['header_encoding'] == 'base64':
            cs_header.header_encoding = BASE64
        elif params['header_encoding'] == 'qp' or params['header_encoding'] == 'quoted-printable':
            cs_header.header_encoding = QP

        cs_body = Charset(params['charset'])
        if params['body_encoding'] == 'base64':
            cs_body.body_encoding = BASE64
        elif params['body_encoding'] == 'qp' or params['body_encoding'] == 'quoted-printable':
            cs_body.body_encoding = QP

        return cs_header, cs_body

    def _build_body_parts(self, body: _BodyType,
                          cs_body: Charset) -> tuple[MIMEText | None, MIMEText | None]:
        """Parse body into text and html MIME parts."""
        part_text = None
        part_html = None

        if isinstance(body, str):
            part_text = MIMEText(body, 'plain', _charset=cs_body)  # type: ignore
        elif isinstance(body, tuple):
            if len(body) >= 1 and body[0] and body[0].strip() != '':
                part_text = MIMEText(body[0].strip(),
                                     'plain',
                                     _charset=cs_body)  # type: ignore
            if len(body) >= 2 and body[1] and body[1].strip() != '':
                part_html = MIMEText(body[1].strip(),
                                     'html',
                                     _charset=cs_body)  # type: ignore
        elif isinstance(body, dict):
            if 'text' in body and body['text'].strip() != '':
                part_text = MIMEText(body['text'].strip(),
                                     'plain',
                                     _charset=cs_body)  # type: ignore
            if 'html' in body and body['html'].strip() != '':
                part_html = MIMEText(body['html'].strip(), 'html', _charset=cs_body)  # type: ignore
        else:
            raise TypeError(
                "Message body must be string, "
                "tuple ('<text>', '<html>') or "
                "dict {'text': '<text>', 'html': '<html>'}"
            )

        return part_text, part_html

    def _build_mime_structure(self, part_text: MIMEText | None,
                              part_html: MIMEText | None,
                              cs_body: Charset,
                              **params: Any) -> MIMEMultipart:
        """Select the correct MIME container based on content and attachments."""
        # If only "text" exists => text/plain, if only
        # "html" exists => text/html, if "text" and
        # "html" exists => multipart/alternative. In
        # any case that files exists => multipart/mixed.
        if params['files']:
            msg = MIMEMultipart('mixed')
            msg.set_charset(params['charset'])
        elif part_text and part_html:
            msg = MIMEMultipart('alternative')
            msg.set_charset(params['charset'])
        elif part_html:
            msg = MIMEBase('text', 'html')  # type: ignore
            msg.set_charset(cs_body)
        else:
            msg = MIMEBase('text', 'plain')  # type: ignore
            msg.set_charset(cs_body)

        return msg

    def _set_headers(self, msg: MIMEMultipart, cs_header: Charset,
                     **params: Any) -> None:
        """Set all message headers including addresses, dates, and X-headers."""
        msg['From'] = params['from_addr']
        msg['To'] = ', '.join(params['to'])
        if params['cc']:
            msg['Cc'] = ', '.join(params['cc'])
        if params['bcc']:
            msg['Bcc'] = ', '.join(params['bcc'])
        if params['subject_prefix'] not in [None, '']:
            msg['Subject'] = self._header(f"{params['subject_prefix']} {params['subject']}",
                                          _charset=cs_header, **params)  # type: ignore[assignment]
        else:
            msg['Subject'] = self._header(params['subject'],  # type: ignore[assignment]
                                          _charset=cs_header,
                                          **params)

        # auto-generate date and message-id if enforced and not provided
        if is_true(params['date_enforce']) and not params.get('date', None):
            params['date'] = format_datetime(datetime.now(timezone.utc))
        if is_true(params['msgid_enforce']) and not params.get('message_id', None):
            params['message_id'] = make_msgid(params['msgid_str'],
                                              params['msgid_domain'])

        if params.get('date', None):
            msg['Date'] = params['date']
        if params.get('message_id', None):
            msg['Message-Id'] = params['message_id']
        if params.get('return_path', None):
            msg['Return-Path'] = params['return_path']
        if params.get('reply_to', None):
            msg['Reply-To'] = params['reply_to']

        # X-headers
        for item in params.keys():
            if item.startswith('X-'):
                msg[item] = self._header(f'{params[item]}',  # type: ignore[assignment]
                                         _charset=cs_header, **params)

    def _attach_body(self, msg: MIMEMultipart, part_text: MIMEText | None,
                     part_html: MIMEText | None, cs_body: Charset,
                     **params: Any) -> None:
        """Attach body parts to the message with correct MIME structure."""
        if params['files']:
            # multipart/mixed
            if part_html:
                # when html exists, create a related part to include
                # the body alternatives and eventually files as related
                # attachments (e.g. images).
                rel = MIMEMultipart('related')
                alt = MIMEMultipart('alternative')
                if part_text:
                    alt.attach(part_text)
                alt.attach(part_html)
                rel.attach(alt)
                msg.attach(rel)
            else:
                if part_text:
                    msg.attach(part_text)
                else:
                    pass  # pragma: no cover  # defensive: unreachable
        else:
            if part_text and part_html:
                msg.attach(part_text)
                msg.attach(part_html)
            else:
                if part_text:
                    msg.set_payload(part_text.get_payload(), charset=cs_body)
                elif part_html:
                    msg.set_payload(part_html.get_payload(), charset=cs_body)
                else:
                    pass  # pragma: no cover  # defensive: unreachable

    def _attach_files(self, msg: MIMEMultipart, **params: Any) -> None:
        """Attach file attachments to the message."""
        if not params['files']:
            return

        for in_path in params['files']:
            # support for alternative file name if its tuple or dict
            # like [
            #       'path/simple.ext',
            #       ('altname.ext', 'path/filename.ext'),
            #       ('altname.ext', 'path/filename.ext', 'content_id'),
            #       {'name': 'altname', 'path': 'path/filename.ext', cid: 'cidname'},
            #      ]
            if isinstance(in_path, tuple):
                altname = os.path.basename(in_path[0]) if in_path[0] else None
                path = in_path[1]
                cid = in_path[2] if len(in_path) >= 3 else None
            elif isinstance(in_path, dict):
                name = in_path.get('name', None)
                altname = os.path.basename(name) if name else None
                path = in_path.get('path')
                cid = in_path.get('cid', None)
            else:
                altname = None
                path = in_path
                cid = None

            path = fs.abspath(path)
            if not altname:
                altname = os.path.basename(path)

            # add attachment payload from file
            part: MIMEBase
            with open(path, 'rb') as file:
                if cid:
                    part = MIMEImage(file.read())
                else:
                    part = MIMEBase('application', 'octet-stream')
                    part.set_payload(file.read())

            if not cid:
                # MIMEImage already base64-encodes its payload and sets
                # Content-Transfer-Encoding; encoding again would add
                # the header a second time.
                encoders.encode_base64(part)

            if cid:
                part.add_header(
                    'Content-Disposition',
                    f'inline; filename={altname}',
                )
                part.add_header('Content-ID', f'<{cid}>')
            else:
                part.add_header(
                    'Content-Disposition',
                    f'attachment; filename={altname}',
                )
            msg.attach(part)

    def _make_message(self, body: _BodyType, **params: Any) \
                      -> MIMEMultipart:
        cs_header, cs_body = self._build_charsets(**params)
        part_text, part_html = self._build_body_parts(body, cs_body)
        msg = self._build_mime_structure(part_text, part_html, cs_body, **params)
        self._set_headers(msg, cs_header, **params)
        self._attach_body(msg, part_text, part_html, cs_body, **params)
        self._attach_files(msg, **params)
        return msg


def load(app: "App") -> None:
    app.handler.register(SMTPMailHandler)
