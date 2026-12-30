from django.shortcuts import render
from django.http import JsonResponse, Http404
from django.conf import settings
from django.core.cache import cache
from django.core.mail import send_mail
from django.contrib import messages
from django.utils.html import format_html
import math
import time
from concurrent.futures import ThreadPoolExecutor
import requests
import logging

logger = logging.getLogger(__name__)


def homepage(request):
    return render(request, 'core/index.html')


def homelab(request):
    """Homelab dashboard page displaying cluster metrics."""
    return render(request, 'core/homelab.html')


def social(request):
    """Links to Raphael's profiles elsewhere."""
    return render(request, 'core/social.html')


def health_sync(request):
    """Home page of the Journal health sync OAuth app. Deliberately not linked or in the sitemap."""
    return render(request, 'core/health_sync.html')


def privacy(request):
    """Privacy policy for the Journal health sync OAuth app. Deliberately not linked or in the sitemap."""
    return render(request, 'core/privacy.html')


def terms(request):
    """Terms of service for the Journal health sync OAuth app. Unlinked, like the privacy policy."""
    return render(request, 'core/terms.html')


def contact(request):
    """Contact page view with form handling and email sending."""
    from .forms import ContactForm

    # Check ReCaptcha configuration
    if not settings.RECAPTCHA_PUBLIC_KEY or not settings.RECAPTCHA_PRIVATE_KEY:
        messages.warning(request, 'Anti-spam verification is not configured. Please contact the administrator if this persists.')
        logger.warning("ReCaptcha keys not configured: RECAPTCHA_PUBLIC_KEY or RECAPTCHA_PRIVATE_KEY missing")
    
    if request.method == 'POST':
        form = ContactForm(request.POST)
        if form.is_valid():
            # Get form data
            cd = form.cleaned_data
            name = cd['name']
            email = cd['email']
            subject = cd['subject']
            message = cd['message']
            
            # Prepare email content
            email_subject = f"Contact Form: {subject}"
            email_message = f"""
New contact form submission from {name} ({email})

Subject: {subject}

Message:
{message}

---
This message was sent from the contact form on {request.get_host()}
            """.strip()
            
            try:
                # Check if email configuration is available
                if not settings.EMAIL_HOST_PASSWORD:
                    messages.error(request, 'Email service is not configured. Please contact the administrator.')
                    logger.error("Email configuration missing: EMAIL_HOST_PASSWORD not set")
                else:
                    # Send email with timeout
                    send_mail(
                        email_subject,
                        email_message,
                        settings.DEFAULT_FROM_EMAIL,
                        [settings.CONTACT_EMAIL],
                        fail_silently=False
                    )
                    messages.success(request, 'Thank you for your message! I will get back to you as soon as possible.')
                    logger.info(f"Contact form email sent successfully from {email}")
                    
                    # Clear the form after successful submission
                    form = ContactForm()
            except Exception as e:
                logger.error(f"Failed to send contact form email: {str(e)}")
                messages.error(request, f'Failed to send message. Please try again later or contact me directly at {settings.CONTACT_EMAIL}')
    else:
        form = ContactForm()
    
    return render(request, 'core/contact.html', {'form': form})


def custom_400(request, exception=None):
    """
    Custom 400 error handler that serves a branded error page.
    This will be used when DEBUG=False and a 400 error occurs.
    """
    return render(request, 'core/400.html', status=400)


def custom_403(request, exception=None):
    """
    Custom 403 error handler that serves a branded error page.
    This will be used when DEBUG=False and a 403 error occurs.
    """
    return render(request, 'core/403.html', status=403)


def custom_404(request, exception=None):
    """
    Custom 404 error handler that serves a branded error page.
    This will be used when DEBUG=False and a 404 error occurs.
    """
    return render(request, 'core/404.html', status=404)


def custom_500(request):
    """
    Custom 500 error handler that serves a branded error page.
    This will be used when DEBUG=False and a 500 error occurs.
    """
    return render(request, 'core/500.html', status=500)


def custom_502(request, exception=None):
    """
    Custom 502 error handler that serves a branded error page.
    This will be used when DEBUG=False and a 502 error occurs.
    """
    return render(request, 'core/502.html', status=502)


def custom_503(request, exception=None):
    """
    Custom 503 error handler that serves a branded error page.
    This will be used when DEBUG=False and a 503 error occurs.
    """
    return render(request, 'core/503.html', status=503)


def maintenance(request):
    """
    Maintenance page handler.
    This can be used to show a maintenance page when needed.
    """
    return render(request, 'core/maintenance.html', status=503)


