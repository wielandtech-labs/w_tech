import unittest

from django.db import connection
from django.test import TestCase, Client, override_settings
from django.contrib.auth.models import User
from django.urls import reverse
from .models import Post, Comment
from .forms import CommentForm, EmailPostForm, SearchForm
from django.utils import timezone
from taggit.models import Tag

class BlogModelTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='john', password='12345')
        self.post = Post.objects.create(
            title='Test Post',
            slug='test-post',
            author=self.user,
            body='Body content',
            publish=timezone.now(),
            status=Post.Status.PUBLISHED,
        )

    def test_post_str(self):
        self.assertEqual(str(self.post), 'Test Post')

    def test_post_absolute_url(self):
        url = self.post.get_absolute_url()
        self.assertIn('/test-post', url)

    def test_comment_defaults(self):
        comment = Comment.objects.create(
            post=self.post,
            user=self.user,
            name='Alice',
            email='alice@example.com',
            body='Nice post!'
        )
        self.assertTrue(comment.active)
        self.assertEqual(str(comment), f'Comment by Alice on {self.post}')


class BlogFormTests(TestCase):
    def test_valid_email_post_form(self):
        form_data = {
            'name': 'John',
            'email': 'john@example.com',
            'to': 'jane@example.com',
            'comments': 'Check this out!',
        }
        form = EmailPostForm(data=form_data)
        self.assertTrue(form.is_valid())

    def test_invalid_email_post_form(self):
        form = EmailPostForm(data={})
        self.assertFalse(form.is_valid())

    def test_search_form(self):
        form = SearchForm(data={'query': 'django'})
        self.assertTrue(form.is_valid())

    def test_comment_form(self):
        form = CommentForm(data={'body': 'This is a comment'})
        self.assertTrue(form.is_valid())


class BlogViewTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(username='john', password='12345')
        self.post = Post.objects.create(
            title='Sample Post',
            slug='sample-post',
            author=self.user,
            body='Some content here',
            publish=timezone.now(),
            status=Post.Status.PUBLISHED
        )

    def test_post_list_view(self):
        resp = self.client.get(reverse('blog:post_list'))
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, 'blog/post/list.html')

    def test_post_detail_view(self):
        url = self.post.get_absolute_url()
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, 'blog/post/detail.html')

    @unittest.skipIf(connection.vendor == 'sqlite',
                     'post_search uses Postgres full-text search (SearchRank/ts_rank)')
    def test_post_search_view(self):
        resp = self.client.get(reverse('blog:post_search'), {'query': 'Sample'})
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, 'blog/post/search.html')

    def test_anonymous_comment_post_redirects_to_login(self):
        url = self.post.get_absolute_url()
        resp = self.client.post(url, {'body': 'Hello'})
        self.assertRedirects(resp, f"{reverse('login')}?next={url}",
                             fetch_redirect_response=False)
        self.assertFalse(Comment.objects.exists())

    def test_authenticated_comment_post_saves(self):
        url = self.post.get_absolute_url()
        self.client.login(username='john', password='12345')
        resp = self.client.post(url, {'body': 'Hello'})
        self.assertRedirects(resp, url, fetch_redirect_response=False)
        comment = Comment.objects.get()
        self.assertEqual(comment.user, self.user)
        self.assertEqual(comment.body, 'Hello')

    def test_post_share_view_get(self):
        url = reverse('blog:post_share', args=[self.post.id])
        self.client.login(username='john', password='12345')
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, 'blog/post/share.html')

    def test_post_like_ajax(self):
        self.client.login(username='john', password='12345')
        resp = self.client.post(reverse('blog:like_post'), {
            'id': self.post.id,
            'action': 'like'
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertJSONEqual(str(resp.content, encoding='utf8'), {'status': 'ok'})


class FeedTests(TestCase):
    def test_latest_posts_feed(self):
        user = User.objects.create_user(username='john', password='12345')
        Post.objects.create(
            title='New post',
            slug='new-post',
            author=user,
            body='Body text',
            publish=timezone.now(),
            status=Post.Status.PUBLISHED
        )
        resp = self.client.get(reverse('blog:post_feed'))
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b'New post', resp.content)


class BlogTemplateTagTests(TestCase):
    def test_fenced_code_block_renders_highlighted(self):
        from .templatetags.blog_tags import markdown_format
        html = markdown_format('```python\nprint("hi")\n```')
        self.assertIn('class="codehilite"', html)
        self.assertIn('<pre>', html)
        # The literal fences must not leak through as text.
        self.assertNotIn('```', html)

    def test_inline_code_renders(self):
        from .templatetags.blog_tags import markdown_format
        html = markdown_format('Use `pip install` to install.')
        self.assertIn('<code>pip install</code>', html)


@override_settings(ALLOWED_HOSTS=["raphaelwieland.com", "testserver"])
class BlogSeoTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='seo', password='x')
        self.post = Post.objects.create(
            title='Exposing </script> my homelab', slug='exposing', author=self.user,
            body='# Heading\n\nWireGuard tunnels **make** remote access easy. ' + 'word ' * 60
                 + '\n\n```\ncode block\n```',
            status=Post.Status.PUBLISHED,
        )
        self.post.tags.add('homelab')

    def test_detail_has_description_og_article_and_safe_jsonld(self):
        import json
        import re

        html = self.client.get(self.post.get_absolute_url(), HTTP_HOST='raphaelwieland.com').content.decode()
        desc = re.search(r'<meta name="description" content="([^"]*)"', html).group(1)
        self.assertTrue(desc.startswith('WireGuard tunnels make remote access easy.'))
        self.assertLessEqual(len(desc), 160)
        self.assertNotIn('Heading', desc)
        self.assertIn('<meta property="og:type" content="article">', html)
        self.assertIn('article:published_time', html)
        blob = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S).group(1)
        self.assertNotIn('</script>', blob)
        data = json.loads(blob)
        self.assertEqual(data['@type'], 'BlogPosting')
        self.assertEqual(data['headline'], 'Exposing </script> my homelab')
        self.assertEqual(data['keywords'], ['homelab'])

    def test_plain_summary_short_text_untouched(self):
        from blog.templatetags.blog_tags import plain_summary

        self.assertEqual(plain_summary('Hello *world*.'), 'Hello world.')

    def test_plain_summary_unescapes_entities(self):
        from blog.templatetags.blog_tags import plain_summary

        # Autoescape runs on output; the filter must not pre-escape "&".
        self.assertEqual(plain_summary('Tom & Jerry'), 'Tom & Jerry')

    def test_reading_time(self):
        from blog.templatetags.blog_tags import reading_time

        self.assertEqual(reading_time(''), 1)
        self.assertEqual(reading_time(None), 1)
        self.assertEqual(reading_time('word ' * 50), 1)
        self.assertEqual(reading_time('word ' * 200), 1)
        self.assertEqual(reading_time('word ' * 201), 2)
        self.assertEqual(reading_time('word ' * 800), 4)


