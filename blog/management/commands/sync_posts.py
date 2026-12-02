"""Make the database match the post files in blog/posts/.

Runs at every pod start, after `migrate`. It never fails the start: a bad
file is reported and skipped (the test suite rejects bad files before an
image is built). Posts written in the admin (no `source`) are never touched,
except that a file with an admin post's slug and exact publish time adopts it.
"""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from blog.models import Post
from blog.post_files import AUTHOR, POSTS_DIR, PostFileError, parse, post_files

FIELDS = ('title', 'slug', 'publish', 'status', 'body')


class Command(BaseCommand):
    help = 'Create or update blog posts from the Markdown files in blog/posts/.'

    def add_arguments(self, parser):
        parser.add_argument('--dir', default=POSTS_DIR, help='posts directory')

    def handle(self, *args, **options):
        paths = post_files(options['dir'])
        counts = {'created': 0, 'adopted': 0, 'updated': 0, 'unchanged': 0, 'skipped': 0}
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
        adopted = False
        if post is None:
            admin_post = Post.objects.filter(slug=pf.slug, source__isnull=True).first()
            if admin_post is not None:
                # A file with an admin post's slug and exact publish time
                # takes that post over (same row: URL, comments, likes stay).
                # Any other clash is refused.
                if admin_post.publish != pf.publish:
                    raise PostFileError(f'slug {pf.slug!r} belongs to a post written in the admin '
                                        f'(published {admin_post.publish.isoformat()})')
                post, adopted = admin_post, True

        author = self.author()
        wanted = {f: getattr(pf, f) for f in FIELDS}
        wanted['author'] = author

        if post is None:
            with transaction.atomic():
                post = Post(source=pf.source, **wanted)
                post.save()  # logs the one "blogged" activity
                post.tags.set(pf.tags, clear=True)
            return 'created'

        changed = {f: v for f, v in wanted.items() if getattr(post, f) != v}
        tags_changed = set(post.tags.names()) != set(pf.tags)
        if not (changed or tags_changed or adopted):
            return 'unchanged'
        with transaction.atomic():
            # update(), not save(): save() logs a "blogged" activity, which
            # an edit (or a restart) shouldn't.
            Post.objects.filter(pk=post.pk).update(source=pf.source, updated=timezone.now(), **changed)
            if tags_changed:
                post.tags.set(pf.tags, clear=True)
        return 'adopted' if adopted else 'updated'

    @staticmethod
    def author():
        # Review apps and dev start from an empty database: create the author
        # there, with no usable password.
        user, created = get_user_model().objects.get_or_create(username=AUTHOR)
        if created:
            user.set_unusable_password()
            user.save(update_fields=['password'])
        return user
