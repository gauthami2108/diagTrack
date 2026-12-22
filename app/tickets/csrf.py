"""What happens when Django's CSRF check refuses a form.

The usual causes are harmless: the Sign in button pressed twice (the first press signs you in and changes the
security token, so the second press carries an old one), a page left open in another tab or window, or a page
kept by the browser from before the last sign-in. Showing a bare "Forbidden" page for these is confusing, so:

- sign-in form while already signed in: carry on to Home (or where the person was going)
- sign-in form while not signed in: back to the sign-in page with a short note
- any other form: a plain page saying the page expired and nothing was saved
The reason Django gives is written to the log so a repeating problem can be traced."""
import logging

from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

log = logging.getLogger("diagtrack.csrf")


def csrf_failure(request, reason=""):
    log.warning("CSRF check failed (%s): %s %s, signed in: %s", reason or "no reason given", request.method,
                request.path, request.user.is_authenticated)
    login_url = reverse("login")
    if request.path == login_url:
        if request.user.is_authenticated:
            target = request.POST.get("next", "")
            if not url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()},
                                                   require_https=request.is_secure()):
                target = reverse("home")
            return redirect(target or reverse("home"))
        return redirect(f"{login_url}?expired=1")
    return render(request, "csrf_failed.html", {"signed_in": request.user.is_authenticated}, status=403)
