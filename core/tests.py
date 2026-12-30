import threading
import requests
from django.core.cache import cache
from django.test import Client, TestCase, SimpleTestCase, override_settings
from django.urls import reverse
from unittest import mock
from core.views import (
    AVAILABILITY_DAILY_QUERY, CLUSTER_QUERIES, PROJECT_DAILY_QUERY,
    PROJECT_QUERIES, PROJECTS, WEATHER_HUMIDITY_SERIES, WEATHER_PRESSURE_SERIES,
)
from core.sitemaps import StaticViewSitemap
from core.redis_client import RedisClient


class HomepageViewTests(TestCase):
    def test_homepage_status_code(self):
        response = self.client.get(reverse('core:core_home'))
        self.assertEqual(response.status_code, 200)

    def test_homepage_template_used(self):
        response = self.client.get(reverse('core:core_home'))
        self.assertTemplateUsed(response, 'core/index.html')

    def test_personal_host_links_to_portfolio(self):
        response = self.client.get('/', HTTP_HOST='raphaelwieland.com')
        self.assertTemplateUsed(response, 'core/index.html')
        self.assertContains(response, 'https://wielandtech.com/')

    def test_projects_list_idea_to_loan_between_warn_index_and_r12d(self):
        html = self.client.get(reverse('core:core_home')).content.decode()
        link = '<a href="https://ideatoloan.com/" target="_blank">Idea to Loan</a>'
        self.assertIn(link, html)
        projects = html[html.index('id="projects"'):]
        hrefs = [projects.index(h) for h in ('https://warnindex.com/', link, 'https://r12d.ch/')]
        self.assertEqual(hrefs, sorted(hrefs))
        # Directly after WARN Index: no other entry in between.
        self.assertEqual(projects[hrefs[0]:hrefs[1]].count('class="job"'), 1)


