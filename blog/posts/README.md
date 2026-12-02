# Blog posts

Each `.md` file here (except this one) is a blog post. At every pod start,
`python manage.py sync_posts` (run after `migrate`) makes the database match
these files, so **merging a post to `main` publishes it**. Read it on the PR's
review app first.

Name files `YYYY-MM-DD-<slug>.md`. The file name is the post's identity: renaming
a file unpublishes the old post and creates a new one.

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
  `author` is a username (default `wielandtech`).
- Deleting a file sets its post to draft; comments and likes are kept.
- Posts written in the Django admin are never touched, and a file can't take
  an admin post's slug. Edits made in the admin to a post from a file are
  overwritten at the next pod start: edit the file instead.
- `blog/tests.py` parses every file here, so a malformed post fails the image
  build instead of reaching production.
