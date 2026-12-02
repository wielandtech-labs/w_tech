"""Make the database match the post files in blog/posts/.

Runs at every pod start, after `migrate`. It never fails the start: a bad
file is reported and skipped (the test suite rejects bad files before an
image is built). Posts written in the admin (no `source`) are never touched.
"""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from blog.models import Post
from blog.post_files import AUTHOR, POSTS_DIR, PostFileError, parse, post_files

FIELDS = ('title', 'slug', 'publish', 'status', 'body')


class Command(BaseCommand):
    help = 'Create or update blog posts from the Markdown files in blog/posts/.'

    def add_arguments(self, parser):
        parser.add_argument('--dir', default=POSTS_DIR, help='posts directory')

    def handle(self, *args, **options):
        paths = post_files(options['dir'])
        counts = {'created': 0, 'updated': 0, 'unchanged': 0, 'skipped': 0}
        for path in paths:
            try:
                counts[self.sync(parse(path))] += 1
            # Anything else too (a bad encoding, a DB hiccup, a concurrent
            # replica creating the same post): the site must still start.
            except Exception as exc:  # noqa: BLE001
                counts['skipped'] += 1
                self.stderr.write(f'sync_posts: skipped {path.name}: {exc}')

        # A deleted file unpublishes its post rather than deleting it, so its
        # comments and likes survive. A file that failed to parse still
        # exists, so its post stays as it was.
        try:
            unpublished = (Post.objects.filter(source__isnull=False, status=Post.Status.PUBLISHED)
                           .exclude(source__in=[p.name for p in paths])
                           .update(status=Post.Status.DRAFT))
        except Exception as exc:  # noqa: BLE001
            unpublished = 0
            self.stderr.write(f'sync_posts: unpublishing removed posts failed: {exc}')

        self.stdout.write('sync_posts: ' + ', '.join(f'{v} {k}' for k, v in counts.items())
                          + f', {unpublished} unpublished')

    def sync(self, pf):
        post = Post.objects.filter(source=pf.source).first()
        if post is None and Post.objects.filter(slug=pf.slug, source__isnull=True).exists():
            raise PostFileError(f'slug {pf.slug!r} belongs to a post written in the admin')

        author = self.author()
        wanted = {f: getattr(pf, f) for f in FIELDS}
        if post is not None:
            same = (all(getattr(post, f) == v for f, v in wanted.items())
                    and post.author_id == author.id
                    and set(post.tags.names()) == set(pf.tags))
            if same:
                # Saving would also log a new "blogged" activity, so don't.
                return 'unchanged'

        with transaction.atomic():
            created = post is None
            if created:
                post = Post(source=pf.source)
            for f, v in wanted.items():
                setattr(post, f, v)
            post.author = author
            post.save()
            post.tags.set(pf.tags, clear=True)
        return 'created' if created else 'updated'

    @staticmethod
    def author():
        # Review apps and dev start from an empty database: create the author
        # there, with no usable password.
        user, created = get_user_model().objects.get_or_create(username=AUTHOR)
        if created:
            user.set_unusable_password()
            user.save(update_fields=['password'])
        return user