class SocialPageTests(TestCase):
    def test_lists_profiles(self):
        response = self.client.get(reverse('core:social'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'https://www.linkedin.com/in/raphael-wieland/')
        self.assertContains(response, 'https://github.com/wielandtech')

    def test_footer_links_to_social_and_contact(self):
        response = self.client.get(reverse('core:core_home'))
        self.assertContains(response, f'<a href="{reverse("core:social")}">Social</a>')
        self.assertContains(response, f'<a href="{reverse("core:contact")}">Contact</a>')


class PrivacyPageTests(TestCase):
    def test_renders_policy(self):
        response = self.client.get(reverse('core:privacy'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Journal health sync')
        self.assertContains(response, 'Limited Use')

    def test_not_linked_or_listed(self):
        url = reverse('core:privacy')
        self.assertNotContains(self.client.get(reverse('core:core_home')), f'href="{url}"')
        self.assertNotIn('core:privacy', StaticViewSitemap().items())


class HealthSyncPageTests(TestCase):
    def test_lives_under_its_own_path_and_links_both_policies(self):
        self.assertEqual(reverse('core:privacy'), '/health-sync/privacy/')
        self.assertEqual(reverse('core:terms'), '/health-sync/terms/')
        response = self.client.get(reverse('core:health_sync'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'href="/health-sync/privacy/"')
        self.assertContains(response, 'href="/health-sync/terms/"')

    def test_site_root_has_no_policy_pages(self):
        self.assertEqual(self.client.get('/privacy/').status_code, 404)
        self.assertEqual(self.client.get('/terms/').status_code, 404)
        self.assertNotIn('core:health_sync', StaticViewSitemap().items())


class TermsPageTests(TestCase):
    def test_renders_terms_and_links_privacy(self):
        response = self.client.get(reverse('core:terms'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Terms of Service')
        self.assertContains(response, f'href="{reverse("core:privacy")}"')

    def test_not_linked_or_listed(self):
        url = reverse('core:terms')
        self.assertNotContains(self.client.get(reverse('core:core_home')), f'href="{url}"')
        self.assertNotIn('core:terms', StaticViewSitemap().items())


class SiteDomainTests(TestCase):
    def test_site_points_at_personal_domain(self):
        # Sitemap and password-reset links are built from this domain.
        from django.contrib.sites.models import Site
        self.assertEqual(Site.objects.get_current().domain, 'raphaelwieland.com')


class StaticViewSitemapTests(SimpleTestCase):
    def setUp(self):
        self.sitemap = StaticViewSitemap()

    def test_items(self):
        items = self.sitemap.items()
        self.assertEqual(items[0], 'core:core_home')
        self.assertIn('blog:post_list', items)

    def test_location(self):
        self.assertEqual(self.sitemap.location('core:core_home'), '/')


class RedisClientTests(TestCase):
    @mock.patch('core.redis_client.settings')
    @mock.patch('core.redis_client.Redis')
    def test_get_instance_creates_singleton(self, mock_redis_class, mock_settings):
        mock_settings.REDIS_HOST = 'localhost'
        mock_settings.REDIS_PORT = 6379
        mock_settings.REDIS_DB = 0

        # Reset instance for test isolation
        RedisClient._instance = None

        instance1 = RedisClient.get_instance()
        instance2 = RedisClient.get_instance()

        self.assertIs(instance1, instance2)
        mock_redis_class.assert_called_once_with(
            host='localhost', port=6379, db=0, decode_responses=True
        )


LOCMEM_CACHE = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}


def _prom_response(value):
    response = mock.Mock()
    response.raise_for_status.return_value = None
    result = [] if value is None else [{'metric': {}, 'value': [0, str(value)]}]
    response.json.return_value = {'status': 'success', 'data': {'result': result}}
    return response


def _prom_range_response(values):
    response = mock.Mock()
    response.raise_for_status.return_value = None
    result = [] if values is None else [{'metric': {}, 'values': [[i * 86400, str(v)] for i, v in enumerate(values)]}]
    response.json.return_value = {'status': 'success', 'data': {'result': result}}
    return response


@override_settings(CACHES=LOCMEM_CACHE)
class ClusterMetricsViewTests(TestCase):
    SAMPLES = {
        'cpu_percent': 31.234,
        'cpu_cores': 18,
        'mem_used_bytes': 26 * 2**30,
        'mem_total_bytes': 46.3 * 2**30,
        'availability_percent': 99.97749,
        'probed_services': 18,
        'nodes': 4,
        'nodes_ready': 4,
        'uptime_seconds': 205430,
        'pods_running': 145,
        'deployments_total': 82,
        'deployments_healthy': 81,
        'requests_per_second': 1.948,
        'latency_p99_seconds': 0.0996,
        'error_percent': 0.0412,
        'db_size_bytes': 369584143,
        'db_count': 21,
    }

    def setUp(self):
        cache.clear()
        self.url = reverse('core:cluster_metrics')

    DAILY = [100, 99.97957, 100, 99.59150]

    # What each project query returns for every project
    PROJECT_SAMPLES = {
        'project_availability': 99.97749,
        'project_requests': 5830.26,
        'project_latency': 0.0431,
        'project_errors': 0.0412,
        'project_memory': 34.2285,
        'project_daily': [100, 99.97957],
    }

    def _fake_project_get(self, query, samples):
        """The response to a project query, or None if it isn't one."""
        labels = {**{key: label for key, (label, _) in PROJECT_QUERIES.items()}, 'project_daily': 'target'}
        by_query = {**{q: key for key, (_, q) in PROJECT_QUERIES.items()}, PROJECT_DAILY_QUERY: 'project_daily'}
        if query not in by_query:
            return None
        key = by_query[query]
        sample = samples[key]
        if isinstance(sample, Exception):
            raise sample
        column = ('target', 'service', 'namespace').index(labels[key])
        response = mock.Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {'data': {'result': [] if sample is None else [
            {'metric': {labels[key]: project[column]},
             'value': [0, str(sample)],
             'values': [[0, str(v)] for v in sample] if isinstance(sample, list) else []}
            for project in PROJECTS.values()
        ]}}
        return response

    def _fake_get(self, overrides=None):
        overrides = dict(overrides or {})
        project_samples = {k: overrides.pop(k, v) for k, v in self.PROJECT_SAMPLES.items()}
        samples = {**self.SAMPLES, 'availability_daily': self.DAILY, **overrides}
        daily = samples.pop('availability_daily')
        by_query = {CLUSTER_QUERIES[k]: v for k, v in samples.items()}

        def fake_get(url, params, timeout):
            project_response = self._fake_project_get(params['query'], project_samples)
            if project_response:
                return project_response
            if url.endswith('/query_range'):
                if isinstance(daily, Exception):
                    raise daily
                return _prom_range_response(daily)
            value = by_query[params['query']]
            if isinstance(value, Exception):
                raise value
            return _prom_response(value)
        return fake_get

    def test_happy_path_shapes_and_rounds(self):
        with mock.patch('core.views.requests.get', side_effect=self._fake_get()):
            data = self.client.get(self.url).json()

        self.assertEqual(data['status'], 'ok')
        self.assertEqual(data['errors'], [])
        self.assertEqual(data['cpu'], {'percentage': 31.2, 'total_cores': 18, 'description': 'CPU Utilization'})
        self.assertEqual(data['memory']['used_gb'], 26.0)
        self.assertEqual(data['memory']['total_gb'], 46.3)
        self.assertEqual(data['memory']['percentage'], 56.2)
        self.assertEqual(data['availability']['percentage'], 99.97)  # floored
        self.assertEqual(data['availability']['services'], 18)
        self.assertEqual(data['deployments']['healthy'], 81)
        self.assertEqual(data['deployments']['total'], 82)
        self.assertEqual(data['pods']['count'], 145)
        self.assertEqual(data['nodes']['count'], 4)
        self.assertEqual(data['traffic']['requests_per_second'], 1.9)
        self.assertEqual(data['database'], {'size_mb': 370, 'databases': 21, 'description': 'Postgres Data'})

    def test_w_portfolio_contract(self):
        # wielandtech.com (wielandtech-labs/w_portfolio) proxies this endpoint
        # and reads these paths in src/components/Live{Stats,Metric}.astro.
        cache.set('merged_prs', 2472)
        with mock.patch('core.views.requests.get', side_effect=self._fake_get()):
            data = self.client.get(self.url).json()

        paths = [
            'pods.count', 'deployments.healthy', 'deployments.total',
            'availability.percentage', 'availability.services', 'availability.state',
            'availability.slo_met',
            'nodes.count', 'nodes.ready', 'traffic.requests_per_second',
            'database.size_mb', 'database.databases', 'merged_prs.count',
            'latency.p99_ms', 'error_rate.percentage',
            'cpu.percentage', 'memory.percentage',
            # each case study's own SLOs
            *(f'projects.{slug}.{field}' for slug in (
                'warn-index', 'idea-to-loan', 'flock-camera-map', 'r12d', 'restroom-qr-ads',
            ) for field in (
                'availability.percentage', 'availability.state', 'availability.slo_met',
                'latency.p99_ms', 'latency.slo_ms', 'latency.within_slo',
                'traffic.requests_24h', 'memory.percentage',
                'error_rate.percentage', 'error_rate.slo_percentage', 'error_rate.within_slo',
            )),
            # legacy, until w_portfolio's new LiveStats is in prod
            'cpu.total_cores', 'memory.used_gb', 'memory.total_gb', 'uptime.formatted',
            'nodes_count', 'reachable_nodes',
        ]
        for path in paths:
            node = data
            for part in path.split('.'):
                self.assertIn(part, node, path)
                node = node[part]
            self.assertIsInstance(node, (int, float, str), path)

        self.assertEqual(data['nodes'], {'count': 4, 'ready': 4, 'description': 'Nodes'})
        self.assertEqual((data['nodes_count'], data['reachable_nodes']), (4, 4))
        self.assertEqual(data['uptime']['formatted'], '2d 9h')
        # The SLO graph: daily availability, oldest first, floored like the card
        self.assertEqual(data['availability']['daily'], [100.0, 99.97, 100.0, 99.59])
        self.assertEqual(data['projects']['r12d']['availability']['daily'], [100.0, 99.97])

    def _project(self, overrides=None):
        cache.clear()
        with mock.patch('core.views.requests.get', side_effect=self._fake_get(overrides)):
            data = self.client.get(self.url).json()
        return data['projects']['r12d'], data['errors']

    def test_project_cards(self):
        project, errors = self._project()
        self.assertEqual(errors, [])
        self.assertEqual(project, {
            'availability': {'percentage': 99.97, 'slo_met': 99.9, 'state': 'healthy', 'daily': [100.0, 99.97]},
            'latency': {'p99_ms': 43, 'slo_ms': 1000, 'within_slo': True},
            'traffic': {'requests_24h': 5830},
            'error_rate': {'percentage': 0.04, 'slo_percentage': 0.5, 'within_slo': True},
            'memory': {'percentage': 34.2},
        })

    def test_project_slo_misses(self):
        project, _ = self._project({'project_latency': 1.4277, 'project_errors': 0.51})
        self.assertEqual(project['latency'], {'p99_ms': 1428, 'slo_ms': 1000, 'within_slo': False})
        self.assertFalse(project['error_rate']['within_slo'])
        # Past the top bucket the value is unknown, but it's still a miss
        project, _ = self._project({'project_latency': 5.0})
        self.assertEqual(project['latency'], {'p99_ms': None, 'slo_ms': 1000, 'within_slo': False})

    def test_project_without_traffic(self):
        nan = float('nan')
        project, _ = self._project({'project_latency': nan, 'project_errors': nan})
        self.assertIsNone(project['latency'])
        self.assertEqual(project['error_rate']['percentage'], 0.0)

    def test_failed_project_query_only_nulls_its_card(self):
        for failure in (requests.exceptions.HTTPError('500'), requests.exceptions.ReadTimeout('slow'), None):
            project, errors = self._project({'project_latency': failure})
            self.assertIsNone(project['latency'])
            self.assertEqual(project['availability']['percentage'], 99.97)
            self.assertEqual(errors, ['project_latency'] if failure else [])

    def test_failed_daily_query_keeps_availability_card(self):
        for failure in (requests.exceptions.HTTPError('500'), None):
            cache.clear()
            with mock.patch('core.views.requests.get', side_effect=self._fake_get({'availability_daily': failure})):
                data = self.client.get(self.url).json()
            self.assertEqual(data['availability']['percentage'], 99.97)
            self.assertIsNone(data['availability']['daily'])
            self.assertEqual(data['errors'], ['availability_daily'] if failure else [])

    def test_failed_ready_query_omits_legacy_node_fields(self):
        overrides = {'nodes_ready': requests.exceptions.HTTPError('500')}
        with mock.patch('core.views.requests.get', side_effect=self._fake_get(overrides)):
            data = self.client.get(self.url).json()

        self.assertIsNone(data['nodes']['ready'])
        self.assertNotIn('nodes_count', data)
        self.assertNotIn('reachable_nodes', data)

    def test_failed_query_only_nulls_its_card(self):
        overrides = {'requests_per_second': requests.exceptions.HTTPError('500')}
        with mock.patch('core.views.requests.get', side_effect=self._fake_get(overrides)):
            data = self.client.get(self.url).json()

        self.assertIsNone(data['traffic'])
        self.assertEqual(data['errors'], ['requests_per_second'])
        self.assertIsNotNone(data['cpu'])

    def test_availability_slo_tiers(self):
        # Floored, so the shown number and its tier always agree
        cases = [
            (100.0, 100.0, 99.9, 'healthy'),
            (99.996, 99.99, 99.9, 'healthy'),
            (99.9, 99.9, 99.9, 'healthy'),
            (99.8996, 99.89, 99.0, 'at_risk'),
            (99.0, 99.0, 99.0, 'at_risk'),
            (98.999, 98.99, None, 'breached'),
            (99.29, 99.29, 99.0, 'at_risk'),  # float-error case for naive flooring
        ]
        for raw, shown, slo_met, state in cases:
            cache.clear()
            with mock.patch('core.views.requests.get', side_effect=self._fake_get({'availability_percent': raw})):
                a = self.client.get(self.url).json()['availability']
            self.assertEqual((a['percentage'], a['slo_met'], a['state']), (shown, slo_met, state), raw)

    def test_latency_is_interpolated_p99(self):
        # At or past the top bucket the p99 is unknown; NaN means no traffic
        cases = [(0.0996, 100), (0.4083, 408), (1.0, 1000), (4.9, 4900), (5.0, None),
                 (7.5, None), (float('nan'), None)]
        for raw, p99_ms in cases:
            cache.clear()
            with mock.patch('core.views.requests.get', side_effect=self._fake_get({'latency_p99_seconds': raw})):
                latency = self.client.get(self.url).json()['latency']
            self.assertEqual(latency and latency['p99_ms'], p99_ms, raw)

    def test_public_ingress_excludes_internal_services(self):
        # Long-lived streams (ntfy, Grafana live) would set the public p99
        for key in ('requests_per_second', 'latency_p99_seconds', 'error_percent'):
            self.assertIn('service!~"(monitoring|ntfy|homepage)-.*"', CLUSTER_QUERIES[key], key)

    def test_error_rate(self):
        with mock.patch('core.views.requests.get', side_effect=self._fake_get()):
            self.assertEqual(self.client.get(self.url).json()['error_rate']['percentage'], 0.04)
        cache.clear()
        # No ingress traffic at all: 0/0 is NaN, which isn't an error
        with mock.patch('core.views.requests.get', side_effect=self._fake_get({'error_percent': float('nan')})):
            self.assertEqual(self.client.get(self.url).json()['error_rate']['percentage'], 0.0)

    def test_empty_healthy_count_means_zero(self):
        with mock.patch('core.views.requests.get', side_effect=self._fake_get({'deployments_healthy': None})):
            data = self.client.get(self.url).json()

        self.assertEqual(data['deployments']['healthy'], 0)

    def test_failed_healthy_query_hides_deployments_card(self):
        overrides = {'deployments_healthy': requests.exceptions.HTTPError('500')}
        with mock.patch('core.views.requests.get', side_effect=self._fake_get(overrides)):
            data = self.client.get(self.url).json()

        self.assertIsNone(data['deployments'])

    def test_partial_result_does_not_replace_backup(self):
        overrides = {'requests_per_second': requests.exceptions.HTTPError('500')}
        with mock.patch('core.views.requests.get', side_effect=self._fake_get(overrides)):
            self.client.get(self.url)

        self.assertIsNone(cache.get('cluster_metrics_backup'))

    def test_failed_project_query_still_stores_backup(self):
        self._project({'project_latency': requests.exceptions.ReadTimeout('slow')})
        self.assertEqual(cache.get('cluster_metrics_backup')['pods']['count'], 145)

    def test_queries_run_concurrently(self):
        # Each call waits until every query (and both daily ranges) is in flight,
        # so run one after another they'd break the barrier instead.
        barrier = threading.Barrier(len(CLUSTER_QUERIES) + len(PROJECT_QUERIES) + 2, timeout=5)
        fake_get = self._fake_get()

        def get(url, params, timeout):
            barrier.wait()
            return fake_get(url, params, timeout)

        with mock.patch('core.views.requests.get', side_effect=get) as mocked:
            data = self.client.get(self.url).json()

        self.assertEqual(data['status'], 'ok')
        self.assertEqual(data['errors'], [])
        queried = sorted(call.kwargs['params']['query'] for call in mocked.call_args_list)
        self.assertEqual(queried, sorted([
            *CLUSTER_QUERIES.values(), AVAILABILITY_DAILY_QUERY,
            *(query for _, query in PROJECT_QUERIES.values()), PROJECT_DAILY_QUERY,
        ]))

    def test_timeout_marks_every_query_failed(self):
        with mock.patch('core.views.requests.get', side_effect=requests.exceptions.ReadTimeout('hung')):
            data = self.client.get(self.url).json()

        self.assertEqual(data['status'], 'unavailable')

    def test_one_connection_error_serves_backup(self):
        with mock.patch('core.views.requests.get', side_effect=self._fake_get()):
            self.client.get(self.url)
        cache.delete('cluster_metrics')

        overrides = {'cpu_percent': requests.exceptions.ConnectionError('reset')}
        with mock.patch('core.views.requests.get', side_effect=self._fake_get(overrides)):
            data = self.client.get(self.url).json()

        self.assertEqual(data['status'], 'cached')
        self.assertEqual(data['cpu']['percentage'], 31.2)

    def _merged_prs(self, **post):
        cache.delete('cluster_metrics')
        with mock.patch('core.views.requests.get', side_effect=self._fake_get()), \
                mock.patch('core.views.requests.post', **post) as mocked:
            return self.client.get(self.url).json(), mocked

    @staticmethod
    def _github_response(payload):
        response = mock.Mock()
        response.json.return_value = payload
        return response

    def test_merged_prs_without_token_is_null(self):
        data, post = self._merged_prs()

        self.assertIsNone(data['merged_prs'])
        post.assert_not_called()

    @override_settings(HOMELAB_GITHUB_TOKEN='test-token')
    def test_merged_prs_kept_when_github_fails(self):
        ok = self._github_response({'data': {'repository': {'pullRequests': {'totalCount': 2472}}}})
        data, _ = self._merged_prs(return_value=ok)
        self.assertEqual(data['merged_prs']['count'], 2472)

        # Within the TTL GitHub isn't asked again
        data, post = self._merged_prs()
        self.assertEqual(data['merged_prs']['count'], 2472)
        post.assert_not_called()

        # An expired token answers 401, one without access a null repository
        no_access = self._github_response({'data': {'repository': None}, 'errors': []})
        for failure in ({'side_effect': requests.exceptions.HTTPError('401')}, {'return_value': no_access}):
            cache.delete('merged_prs_checked')
            data, post = self._merged_prs(**failure)
            post.assert_called_once()
            self.assertEqual(data['merged_prs']['count'], 2472)
            self.assertEqual(data['status'], 'ok')
            self.assertEqual(data['errors'], [])

    def test_cache_backend_error_returns_json(self):
        with mock.patch('core.views.cache.get', side_effect=ConnectionError('redis down')):
            data = self.client.get(self.url).json()

        self.assertEqual(data['status'], 'error')

    def test_cache_hit_skips_prometheus(self):
        with mock.patch('core.views.requests.get', side_effect=self._fake_get()) as get:
            self.client.get(self.url)
            calls = get.call_count
            data = self.client.get(self.url).json()

        self.assertEqual(get.call_count, calls)
        self.assertTrue(data['cache_hit'])

    def test_prometheus_down_serves_backup(self):
        with mock.patch('core.views.requests.get', side_effect=self._fake_get()):
            self.client.get(self.url)
        cache.delete('cluster_metrics')

        down = requests.exceptions.ConnectionError('refused')
        with mock.patch('core.views.requests.get', side_effect=down):
            data = self.client.get(self.url).json()

        self.assertEqual(data['status'], 'cached')
        self.assertEqual(data['pods']['count'], 145)

    def test_prometheus_down_without_backup_is_unavailable(self):
        down = requests.exceptions.ConnectionError('refused')
        with mock.patch('core.views.requests.get', side_effect=down):
            data = self.client.get(self.url).json()

        self.assertEqual(data['status'], 'unavailable')


PROD = {"HTTP_HOST": "raphaelwieland.com"}


@override_settings(ALLOWED_HOSTS=["raphaelwieland.com", "dev.wielandtech.com", "testserver"])
class SeoTests(TestCase):
    def test_home_has_canonical_og_and_person_jsonld(self):
        import json
        import re

        html = self.client.get("/", **PROD).content.decode()
        self.assertIn('<link rel="canonical" href="https://raphaelwieland.com/">', html)
        self.assertIn('<meta name="robots" content="index, follow">', html)
        self.assertIn('property="og:title"', html)
        self.assertNotIn("An online portfolio", html)
        blob = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S).group(1)
        types = {node["@type"] for node in json.loads(blob)["@graph"]}
        self.assertEqual(types, {"WebSite", "Person"})

    def test_non_production_hosts_are_noindex(self):
        html = self.client.get("/", HTTP_HOST="dev.wielandtech.com").content.decode()
        self.assertIn('<meta name="robots" content="noindex, nofollow">', html)
        robots = self.client.get("/robots.txt", HTTP_HOST="dev.wielandtech.com").content.decode()
        self.assertIn("Disallow: /\n", robots)

    def test_robots_txt_on_production(self):
        response = self.client.get("/robots.txt", **PROD)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/plain")
        body = response.content.decode()
        self.assertIn("Sitemap: https://raphaelwieland.com/sitemap.xml", body)
        self.assertIn("Disallow: /account/", body)
        self.assertNotIn("Disallow: /\n", body)

    def test_sitemap_includes_homepage(self):
        body = self.client.get("/sitemap.xml", **PROD).content.decode()
        self.assertIn("<loc>https://raphaelwieland.com/</loc>", body)
        self.assertIn("<loc>https://raphaelwieland.com/blog/</loc>", body)

    def test_unknown_host_gets_branded_400_not_500(self):
        # The 400 page renders through the seo context processor, which must
        # not re-raise DisallowedHost (#90).
        client = Client(raise_request_exception=False)
        for path in ("/", "/admin/login/"):
            with self.subTest(path=path):
                response = client.get(path, HTTP_HOST="bogus.example")
                self.assertEqual(response.status_code, 400)
                self.assertIn("<title>400 Bad Request| WielandTech", response.content.decode())


def _prom_matrix_response(result):
    response = mock.Mock(status_code=200)
    response.json.return_value = {'status': 'success', 'data': {'result': result}}
    return response


@override_settings(CACHES=LOCMEM_CACHE)
class WeatherDataViewTests(TestCase):
    def setUp(self):
        cache.clear()

    @mock.patch('core.views.requests.get')
    def test_uses_newest_sample_across_pod_series(self, mock_get):
        # Old pod's series (stale) and new pod's series, as after an HA restart.
        mock_get.return_value = _prom_matrix_response([
            {'metric': {'pod': 'old'}, 'values': [[1000, '5.0'], [1100, '6.0']]},
            {'metric': {'pod': 'new'}, 'values': [[1300, '10.0']]},
        ])
        data = self.client.get(reverse('core:weather_data')).json()
        self.assertEqual(data['status'], 'ok')
        self.assertEqual(data['temperature_c'], 10.0)
        self.assertEqual(data['temperature_f'], 50.0)
        self.assertEqual(data['as_of'], 1300)
        self.assertEqual(data['wind_direction_cardinal'], 'N')

    @mock.patch('core.views.requests.get')
    def test_no_reading_in_last_hour(self, mock_get):
        mock_get.return_value = _prom_matrix_response([])
        data = self.client.get(reverse('core:weather_data')).json()
        self.assertEqual(data, {'status': 'no_data'})


@override_settings(CACHES=LOCMEM_CACHE)
class WeatherHistoryViewTests(TestCase):
    @mock.patch('core.views._query_prometheus_range', return_value=[])
    def test_humidity_and_pressure_use_the_station_series(self, mock_range):
        self.client.get(reverse('core:weather_history'), {'period': '24h'})
        queries = [call.args[1] for call in mock_range.call_args_list]
        self.assertIn(f'max by (entity) ({WEATHER_HUMIDITY_SERIES})', queries)
        self.assertIn(f'max by (entity) ({WEATHER_PRESSURE_SERIES})', queries)
