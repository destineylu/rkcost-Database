"""Release preflight must resolve both container image IDs and image tags."""
import json
from pathlib import Path
import runpy
from unittest import TestCase
from unittest.mock import patch

class ParityReleaseImageTests(TestCase):
    def setUp(self):
        self.module=runpy.run_path(str(Path(__file__).resolve().parents[2]/'scripts/deployment/parity_release.py'))

    def test_container_resolves_its_image_not_container_id(self):
        with patch('subprocess.check_output',return_value=json.dumps([{'Image':'sha256:application','Id':'container-id'}])):
            self.assertEqual(self.module['image']('candidate-container'),'sha256:application')

    def test_image_tag_resolves_id_without_container_only_field(self):
        with patch('subprocess.check_output',return_value=json.dumps([{'Id':'sha256:application'}])):
            self.assertEqual(self.module['image']('candidate:image'),'sha256:application')
