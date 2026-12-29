"""What "Copy problem details" takes out. Every address and every ID here is made up."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'app'))
import studio  # noqa: E402

STEAM = 0x0110000100000000


class Scrub(unittest.TestCase):
    def test_ipv6(self):
        for x in ('2001:db8::1', '2001:0db8:0000:0000:0000:ff00:0042:8329', 'fe80::1ff:fe23:4567:890a%eth0', 'fe80::1%12', '2001:DB8::A', '::ffff:192.0.2.7', 'fd00::', '2001:db8:1:2:3:4:5:6'):
            for text in ('no answer from %s', 'no answer from %s.', '%s: refused', '[%s]:443 refused', "('%s', 443, 0, 0)", '%s', 'peer=%s,', 'http://[%s]:80/x'):
                with self.subTest(text % x):
                    left = studio.scrub(text % x)
                    self.assertIn('[address]', left)
                    self.assertNotIn(x.partition('%')[0].lower(), left.lower())
                    self.assertNotRegex(left, r'[0-9a-fA-F]+:[0-9a-fA-F:]|ff00|890a|192')

    def test_the_sentence_stays(self):
        self.assertEqual(studio.scrub('2001:db8::1: refused'), '[address]: refused')
        self.assertEqual(studio.scrub('from fe80::1%eth0. Then'), 'from [address]. Then')

    def test_what_is_no_address(self):
        for x in ('12:34:56 started', '2026-12-29 14:35:07 stopped', 'x[::2] and x[1::3] and x[::-1]', 'std::vector', 'File "a.py", line 12: x', 'a:b', '::1 is this PC', '3:07:15.250', '10:20:30:40 of the video'):
            with self.subTest(x):
                self.assertEqual(studio.scrub(x), x)

    def test_ipv4_as_before(self):
        self.assertEqual(studio.scrub('192.0.2.7:27960 left'), '[address] left')

    def test_every_steam_id_there_can_be(self):
        for x in (STEAM, 7656120 * 10 ** 10 - 1, 7656120 * 10 ** 10, STEAM + (1 << 32) - 1):
            self.assertEqual(studio.scrub('id %d.' % x), 'id [steam id].')
        self.assertEqual(studio.scrub('U:1:4294967295 STEAM_0:1:2147483647'), '[steam id] [steam id]')


if __name__ == '__main__':
    unittest.main()
