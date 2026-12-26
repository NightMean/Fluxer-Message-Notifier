import smtplib
import unittest
from unittest import mock

from fluxer_notifier.mailer import DELIVERY_TIMEOUT, SmtpMailer
from tests.helpers import make_config


class SmtpMailerTest(unittest.TestCase):
    def test_accepted_email_is_not_reported_as_failed(self):
        """A failure here would send the same digest again at every poll."""
        mailer = SmtpMailer(make_config())
        with mock.patch("smtplib.SMTP") as smtp_class:
            smtp = smtp_class.return_value
            smtp.quit.side_effect = smtplib.SMTPResponseException(451, b"busy")
            smtp.send_message.side_effect = lambda _msg: (
                smtp.sock.settimeout.assert_called_with(DELIVERY_TIMEOUT) or {}
            )
            mailer.send(mailer.new_message("Subject", "text"))
        smtp.send_message.assert_called_once()
        smtp.close.assert_called_once()
