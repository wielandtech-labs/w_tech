"""requirements.txt is the compiled, fully pinned list the image installs.

These checks need no network: they catch a hand edit that left the two files
out of step, or a line without an exact version.
"""
import re
from pathlib import Path

from django.test import SimpleTestCase
from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parent.parent
PIN = re.compile(r'^([A-Za-z0-9_.\-]+)==(\S+)$')


def _name(name):
    return re.sub(r'[-_.]+', '-', name).lower()


def _requirement_lines(filename):
    lines = (line.strip() for line in (ROOT / filename).read_text().splitlines())
    return [line for line in lines if line and not line.startswith('#')]


class RequirementsTests(SimpleTestCase):
    def test_every_compiled_line_is_an_exact_pin(self):
        for line in _requirement_lines('requirements.txt'):
            self.assertRegex(line, PIN, f'requirements.txt: {line!r} is not pinned with ==')

    def test_every_direct_dependency_is_compiled_within_its_bounds(self):
        compiled = dict(PIN.match(line).groups() for line in _requirement_lines('requirements.txt'))
        compiled = {_name(name): version for name, version in compiled.items()}
        for line in _requirement_lines('requirements.in'):
            wanted = Requirement(line.split('#')[0].strip())
            version = compiled.get(_name(wanted.name))
            self.assertIsNotNone(
                version,
                f'{wanted.name} is in requirements.in but not in requirements.txt; '
                'run uv pip compile (see requirements.in)',
            )
            self.assertTrue(
                wanted.specifier.contains(version, prereleases=True),
                f'requirements.txt pins {wanted.name}=={version}, outside {wanted.specifier} '
                'from requirements.in',
            )
