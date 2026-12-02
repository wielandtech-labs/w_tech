# Blog posts

Each `.md` file here (except this one) is a blog post. At every pod start,
`python manage.py sync_posts` (run after `migrate`) makes the database match
these files, so **merging a post to `main` publishes it**. Read it on the PR's
review app first.

Name files `YYYY-MM-DD-<slug>.md`. The file name is the post's identity: renaming
a file unpublishes the old post and creates a new one, and the old post's
comments and likes stay with the old one. Don't rename a published post.

```
---
title: Counting the CVEs in My Homelab with Trivy
slug: counting-cves-with-trivy
publish: 2026-12-02T12:00:00-08:00
tags: DevOps, Homelab, Security
status: published
---
Body in Markdown (fenced code blocks work).
```

- `title`, `slug` and `publish` are required. `publish` is an ISO date; give
  it a UTC offset, or it's read as UTC. The post URL uses its date.
- `tags` is comma-separated. `status` is `published` (default) or `draft`.
  Posts are by `wielandtech` (created without a password where it's missing,
  e.g. on review apps).
- Deleting a file sets its post to draft; comments and likes are kept.
- Posts written in the Django admin are left alone, with one exception: a
  file with an admin post's slug **and** exact publish time takes that post
  over (same row, so its URL, comments and likes stay). That is how the posts
  written before this folder existed moved in. Any other slug clash is refused.
- Edits made in the admin to a post from a file are overwritten at the next
  pod start: edit the file instead. Edits don't add a "blogged" activity; only
  a new post does.
- `blog/tests.py` parses every file here, so a malformed post fails the image
  build instead of reaching production. At runtime a bad file is skipped with
  an error in the pod log; it never stops the site from starting.