CLUSTER_METRICS_TTL = 30  # seconds; homelab.js polls on the same interval
CLUSTER_METRICS_BACKUP_TTL = 60 * 60  # served when Prometheus is unreachable
# Availability SLO tiers, highest first; 99.9 matches the w_homelab Grafana SLO dashboards
AVAILABILITY_SLOS = (99.9, 99.0)
# Top finite Traefik request-duration bucket (seconds); w_homelab sets the
# buckets to 0.025,0.05,0.1,0.25,0.5,1,2.5,5, fine enough that p99 is reported
# as histogram_quantile's interpolated value.
TRAEFIK_TOP_BUCKET = 5.0
# The availability card's 30-day window as 30 rolling 24h values, oldest
# first, for w_portfolio's SLO graph. Same expression as availability_percent.
AVAILABILITY_DAILY_QUERY = 'avg(avg_over_time((max by (target) (probe_success))[1d:5m])) * 100'
AVAILABILITY_DAYS = 30
# Traefik services left out of the public ingress traffic, p99 and 5xx rate:
# internal tools (Grafana/Prometheus/Alertmanager in monitoring, Homepage) and
# ntfy, whose long-lived streams would otherwise set the fleet's p99 at seconds.
INGRESS_EXCLUDE = 'service!~"(monitoring|ntfy|homepage)-.*"'

CLUSTER_QUERIES = {
    'cpu_percent': '100 * (1 - avg(rate(node_cpu_seconds_total{mode="idle"}[5m])))',
    'cpu_cores': 'count(node_cpu_seconds_total{mode="idle"})',
    'mem_used_bytes': 'sum(node_memory_MemTotal_bytes - node_memory_MemAvailable_bytes)',
    'mem_total_bytes': 'sum(node_memory_MemTotal_bytes)',
    # Share of 5-minute steps each blackbox target was up, averaged over targets
    'availability_percent': 'avg(avg_over_time((max by (target) (probe_success))[30d:5m])) * 100',
    'probed_services': 'count(count by (target) (probe_success))',
    'nodes': 'count(kube_node_info)',
    'nodes_ready': 'sum(kube_node_status_condition{condition="Ready",status="true"})',
    # Most recently rebooted node (node-exporter runs on the bare-metal nodes)
    'uptime_seconds': 'min(time() - node_boot_time_seconds)',
    'pods_running': 'sum(kube_pod_status_phase{phase="Running"})',
    'deployments_total': 'count(kube_deployment_spec_replicas)',
    'deployments_healthy': 'count(kube_deployment_status_replicas_available >= kube_deployment_spec_replicas)',
    'requests_per_second': f'sum(rate(traefik_service_requests_total{{{INGRESS_EXCLUDE}}}[5m]))',
    'latency_p99_seconds': f'histogram_quantile(0.99, sum by (le) (rate(traefik_service_request_duration_seconds_bucket{{{INGRESS_EXCLUDE}}}[5m])))',
    # No 5xx series at all is an empty vector, not 0; or vector(0) keeps the card
    'error_percent': f'(sum(rate(traefik_service_requests_total{{code=~"5..", {INGRESS_EXCLUDE}}}[5m])) or vector(0)) / sum(rate(traefik_service_requests_total{{{INGRESS_EXCLUDE}}}[5m])) * 100',
    # CNPG exports the same database from every replica; dedupe by datname
    'db_size_bytes': 'sum(max by (datname) (cnpg_pg_database_size_bytes))',
    'db_count': 'count(max by (datname) (cnpg_pg_database_size_bytes))',
}

# Per-project SLOs for w_portfolio's case studies, keyed by its page slug:
# (blackbox target of the public URL, Traefik service, namespace).
PROJECTS = {
    'warn-index': ('warnindex-ssl', 'warn-v2-warn-v2-warn-v2-api-http@kubernetes', 'warn-v2'),
    'idea-to-loan': ('ideatoloan-ssl', 'idea-generator-idea-generator-8080@kubernetes', 'idea-generator'),
    'flock-camera-map': ('fluck-ssl', 'fluck-fluck-8080@kubernetes', 'fluck'),
    'r12d': ('r12d-ssl', 'r12d-r12d-8080@kubernetes', 'r12d'),
    'restroom-qr-ads': ('pisspoor-ssl', 'pisspoor-pisspoor-8080@kubernetes', 'pisspoor'),
}
# Same thresholds as the w_homelab Grafana SLO dashboards
LATENCY_SLO_MS = 1000
ERROR_SLO_PERCENT = 0.5

_TARGETS, _SERVICES, _NAMESPACES = ('|'.join(column) for column in zip(*PROJECTS.values()))
_PROBES = f'max by (target) (probe_success{{target=~"{_TARGETS}"}})'
_REQUESTS = f'traefik_service_requests_total{{service=~"{_SERVICES}"}}'
_ERRORS = f'traefik_service_requests_total{{service=~"{_SERVICES}", code=~"5.."}}'
_BUCKETS = f'traefik_service_request_duration_seconds_bucket{{service=~"{_SERVICES}"}}'
# The web containers only: batch jobs share warn-v2's namespace
_WEB = f'namespace=~"{_NAMESPACES}", container=~"main|api", pod!~"warn-ml-.*"'