class SyncPostsTests(TestCase):
    """blog/posts/*.md -> Post rows (the sync_posts command)."""

    POST = (
        '---\n'
        'title: {title}\n'
        'slug: file-post\n'
        'publish: 2026-12-02T12:00:00-08:00\n'
        'tags: Homelab, Security\n'
        '---\n'
        'Hello **world**.\n'
    )

    def setUp(self):
        import tempfile
        from pathlib import Path
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def write(self, name, text):
        (self.dir / name).write_text(text, encoding='utf-8')

    def sync(self):
        from io import StringIO
        from django.core.management import call_command
        out, err = StringIO(), StringIO()
        call_command('sync_posts', dir=self.dir, stdout=out, stderr=err)
        return out.getvalue(), err.getvalue()

    def test_repo_post_files_are_valid(self):
        # The build gate: a malformed post fails the tests, not the pod start.
        from blog.post_files import parse, post_files
        posts = [parse(p) for p in post_files()]
        self.assertTrue(posts)
        slugs = [p.slug for p in posts]
        self.assertEqual(len(slugs), len(set(slugs)), 'duplicate slugs')

    def test_creates_then_leaves_unchanged_post_alone(self):
        from actions.models import Action
        self.write('2026-12-02-file-post.md', self.POST.format(title='First'))
        out, err = self.sync()
        self.assertIn('1 created', out)
        self.assertEqual(err, '')
        post = Post.objects.get(source='2026-12-02-file-post.md')
        self.assertEqual(post.title, 'First')
        self.assertEqual(post.status, Post.Status.PUBLISHED)
        self.assertEqual(post.author.username, 'wielandtech')
        self.assertFalse(post.author.has_usable_password())
        self.assertEqual(sorted(post.tags.names()), ['Homelab', 'Security'])
        self.assertEqual(post.publish.isoformat(), '2026-12-02T20:00:00+00:00')
        actions = Action.objects.count()

        out, _ = self.sync()
        self.assertIn('1 unchanged', out)
        self.assertEqual(Action.objects.count(), actions)

    def test_updates_changed_file(self):
        self.write('p.md', self.POST.format(title='First'))
        self.sync()
        self.write('p.md', self.POST.format(title='Second').replace('Homelab, ', ''))
        out, _ = self.sync()
        self.assertIn('1 updated', out)
        post = Post.objects.get(source='p.md')
        self.assertEqual(post.title, 'Second')
        self.assertEqual(list(post.tags.names()), ['Security'])
        self.assertEqual(Post.objects.count(), 1)

    def test_deleted_file_unpublishes(self):
        self.write('p.md', self.POST.format(title='First'))
        self.sync()
        (self.dir / 'p.md').unlink()
        out, _ = self.sync()
        self.assertIn('1 unpublished', out)
        self.assertEqual(Post.objects.get(source='p.md').status, Post.Status.DRAFT)

    def test_bad_file_is_skipped_and_its_post_kept(self):
        self.write('p.md', self.POST.format(title='First'))
        self.sync()
        self.write('p.md', 'no front matter\n')
        out, err = self.sync()
        self.assertIn('1 skipped', out)
        self.assertIn('skipped p.md', err)
        self.assertIn('0 unpublished', out)
        self.assertEqual(Post.objects.get(source='p.md').status, Post.Status.PUBLISHED)

    def test_admin_post_with_other_publish_time_is_not_taken_over(self):
        user = User.objects.create_user(username='admin-author', password='x')
        Post.objects.create(title='Admin', slug='file-post', author=user, body='mine')
        self.write('p.md', self.POST.format(title='First'))
        out, err = self.sync()
        self.assertIn('1 skipped', out)
        self.assertIn('written in the admin', err)
        self.assertEqual(Post.objects.get(slug='file-post').body, 'mine')

    def test_admin_post_with_same_publish_time_is_adopted(self):
        import datetime
        from actions.models import Action
        user = User.objects.create_user(username='wielandtech', password='x')
        publish = datetime.datetime(2026, 12, 2, 20, 0, tzinfo=datetime.timezone.utc)
        post = Post.objects.create(title='Old title', slug='file-post', author=user,
                                   body='Hello **world**.\r\n', publish=publish)
        post.users_like.add(user)
        Comment.objects.create(post=post, user=user, name='A', email='a@example.com', body='hi')
        actions = Action.objects.count()

        self.write('p.md', self.POST.format(title='First'))
        out, err = self.sync()
        self.assertIn('1 adopted', out)
        self.assertEqual(err, '')
        post.refresh_from_db()
        self.assertEqual((post.source, post.title, post.body), ('p.md', 'First', 'Hello **world**.\n'))
        self.assertEqual(post.total_likes, 1)
        self.assertEqual(post.comments.count(), 1)
        self.assertEqual(Post.objects.count(), 1)
        self.assertEqual(Action.objects.count(), actions)  # no new "blogged"
        out, _ = self.sync()
        self.assertIn('1 unchanged', out)

    def test_edit_logs_no_activity(self):
        from actions.models import Action
        self.write('p.md', self.POST.format(title='First'))
        self.sync()
        actions = Action.objects.count()
        self.write('p.md', self.POST.format(title='Second'))
        self.sync()
        self.assertEqual(Action.objects.count(), actions)

    def test_parse_keeps_quotes_and_indent(self):
        from blog.post_files import parse
        text = self.POST.format(title="Writing 'Hello'").replace(
            'Hello **world**.', '    $ indented code\n\nText.')
        self.write('p.md', text)
        pf = parse(self.dir / 'p.md')
        self.assertEqual(pf.title, "Writing 'Hello'")
        self.assertTrue(pf.body.startswith('    $ indented code'))
        self.write('p.md', self.POST.format(title='"Quoted"'))
        self.assertEqual(parse(self.dir / 'p.md').title, 'Quoted')

    def test_unreadable_file_does_not_fail_the_command(self):
        self.write('good.md', self.POST.format(title='Good'))
        (self.dir / 'bad.md').write_bytes(b'---\ntitle: caf\xe9\n')
        out, err = self.sync()
        self.assertIn('1 created', out)
        self.assertIn('skipped bad.md', err)

    def test_parse_rejects_bad_front_matter(self):
        from blog.post_files import PostFileError, parse
        cases = {
            'missing title': self.POST.format(title=''),
            'unknown key': self.POST.format(title='x').replace('tags:', 'author: me\ntagz:'),
            'bad status': self.POST.format(title='x').replace('---\nHello', 'status: live\n---\nHello'),
            'bad date': self.POST.format(title='x').replace('2026-12-02T12', 'Dec 2 12'),
            'bad slug': self.POST.format(title='x').replace('file-post', 'File Post'),
            'no closing': self.POST.format(title='x').replace('---\nHello', 'Hello'),
        }
        for name, text in cases.items():
            with self.subTest(name):
                self.write('p.md', text)
                with self.assertRaises(PostFileError):
                    parse(self.dir / 'p.md')
