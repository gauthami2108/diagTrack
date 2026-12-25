"""
Maintenance and read-only modes, set by the backup runner through files in the status folder.

Maintenance: during a restore the database is being replaced, so every page shows "Back shortly"
without touching the database, and refreshes itself when the restore is over.
Read-only: while moving to a new server, people can look but nothing can be changed.
"""
import time
from urllib.parse import quote

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.template.loader import render_to_string

from . import state

_cache = {"at": 0.0, "maint": None, "ro": None}
READONLY_ALLOWED = ("/login/", "/logout/", "/settings/backups/", "/password-reset/", "/reset/")


def current():
    """Re-read the flag files at most once a second."""
    now = time.monotonic()
    if now - _cache["at"] > 1.0:
        _cache.update(at=now, maint=state.maintenance(), ro=state.readonly())
    return _cache["maint"], _cache["ro"]


class MaintenanceMiddleware:
    """Placed early: answers without sessions or the database."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        maint, _ = current()
        path = request.path
        if maint and not path.startswith("/static/"):
            if path == "/maintenance/status.json":
                job = state.get_job(maint.get("job", ""))
                return JsonResponse({"maintenance": True, "step": job.get("step", "") if job else "",
                                     "percent": job.get("percent", 0) if job else 0})
            if path == "/healthz":
                return JsonResponse({"ok": False, "maintenance": True}, status=503)
            html = render_to_string("maintenance.html", {"reason": maint.get("reason", "")})
            resp = HttpResponse(html, status=503)
            resp["Retry-After"] = "30"
            return resp
        if path == "/maintenance/status.json":
            return JsonResponse({"maintenance": False})
        return self.get_response(request)


class ReadOnlyMiddleware:
    """Placed after sessions and messages, so it can explain why nothing changed."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        _, ro = current()
        path = request.path
        request.readonly = ro
        if ro and request.method == "POST" and not path.startswith(READONLY_ALLOWED):
            messages.error(request, "DiagTrack is read-only while it moves to a new server. Nothing was changed.")
            return redirect(request.META.get("HTTP_REFERER") or "/")
        return self.get_response(request)


class IdleTimeoutMiddleware:
    """Signs a person out after IDLE_TIMEOUT_MINUTES without using DiagTrack.

    A page left open on a shared or unlocked computer would otherwise stay signed in for the whole session.
    The live-update refreshes that an open page makes by itself do not count as use, so they cannot keep it alive."""
    BACKGROUND = ("/api/live/", "/healthz")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        minutes = settings.IDLE_TIMEOUT_MINUTES
        if minutes and request.user.is_authenticated:
            now = time.time()
            last = request.session.get("last_active")
            if last is not None and now - last > minutes * 60:
                logout(request)
                if request.path.startswith("/api/") or request.headers.get("X-Requested-With") == "fetch":
                    return HttpResponse(status=401)
                target = reverse("login") + "?idle=1"
                if request.method == "GET" and request.path != reverse("login"):
                    target += "&next=" + quote(request.get_full_path())
                return redirect(target)
            if not request.path.startswith(self.BACKGROUND) and (last is None or now - last > 30):
                request.session["last_active"] = now
        return self.get_response(request)