# One query covers every project: key -> (label to split the result by, query).
# These apps get little traffic, so the windows are 24h, not the cluster's 5m.
PROJECT_QUERIES = {
    'project_availability': ('target', f'avg_over_time(({_PROBES})[30d:5m]) * 100'),
    'project_requests': ('service', f'sum by (service) (increase({_REQUESTS}[24h]))'),
    'project_latency': ('service', f'histogram_quantile(0.99, sum by (service, le) (rate({_BUCKETS}[24h])))'),
    # A service with no 5xx series is 0%, not missing
    'project_errors': ('service', f'(sum by (service) (rate({_ERRORS}[24h]))'
                                  f' or sum by (service) (rate({_REQUESTS}[24h])) * 0)'
                                  f' / sum by (service) (rate({_REQUESTS}[24h])) * 100'),
    # The fullest web pod, as a share of its memory limit
    'project_memory': ('namespace', 'max by (namespace) ('
                                    f'sum by (namespace, pod) (container_memory_working_set_bytes{{{_WEB}}})'
                                    ' / sum by (namespace, pod) '
                                    f'(kube_pod_container_resource_limits{{{_WEB}, resource="memory"}})'
                                    ') * 100'),
}
PROJECT_DAILY_QUERY = f'avg_over_time(({_PROBES})[1d:5m]) * 100'


