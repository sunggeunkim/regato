# Networking

Three separate networks touch this system, and each carries exactly one kind of traffic: Cloudflare Tunnel for the public, the LAN for state, and Tailscale for CI.
Nothing is port-forwarded on the router and no TLS certificate is managed anywhere on the LAN.

## Public traffic: Cloudflare Tunnel

`regamoment.com` is in Cloudflare DNS and resolves to Cloudflare's edge, which terminates TLS.
From there, traffic rides a Cloudflare Tunnel (dashboard-managed, token mode) to a `cloudflared` connector running in **CT 210** on the same Proxmox host, which forwards to `http://192.168.68.208:80`, the nginx container.

Properties that fall out of this design:

- The origin has no open inbound ports; the connector dials out to Cloudflare.
- TLS exists only between the browser and Cloudflare; everything behind the tunnel is plain HTTP on the LAN.
- Hostname routing is Cloudflare's ingress rules, so a second app (e.g. studyguide) is one more ingress rule in the same tunnel, not a proxy box.
- An old connector (CT 230 on the decommissioned `ai` host) may still appear in the tunnel until it is removed; the CT 210 replica is the live one.

## Inside the box: the request path

```
browser → Cloudflare edge (TLS) → tunnel → cloudflared (CT 210)
        → http://192.168.68.208:80  (nginx container)
        → static file, or proxy_pass http://backend:8000  (compose network)
```

The nginx hop is where compression, SSE-friendly proxying (buffering off, 3600 s timeouts) and static asset caching happen; see [frontend.md](frontend.md).
The backend is not published on the host at all; `backend:8000` exists only on the compose network.

Long-lived connections are normal here, not an anomaly: the progress channel (`GET /api/jobs/{id}/events`) is a Server-Sent Events stream that stays open for the length of a pipeline run, and video responses are paced by the client's playback.
Every layer on the path (nginx timeouts, backend session release, Cloudflare's tolerance of long responses) is configured with that in mind.

## State traffic: the LAN

The backend reaches Postgres (`192.168.68.205:5432`) and Garage (`192.168.68.205:30188`) directly over the LAN.
Neither is reachable from the internet, which is why the backend proxies all media bytes to the browser instead of handing out presigned URLs (see [object-storage.md](object-storage.md)).

## Deploy traffic: Tailscale

Tailscale exists in this system for exactly one purpose: letting GitHub Actions SSH into the LXC.
The deploy job joins the tailnet with an OAuth client (tagged `tag:ci`) and connects to `deploy@regato.tailae83a9.ts.net`.
That FQDN is the `LXC_HOST` GitHub secret; it was deliberately changed from a Tailscale IP after a node deletion broke the old address.
User traffic never touches Tailscale, and the tailnet is not a fallback path for the app.

## Ports summary

| Where | Port | What | Reachable from |
|---|---|---|---|
| CT 208 host | 80 | nginx (SPA + API proxy) | LAN, and the tunnel connector |
| compose network | 8000 | FastAPI backend | nginx only |
| TrueNAS | 5432 | Postgres | LAN only |
| TrueNAS | 30188 | Garage S3 API | LAN only |
| CT 208 host | 22 | SSH for deploys | LAN and tailnet |

## Dev networking

Locally there is no tunnel and no nginx: Vite serves on :5173 and proxies `/api` to uvicorn on :8000.
CORS defaults (`CORS_ORIGINS=http://localhost:5173`) exist for this setup; in production the browser only ever talks to one origin, so CORS is not doing the protecting there.
