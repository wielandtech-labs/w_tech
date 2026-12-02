---
title: Democratizing The Internet (One Node At A Time)
slug: democratizing-the-internet
publish: 2025-10-20T19:03:58+00:00
tags: DevOps, Homelab, Kubernetes
status: published
---

This morning's AWS outage took down something like 30% of the internet. My site stayed up, so I figured it was a good time to finally write about where it runs.

What started as wanting a Redis cache for my Django site turned into a three-node bare-metal Kubernetes cluster in my house. It's been about six months of learning as I went. This past weekend I finished the last piece: an NGINX reverse proxy on a VPS that forwards public traffic down to the homelab. TLS terminates inside the cluster with Traefik and cert-manager, so the VPS never sees anything decrypted and my home IP stays private.

The hardware is three Dell OptiPlex 7060s, each with 1GbE and 2.5GbE, on a UniFi USW Pro 8 XG switch behind a UniFi UCG Fiber gateway. Storage comes from a Synology DS923+ on 10GbE, which the cluster uses through Synology CSI to provision iSCSI volumes.

On top of that it's Kubernetes with FluxCD for GitOps, Traefik for ingress, Redis, PostgreSQL, and Prometheus and Grafana for metrics.

Is a few OptiPlexes in my house going to fix the internet? No. But it's nice to know a regular person can still host real things without renting them from one of three companies, and to watch an outage from the sidelines for once.

The full setup and configs are on [GitHub](https://github.com/wielandtech/w_lab/blob/main/README.md) if you want to build one.