def _format_uptime(seconds):
    days = int(seconds // 86400)
    hours = int((seconds % 86400) // 3600)
    minutes = int((seconds % 3600) // 60)
    if days > 0:
        return f"{days}d {hours}h"
    if hours > 0:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def _availability(raw):
    """Availability floored to 2 decimals, the highest SLO tier it meets, and a state.

    Flooring (with a float-error epsilon) means an imperfect month never reads
    as a higher tier or a perfect 100.00, and the state matches what's shown.
    """
    percentage = math.floor(raw * 100 + 1e-6) / 100
    slo_met = next((slo for slo in AVAILABILITY_SLOS if percentage >= slo), None)
    state = {AVAILABILITY_SLOS[0]: 'healthy', AVAILABILITY_SLOS[1]: 'at_risk'}.get(slo_met, 'breached')
    return percentage, slo_met, state


def _prom_result(query):
    """Run an instant PromQL query and return its result list.

    Raises on connection errors so the caller can tell "Prometheus is down"
    apart from "metric missing".
    """
    response = requests.get(
        f"{settings.PROMETHEUS_URL}/api/v1/query",
        params={'query': query},
        timeout=3,
    )
    response.raise_for_status()
    return response.json().get('data', {}).get('result', [])


def _prom(query):
    """The query's first sample as a float, or None when it yields no data."""
    result = _prom_result(query)
    return float(result[0]['value'][1]) if result else None


def _prom_by(label, query):
    """The query's samples as {label value: float}."""
    return {r['metric'][label]: float(r['value'][1]) for r in _prom_result(query)}


def _daily_series(query):
    """An availability query at one-day steps ending now, floored like the card.

    Returns [(labels, values)]; a day with no probes is just missing.
    """
    end = time.time()
    response = requests.get(
        f"{settings.PROMETHEUS_URL}/api/v1/query_range",
        params={
            'query': query,
            'start': end - (AVAILABILITY_DAYS - 1) * 86400,
            'end': end,
            'step': 86400,
        },
        timeout=3,
    )
    response.raise_for_status()
    result = response.json().get('data', {}).get('result', [])
    return [(r['metric'], [_availability(float(v))[0] for _, v in r['values']]) for r in result]


def _availability_daily():
    series = _daily_series(AVAILABILITY_DAILY_QUERY)
    return series[0][1] if series else None


def _project_daily():
    return {labels['target']: values for labels, values in _daily_series(PROJECT_DAILY_QUERY)}


def _project_metrics(futures, errors):
    """Each project's cards, from the finished PROJECT_QUERIES futures.

    A failed query only nulls its card, and is added to errors.
    """
    values = {}
    for key, future in futures.items():
        try:
            values[key] = future.result()
        except (requests.exceptions.RequestException, KeyError, IndexError, TypeError, ValueError) as e:
            logger.warning(f"Prometheus query {key} failed: {e}")
            values[key] = {}
            errors.append(key)

    projects = {}
    for slug, (target, service, namespace) in PROJECTS.items():
        project = dict.fromkeys(('availability', 'latency', 'traffic', 'error_rate', 'memory'))
        availability = values['project_availability'].get(target)
        if availability is not None:
            percentage, slo_met, state = _availability(availability)
            project['availability'] = {
                'percentage': percentage,
                'slo_met': slo_met,
                'state': state,
                'daily': values['project_daily'].get(target),
            }
        p99 = values['project_latency'].get(service)
        if p99 is not None and not math.isnan(p99):  # NaN: no traffic
            # Past the top bucket the p99 is unknown (null), but it's a miss
            p99_ms = round(p99 * 1000) if p99 < TRAEFIK_TOP_BUCKET else None
            project['latency'] = {
                'p99_ms': p99_ms,
                'slo_ms': LATENCY_SLO_MS,
                'within_slo': p99_ms is not None and p99_ms <= LATENCY_SLO_MS,
            }
        requests_24h = values['project_requests'].get(service)
        if requests_24h is not None:
            project['traffic'] = {'requests_24h': round(requests_24h)}
        error_percent = values['project_errors'].get(service)
        if error_percent is not None:
            percentage = 0.0 if math.isnan(error_percent) else round(error_percent, 2)
            project['error_rate'] = {
                'percentage': percentage,
                'slo_percentage': ERROR_SLO_PERCENT,
                'within_slo': percentage <= ERROR_SLO_PERCENT,
            }
        memory = values['project_memory'].get(namespace)
        if memory is not None:
            project['memory'] = {'percentage': round(memory, 1)}
        projects[slug] = project
    return projects


MERGED_PRS_TTL = 10 * 60
MERGED_PRS_QUERY = '''{ repository(owner: "wielandtech-labs", name: "w_homelab") {
  pullRequests(states: MERGED) { totalCount } } }'''


def _merged_prs():
    """Merged pull requests in w_homelab, or None if never fetched.

    Asks GitHub at most once per MERGED_PRS_TTL, whether or not that works, and
    keeps the last known count: it only grows, so an old one is still true.
    """
    if settings.HOMELAB_GITHUB_TOKEN and cache.add('merged_prs_checked', True, MERGED_PRS_TTL):
        try:
            response = requests.post(
                'https://api.github.com/graphql',
                json={'query': MERGED_PRS_QUERY},
                headers={'Authorization': f'Bearer {settings.HOMELAB_GITHUB_TOKEN}'},
                timeout=3,
            )
            response.raise_for_status()
            count = int(response.json()['data']['repository']['pullRequests']['totalCount'])
            cache.set('merged_prs', count, None)
        except (requests.exceptions.RequestException, KeyError, TypeError, ValueError) as e:
            logger.warning(f"Merged PR count failed: {e}")
    return cache.get('merged_prs')


def get_cluster_metrics(request):
    """
    Cluster metrics for the homelab page, sourced from Prometheus
    (node-exporter, kube-state-metrics, blackbox-exporter, Traefik, CNPG).
    Each card degrades to None independently; results are cached for 30s.
    """
    try:
        return _cluster_metrics_response()
    except Exception as e:
        # e.g. Redis down: keep the JSON contract homelab.js expects
        logger.error(f"Unexpected error fetching cluster metrics: {e}")
        return JsonResponse({'status': 'error', 'error': 'Internal error'})


def _cluster_metrics_response():
    cached_metrics = cache.get('cluster_metrics')
    if cached_metrics:
        cached_metrics['cache_hit'] = True
        return JsonResponse(cached_metrics)

    # Run every query at once: a cache miss then costs the slowest query, not
    # the sum of all of them (which set the ingress p99 this page reports).
    with ThreadPoolExecutor(max_workers=len(CLUSTER_QUERIES) + len(PROJECT_QUERIES) + 3) as pool:
        futures = {key: pool.submit(_prom, query) for key, query in CLUSTER_QUERIES.items()}
        daily = pool.submit(_availability_daily)
        project_futures = {key: pool.submit(_prom_by, *query) for key, query in PROJECT_QUERIES.items()}
        project_futures['project_daily'] = pool.submit(_project_daily)
        merged_prs = pool.submit(_merged_prs)

    values = {}
    errors = []
    for key, future in futures.items():
        try:
            values[key] = future.result()
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
            # Prometheus is unreachable or hung: treat every query as failed
            logger.warning(f"Prometheus unreachable: {e}")
            values = dict.fromkeys(CLUSTER_QUERIES)
            errors = list(CLUSTER_QUERIES)
            break
        except requests.exceptions.RequestException as e:
            logger.warning(f"Prometheus query {key} failed: {e}")
            values[key] = None
            errors.append(key)
        except (KeyError, IndexError, TypeError, ValueError) as e:
            logger.warning(f"Unexpected Prometheus response for {key}: {e}")
            values[key] = None
            errors.append(key)

    if len(errors) == len(CLUSTER_QUERIES):
        backup = cache.get('cluster_metrics_backup')
        if backup:
            backup['status'] = 'cached'
            backup['cache_hit'] = True
            return JsonResponse(backup)
        return JsonResponse({
            'status': 'unavailable',
            'error': 'Unable to connect to monitoring service',
        })

    def present(*keys):
        return all(values[k] is not None for k in keys)

    metrics = {
        'availability': None,
        'deployments': None,
        'pods': None,
        'nodes': None,
        'cpu': None,
        'memory': None,
        'traffic': None,
        'latency': None,
        'error_rate': None,
        'database': None,
        'merged_prs': None,
        'status': 'ok',
        'cache_hit': False,
        'errors': errors,
    }

    if present('availability_percent', 'probed_services'):
        percentage, slo_met, state = _availability(values['availability_percent'])
        metrics['availability'] = {
            'percentage': percentage,
            'services': int(values['probed_services']),
            'slo_met': slo_met,
            'state': state,
            'daily': None,
            'description': 'Availability (30d)',
        }
        try:
            metrics['availability']['daily'] = daily.result()
        except (requests.exceptions.RequestException, KeyError, IndexError, TypeError, ValueError) as e:
            logger.warning(f"Daily availability query failed: {e}")
            errors.append('availability_daily')
    if present('deployments_total') and 'deployments_healthy' not in errors:
        metrics['deployments'] = {
            'total': int(values['deployments_total']),
            # count() of an empty vector returns no data, i.e. zero healthy
            'healthy': int(values['deployments_healthy'] or 0),
            'description': 'Deployments Healthy',
        }
    if present('pods_running'):
        metrics['pods'] = {
            'count': int(values['pods_running']),
            'description': 'Pods Running',
        }
    if present('nodes'):
        metrics['nodes'] = {
            'count': int(values['nodes']),
            'ready': None if 'nodes_ready' in errors else int(values['nodes_ready'] or 0),
            'description': 'Nodes',
        }
    if present('cpu_percent', 'cpu_cores'):
        metrics['cpu'] = {
            'percentage': round(values['cpu_percent'], 1),
            'total_cores': int(values['cpu_cores']),
            'description': 'CPU Utilization',
        }
    if present('mem_used_bytes', 'mem_total_bytes') and values['mem_total_bytes'] > 0:
        metrics['memory'] = {
            'used_gb': round(values['mem_used_bytes'] / 2**30, 1),
            'total_gb': round(values['mem_total_bytes'] / 2**30, 1),
            'percentage': round(values['mem_used_bytes'] / values['mem_total_bytes'] * 100, 1),
            'description': 'Memory Utilization',
        }
    if present('requests_per_second'):
        metrics['traffic'] = {
            'requests_per_second': round(values['requests_per_second'], 1),
            'description': 'Ingress Traffic',
        }
    if present('latency_p99_seconds'):
        # NaN when there was no traffic. In the +Inf bucket Prometheus returns
        # the last finite bound, so a p99 there is unknown, not that bound.
        p99 = values['latency_p99_seconds']
        if p99 < TRAEFIK_TOP_BUCKET:
            metrics['latency'] = {
                'p99_ms': round(p99 * 1000),
                'description': 'Ingress Latency (p99)',
            }
    if present('error_percent'):
        # 0/0 (no traffic) is NaN: no failed requests
        error_percent = values['error_percent']
        metrics['error_rate'] = {
            'percentage': 0.0 if math.isnan(error_percent) else round(error_percent, 2),
            'description': 'Ingress 5xx Rate',
        }
    if present('db_size_bytes', 'db_count'):
        metrics['database'] = {
            'size_mb': round(values['db_size_bytes'] / 10**6),
            'databases': int(values['db_count']),
            'description': 'Postgres Data',
        }

    count = merged_prs.result()
    if count is not None:
        metrics['merged_prs'] = {'count': count, 'description': 'Merged Pull Requests'}

    # A failing project query mustn't cost the cluster cards their fallback
    cluster_complete = not errors
    metrics['projects'] = _project_metrics(project_futures, errors)

    # Legacy fields read by w_portfolio's LiveStats (wielandtech.com) until it
    # moves to the cards above; drop them once it no longer does.
    if metrics['nodes'] and metrics['nodes']['ready'] is not None:
        metrics['nodes_count'] = metrics['nodes']['count']
        metrics['reachable_nodes'] = metrics['nodes']['ready']
    metrics['uptime'] = None
    if present('uptime_seconds'):
        metrics['uptime'] = {
            'seconds': int(values['uptime_seconds']),
            'formatted': _format_uptime(values['uptime_seconds']),
            'days': int(values['uptime_seconds'] // 86400),
            'description': 'Uptime',
        }

    cache.set('cluster_metrics', metrics, CLUSTER_METRICS_TTL)
    if cluster_complete:
        # Only a complete snapshot is worth falling back to
        cache.set('cluster_metrics_backup', metrics, CLUSTER_METRICS_BACKUP_TTL)
    return JsonResponse(metrics)


def get_cardinal_direction(degrees):
    """Convert degrees to cardinal direction (N, NE, E, etc.)"""
    directions = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE',
                  'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW']
    index = round(degrees / 22.5) % 16
    return directions[index]


# Weather station series in Prometheus (Home Assistant exporter). Home Assistant
# pod restarts start a new series per pod (pod/instance labels change), so
# queries must not assume a single, continuous series.
WEATHER_TEMP_SERIES = 'homeassistant_sensor_temperature_celsius{entity="sensor.norton_shores_weather_station_temperature"}'
WEATHER_WIND_SPEED_SERIES = 'homeassistant_sensor_wind_speed_mph{entity="sensor.norton_shores_weather_station_wind_speed"}'
# Note: u0xb0 is the encoded degree symbol.
WEATHER_WIND_DIR_SERIES = 'homeassistant_sensor_wind_direction_u0xb0{entity="sensor.norton_shores_weather_station_wind_direction"}'
WEATHER_HUMIDITY_SERIES = 'homeassistant_sensor_humidity_percent{entity="sensor.norton_shores_weather_station_humidity"}'
WEATHER_PRESSURE_SERIES = 'homeassistant_sensor_pressure_inhg{entity="sensor.norton_shores_weather_station_relative_pressure"}'
WEATHER_UV_SERIES = 'homeassistant_sensor_unit_index{entity="sensor.norton_shores_weather_station_uv_index"}'
WEATHER_RAIN_SERIES = 'homeassistant_sensor_precipitation_in{entity="sensor.norton_shores_weather_station_daily_rain"}'


def _latest_sample(prometheus_url, selector, timeout, window='1h'):
    """
    Return (unix_ts, value) of the newest raw sample of `selector` within
    `window`, across every series it matches, or None if there is none.

    A plain instant query returns nothing during a Home Assistant rollover
    (the old pod's series is marked stale before the new pod reports), which
    is what made the current-conditions card fail while the charts still had
    data.
    """
    response = requests.get(
        f"{prometheus_url}/api/v1/query",
        params={'query': f'{selector}[{window}]'},
        timeout=timeout
    )
    if response.status_code != 200:
        return None
    data = response.json()
    if data.get('status') != 'success':
        return None
    latest = None
    for series in data.get('data', {}).get('result', []):
        values = series.get('values') or []
        if values:
            ts, value = values[-1]
            if latest is None or float(ts) > latest[0]:
                latest = (float(ts), float(value))
    return latest


def get_weather_data(request):
    """
    Fetch the latest weather station reading from Prometheus (Home Assistant
    metrics). Reports `as_of` (unix time of the temperature reading) and
    status 'no_data' when there was no reading in the last hour.
    Implements caching to reduce API calls (1 minute TTL).
    """
    cached_weather = cache.get('weather_data')
    if cached_weather:
        cached_weather['cache_hit'] = True
        return JsonResponse(cached_weather)

    try:
        prometheus_url = "http://kube-prometheus-stack-prometheus.monitoring.svc.cluster.local:9090"
        timeout = 5

        temp = _latest_sample(prometheus_url, WEATHER_TEMP_SERIES, timeout)
        if temp is None:
            logger.warning("No weather reading in Prometheus in the last hour")
            return JsonResponse({'status': 'no_data'})

        as_of, temp_celsius = temp
        weather = {
            'status': 'ok',
            'cache_hit': False,
            'as_of': int(as_of),
            'temperature_c': round(temp_celsius, 1),
            'temperature_f': round((temp_celsius * 9/5) + 32, 1),
            'available_metrics': ['temperature'],
        }

        wind_speed = _latest_sample(prometheus_url, WEATHER_WIND_SPEED_SERIES, timeout)
        if wind_speed:
            weather['wind_speed_mph'] = round(wind_speed[1], 1)
            weather['available_metrics'].append('wind_speed')

        wind_dir = _latest_sample(prometheus_url, WEATHER_WIND_DIR_SERIES, timeout)
        if wind_dir:
            wind_direction = round(wind_dir[1])
            weather['wind_direction'] = wind_direction
            weather['wind_direction_cardinal'] = get_cardinal_direction(wind_direction)
            weather['available_metrics'].append('wind_direction')

        humidity = _latest_sample(prometheus_url, WEATHER_HUMIDITY_SERIES, timeout)
        if humidity:
            weather['humidity'] = round(humidity[1], 1)
            weather['available_metrics'].append('humidity')

        pressure = _latest_sample(prometheus_url, WEATHER_PRESSURE_SERIES, timeout)
        if pressure:
            weather['pressure_inhg'] = round(pressure[1], 2)
            weather['pressure_hpa'] = round(pressure[1] * 33.8639, 1)
            weather['available_metrics'].append('pressure')

        uv = _latest_sample(prometheus_url, WEATHER_UV_SERIES, timeout)
        if uv:
            weather['uv_index'] = round(uv[1], 1)
            weather['available_metrics'].append('uv_index')

        rain = _latest_sample(prometheus_url, WEATHER_RAIN_SERIES, timeout)
        if rain:
            weather['precipitation'] = round(rain[1], 2)
            weather['available_metrics'].append('precipitation')

        cache.set('weather_data', weather, 60)  # 1 minute cache
        cache.set('weather_data_backup', weather, 3600)  # 1 hour backup
        return JsonResponse(weather)

    except requests.exceptions.RequestException as e:
        logger.error(f"Failed to connect to Prometheus for weather data: {e}")
        # Try to return cached data even if expired
        cached_weather = cache.get('weather_data_backup')
        if cached_weather:
            cached_weather['status'] = 'cached'
            return JsonResponse(cached_weather)
        return JsonResponse({'status': 'error', 'error': 'Unable to connect to monitoring service'})
    except Exception as e:
        logger.error(f"Unexpected error fetching weather data: {e}")
        return JsonResponse({'status': 'error', 'error': 'Internal error'})


def weather(request):
    """Weather station page displaying current conditions and historical data."""
    return render(request, 'core/weather.html')


def _query_prometheus_range(prometheus_url, query, start_time, end_time, step, timeout):
    """Query Prometheus query_range and return list of {time, value} dicts."""
    response = requests.get(
        f"{prometheus_url}/api/v1/query_range",
        params={'query': query, 'start': start_time, 'end': end_time, 'step': step},
        timeout=timeout
    )
    if response.status_code != 200:
        return []
    data = response.json()
    if data.get('status') != 'success' or not data.get('data', {}).get('result'):
        return []
    values = data['data']['result'][0].get('values', [])
    return [{'time': int(v[0]), 'value': round(float(v[1]), 1)} for v in values]


def _merge_dedupe_points(points_list):
    """Merge multiple point lists and deduplicate by timestamp."""
    seen = set()
    merged = []
    for points in points_list:
        for p in points:
            if p['time'] not in seen:
                seen.add(p['time'])
                merged.append(p)
    return sorted(merged, key=lambda x: x['time'])


def get_weather_history(request):
    """
    Fetch historical weather data from Prometheus for charting.
    Accepts 'period' parameter: '24h' (default), '7d', '30d', or '365d'.
    For 30d and 365d, uses chunked queries (Prometheus truncates long ranges).
    """
    period = request.GET.get('period', '24h')
    import time
    end_time = int(time.time())
    
    prometheus_url = "http://kube-prometheus-stack-prometheus.monitoring.svc.cluster.local:9090"
    timeout = 60 if period == '365d' else (30 if period == '30d' else 10)
    
    history = {
        'period': period,
        'start_time': None,
        'end_time': end_time,
        'temperature': [],
        'wind_speed': [],
        'humidity': [],
        'pressure': [],
        'status': 'ok'
    }
    
    # Aggregate by entity so series from successive Home Assistant pods
    # merge into one line (query_range results keep only result[0]).
    temp_query = f'max by (entity) ({WEATHER_TEMP_SERIES})'
    wind_query = f'max by (entity) ({WEATHER_WIND_SPEED_SERIES})'
    humidity_query = f'max by (entity) ({WEATHER_HUMIDITY_SERIES})'
    pressure_query = f'max by (entity) ({WEATHER_PRESSURE_SERIES})'
    
    try:
        if period == '24h':
            duration = 24 * 60 * 60
            start_time = end_time - duration
            step = '5m'
            history['start_time'] = start_time
            history['temperature'] = _query_prometheus_range(
                prometheus_url, temp_query, start_time, end_time, step, timeout)
            history['wind_speed'] = _query_prometheus_range(
                prometheus_url, wind_query, start_time, end_time, step, timeout)
            history['humidity'] = _query_prometheus_range(
                prometheus_url, humidity_query, start_time, end_time, step, timeout)
            history['pressure'] = _query_prometheus_range(
                prometheus_url, pressure_query, start_time, end_time, step, timeout)
            
        elif period == '7d':
            duration = 7 * 24 * 60 * 60
            start_time = end_time - duration
            step = '1h'
            history['start_time'] = start_time
            history['temperature'] = _query_prometheus_range(
                prometheus_url, temp_query, start_time, end_time, step, timeout)
            history['wind_speed'] = _query_prometheus_range(
                prometheus_url, wind_query, start_time, end_time, step, timeout)
            history['humidity'] = _query_prometheus_range(
                prometheus_url, humidity_query, start_time, end_time, step, timeout)
            history['pressure'] = _query_prometheus_range(
                prometheus_url, pressure_query, start_time, end_time, step, timeout)
            
        elif period == '30d':
            # Chunk into 5 x 6-day queries (Prometheus truncates single long-range query)
            duration = 30 * 24 * 60 * 60
            start_time = end_time - duration
            history['start_time'] = start_time
            chunk_days = 6
            chunk_sec = chunk_days * 24 * 60 * 60
            step = '1h'
            temp_chunks, wind_chunks, humidity_chunks, pressure_chunks = [], [], [], []
            for i in range(5):
                c_start = start_time + i * chunk_sec
                c_end = min(c_start + chunk_sec, end_time)
                temp_chunks.append(_query_prometheus_range(
                    prometheus_url, temp_query, c_start, c_end, step, timeout))
                wind_chunks.append(_query_prometheus_range(
                    prometheus_url, wind_query, c_start, c_end, step, timeout))
                humidity_chunks.append(_query_prometheus_range(
                    prometheus_url, humidity_query, c_start, c_end, step, timeout))
                pressure_chunks.append(_query_prometheus_range(
                    prometheus_url, pressure_query, c_start, c_end, step, timeout))
            history['temperature'] = _merge_dedupe_points(temp_chunks)
            history['wind_speed'] = _merge_dedupe_points(wind_chunks)
            history['humidity'] = _merge_dedupe_points(humidity_chunks)
            history['pressure'] = _merge_dedupe_points(pressure_chunks)
            
        elif period == '365d':
            # Chunk into 26 x 14-day queries (small enough to avoid Prometheus truncation)
            duration = 365 * 24 * 60 * 60
            start_time = end_time - duration
            history['start_time'] = start_time
            chunk_days = 14
            chunk_sec = chunk_days * 24 * 60 * 60
            step = '6h'  # ~56 points per chunk
            temp_chunks, wind_chunks, humidity_chunks, pressure_chunks = [], [], [], []
            for i in range(26):
                c_start = start_time + i * chunk_sec
                c_end = min(c_start + chunk_sec, end_time)
                temp_chunks.append(_query_prometheus_range(
                    prometheus_url, temp_query, c_start, c_end, step, timeout))
                wind_chunks.append(_query_prometheus_range(
                    prometheus_url, wind_query, c_start, c_end, step, timeout))
                humidity_chunks.append(_query_prometheus_range(
                    prometheus_url, humidity_query, c_start, c_end, step, timeout))
                pressure_chunks.append(_query_prometheus_range(
                    prometheus_url, pressure_query, c_start, c_end, step, timeout))
            history['temperature'] = _merge_dedupe_points(temp_chunks)
            history['wind_speed'] = _merge_dedupe_points(wind_chunks)
            history['humidity'] = _merge_dedupe_points(humidity_chunks)
            history['pressure'] = _merge_dedupe_points(pressure_chunks)
            
        else:
            duration = 24 * 60 * 60
            start_time = end_time - duration
            history['start_time'] = start_time
            step = '5m'
            history['temperature'] = _query_prometheus_range(
                prometheus_url, temp_query, start_time, end_time, step, timeout)
            history['wind_speed'] = _query_prometheus_range(
                prometheus_url, wind_query, start_time, end_time, step, timeout)
            history['humidity'] = _query_prometheus_range(
                prometheus_url, humidity_query, start_time, end_time, step, timeout)
            history['pressure'] = _query_prometheus_range(
                prometheus_url, pressure_query, start_time, end_time, step, timeout)
        
        return JsonResponse(history)
        
    except requests.exceptions.RequestException as e:
        logger.error(f"Failed to fetch weather history from Prometheus: {e}")
        return JsonResponse({'status': 'error', 'error': 'Unable to connect to monitoring service'})
    except Exception as e:
        logger.error(f"Unexpected error fetching weather history: {e}")
        return JsonResponse({'status': 'error', 'error': 'Internal error'})


def robots_txt(request):
    """robots.txt: open on production, closed everywhere else (dev, QA, review apps)."""
    from django.http import HttpResponse

    from .context_processors import seo

    if not seo(request)["seo_indexable"]:
        return HttpResponse("User-agent: *\nDisallow: /\n", content_type="text/plain")
    lines = [
        "User-agent: *",
        "Disallow: /account/",
        "Disallow: /admin/",
        "Disallow: /social-auth/",
        "Disallow: /api/",
        "Disallow: /metrics",
        "Disallow: /blog/search/",
        "Disallow: /blog/like/",
        "Disallow: /images/create/",
        "Disallow: /images/upload/",
        "Disallow: /images/like/",
        "Disallow: /maintenance/",
        "",
        f"Sitemap: {settings.SITE_URL}/sitemap.xml",
        "",
    ]
    return HttpResponse("\n".join(lines), content_type="text/plain")
