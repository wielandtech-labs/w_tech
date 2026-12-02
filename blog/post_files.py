"""Parse the blog posts kept as Markdown files in blog/posts/ (see README.md there).

Each file starts with a front-matter block of `key: value` lines:

    ---
    title: Counting the CVEs in My Homelab with Trivy
    slug: counting-cves-with-trivy
    publish: 2026-12-02T12:00:00-08:00
    tags: DevOps, Homelab, Security
    status: published
    ---
    Body in Markdown...
"""
import datetime
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.utils import timezone
from django.utils.text import slugify

POSTS_DIR = Path(settings.BASE_DIR) / 'blog' / 'posts'
AUTHOR = 'wielandtech'
KEYS = {'title', 'slug', 'publish', 'tags', 'status'}
STATUSES = {'published', 'draft'}


class PostFileError(ValueError):
    pass


@dataclass
class PostFile:
    source: str
    title: str
    slug: str
    publish: datetime.datetime
    tags: list
    status: str
    body: str


def post_files(directory=POSTS_DIR):
    """Every post file, sorted. README.md documents the folder; it's no post."""
    return sorted(p for p in Path(directory).glob('*.md') if p.name != 'README.md')


def parse(path):
    path = Path(path)
    lines = path.read_text(encoding='utf-8').split('\n')
    if not lines or lines[0].strip() != '---':
        raise PostFileError(f'{path.name}: must start with a --- front-matter line')
    try:
        end = next(i for i, line in enumerate(lines[1:], 1) if line.strip() == '---')
    except StopIteration:
        raise PostFileError(f'{path.name}: front matter has no closing ---') from None

    meta = {}
    for line in lines[1:end]:
        if not line.strip():
            continue
        key, sep, value = line.partition(':')
        key = key.strip()
        if not sep or key not in KEYS:
            raise PostFileError(f'{path.name}: bad front-matter line {line!r}')
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in '"\'':
            value = value[1:-1]
        meta[key] = value

    for key in ('title', 'slug', 'publish'):
        if not meta.get(key):
            raise PostFileError(f'{path.name}: missing {key}')
    if meta['slug'] != slugify(meta['slug']):
        raise PostFileError(f'{path.name}: slug {meta["slug"]!r} is not a valid slug')
    status = meta.get('status', 'published')
    if status not in STATUSES:
        raise PostFileError(f'{path.name}: status must be one of {sorted(STATUSES)}')
    try:
        publish = datetime.datetime.fromisoformat(meta['publish'])
    except ValueError:
        raise PostFileError(f'{path.name}: publish {meta["publish"]!r} is not an ISO date') from None
    if timezone.is_naive(publish):
        publish = timezone.make_aware(publish)
    # Strip blank lines only: a leading indented code block keeps its indent.
    body = '\n'.join(lines[end + 1:]).strip('\n').rstrip() + '\n'
    if not body.strip():
        raise PostFileError(f'{path.name}: body is empty')

    return PostFile(
        source=path.name,
        title=meta['title'],
        slug=meta['slug'],
        publish=publish,
        tags=[t.strip() for t in meta.get('tags', '').split(',') if t.strip()],
        status=status,
        body=body,
    )
