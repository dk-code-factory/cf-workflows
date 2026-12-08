"""Tests that require the real agent-workflow engine."""
from test_public_reply_image import *
import os
from pathlib import Path
import unittest
from scripts import public_reply_image as image
import test_public_reply_image as _offline

@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_REPLY_FULL_IMAGE_OUTPUT'),
                     'explicit bounded offline image producer component inputs required')
class ReplyFullImageProduction(unittest.TestCase):
    def test_actual_offline_producer_and_six_content_receipt(self):
        # This component is explicit and never selected by pure fixture checks.
        directory=Path(os.environ['CF_REPLY_FULL_IMAGE_OUTPUT'])
        value=image.produce(directory)
        receipt=directory/image.RECEIPT
        self.assertEqual(image.read_receipt(receipt,image.sha(receipt.read_bytes())),value)
        self.assertEqual(len(value['content_files']),6)
        self.assertEqual(value['network'],'none')
        self.assertIs(value['transport_executed'],False)
