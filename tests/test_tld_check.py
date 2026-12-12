from os import utime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from validate_email import tld_check, validate_email, validate_email_or_fail
from validate_email.exceptions import TLDNotFoundError

OPTIONS = dict(check_format=False, check_blacklist=False, check_dns=False,
               check_smtp=False)


@patch.object(tld_check, 'ENV_IGNORE_UPDATER', '1')
class TLDCheckTests(TestCase):
    def test_local_check(self):
        for domain in ('example.COM', 'shop.example.co.uk', 'example.рф',
                       'example.xn--p1ai', '[127.0.0.1]'):
            with self.subTest(domain=domain):
                self.assertTrue(validate_email(
                    'user@' + domain, check_tld=True, **OPTIONS))

    def test_optional_check(self):
        for domain in ('example.invalid', 'localhost', 'com'):
            with self.subTest(domain=domain):
                address = 'user@' + domain
                self.assertTrue(validate_email(address, **OPTIONS))
                self.assertFalse(validate_email(
                    address, check_tld=True, **OPTIONS))

    @patch('validate_email.validate_email.dns_check')
    def test_before_dns(self, dns):
        with self.assertRaises(TLDNotFoundError):
            validate_email_or_fail('user@example.invalid', check_tld=True)
        dns.assert_not_called()


class RefreshTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cache = Path(directory.name) / 'tlds.txt'
        self.data = tld_check.BUNDLED.read_bytes()
        for name, value in [('CACHE', self.cache), ('_next_refresh', 0),
                            ('_snapshot', tld_check._parse(self.data))]:
            patcher = patch.object(tld_check, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    @patch.object(tld_check, 'urlopen')
    def test_refresh_and_reuse(self, download):
        data = self.data + b'EXAMPLETLD\n'
        download.return_value.__enter__.return_value.read.return_value = data
        tld_check._refresh()
        self.assertEqual(self.cache.read_bytes(), data)
        self.assertIn('exampletld', tld_check._snapshot[1])
        tld_check._refresh()
        download.assert_called_once()

    @patch.object(tld_check, 'urlopen')
    def test_failed_refresh(self, download):
        self.cache.write_bytes(self.data)
        utime(self.cache, (0, 0))
        for result in (b'', b'html', self.data[:-100], OSError()):
            download.return_value.__enter__.return_value.read.side_effect = [
                result]
            with self.assertLogs(tld_check.LOGGER, 'WARNING'):
                tld_check._refresh()
            self.assertEqual(self.cache.read_bytes(), self.data)
            self.assertEqual(tld_check._snapshot, tld_check._parse(self.data))
