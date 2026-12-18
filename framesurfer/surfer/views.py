from datetime import timedelta

from django.http import FileResponse, Http404, HttpRequest, HttpResponse
from django.utils import timezone
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from .museums import COLLECTIONS
from .forms import RotationForm, TVForm, configuration
from .rotation import pause, pending
from .operations import worker_alive
from .models import FrameTV, Provider, PhotoModel, Rotation, Transfer

staff = staff_member_required(login_url="/login/")


@staff
@require_safe
def api_service_list(request):
    return render(request, "surfer/api_service_list.html", {"api_services": Provider.objects.all(), "collections": COLLECTIONS.values()})


@staff
@require_http_methods(["GET", "POST"])
def add_tv(request: HttpRequest, pk: int | None = None) -> HttpResponse:
    """Save validated TV settings and reset automation when the address changes."""
    tv = get_object_or_404(FrameTV, pk=pk) if pk else None
    form = TVForm(request.POST if request.method == "POST" else None, instance=tv)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            if tv and pending(tv):
                messages.error(request, "Resolve the current transfer before editing.")
            else:
                if tv and "ip_address" in form.changed_data:
                    pause(tv.pk, "Address changed. Review rotation settings.")
                    Rotation.objects.filter(tv=tv).update(prune=False, count=None)
                form.save()
        return redirect("tv_list")
    return render(request, "surfer/add_tv.html", {"form": form, "editing": bool(tv)})


@staff
@require_safe
def tv_list(request: HttpRequest) -> HttpResponse:
    """Display each TV with its latest job and automation state."""
    tvs = list(FrameTV.objects.select_related("rotation", "api_service"))
    for tv in tvs:
        tv.collection_labels = [label for key, (label, _) in COLLECTIONS.items() if key in tv.collections]
        tv.job = pending(tv) or tv.jobs.last()
        tv.valid = configuration(tv).is_valid()
        tv.last_success = tv.jobs.filter(stage__in=["confirmed", "selected"]).order_by(
            "-updated").values_list("updated", flat=True).first()
    return render(request, "surfer/tv_list.html",
                  {"tvs": tvs, "worker_alive": worker_alive(), "pending": any(tv.job and tv.job.active for tv in tvs)})


@staff
@require_POST
def send(request, pk):
    try:
        with transaction.atomic():
            tv = get_object_or_404(FrameTV, pk=pk)
            if pending(tv):
                messages.error(request, "Resolve the current transfer first.")
            elif not configuration(tv).is_valid():
                messages.error(request, "Review TV settings before sending.")
            else:
                Transfer.objects.create(tv=tv)
    except IntegrityError:
        messages.error(request, "A transfer is already active.")
    return redirect("tv_list")


@staff
@require_POST
@transaction.atomic
def resolve(request: HttpRequest, pk: int) -> HttpResponse:
    """Resume a known selection or acknowledge an uncertain outcome."""
    job = get_object_or_404(Transfer, pk=pk)
    if pending(job.tv) != job:
        raise Http404
    query = Transfer.objects.filter(pk=pk, active=False, stage=job.stage)
    if request.POST.get("action") == "resume" and job.stage == "unconfirmed" and job.content_id:
        query.update(active=True, stage="queued", error="", attempts=0, scheduled=False)
    elif request.POST.get("action") == "ack" and job.stage in ("review", "unconfirmed"):
        query.update(stage="reviewed", error="User reviewed the TV library.")
    return redirect("tv_list")


@staff
@require_safe
def downloaded_photos(request: HttpRequest) -> HttpResponse:
    """List actual TV previews separately from unverified downloads."""
    tvs = list(FrameTV.objects.all())
    for tv in tvs:
        outstanding = pending(tv)
        tv.busy = bool(outstanding and outstanding.active)
        tv.review = bool(outstanding and not outstanding.active)
        tv.collection_labels = [label for key, (label, _) in COLLECTIONS.items() if key in tv.collections]
        tv.job = outstanding if tv.busy else tv.jobs.last()
    photos = PhotoModel.objects.select_related("transfer", "tv").defer("preview").order_by(
        "-current", "-present", "-downloaded_at")
    return render(request, "surfer/downloaded_photos.html", {
        "photos": photos, "tvs": tvs, "pending": any(tv.job and tv.job.active for tv in tvs)
    })


@staff
@require_safe
def image(request: HttpRequest, pk: int) -> HttpResponse:
    """Serve staff-only catalog previews and original local downloads."""
    photo = get_object_or_404(PhotoModel, pk=pk)
    if photo.preview:
        response = HttpResponse(photo.preview, content_type="image/jpeg")
        response["Cache-Control"] = "private, no-store"
        return response
    if not photo.image:
        raise Http404
    try:
        response = FileResponse(photo.image.open("rb"), content_type="image/jpeg")
    except FileNotFoundError:
        raise Http404 from None
    response["Cache-Control"] = "private, no-store"
    return response


@staff
@require_http_methods(["GET", "POST"])
def schedule(request: HttpRequest, pk: int) -> HttpResponse:
    """Manage opt-in rotation without changing the current TV selection."""
    tv = get_object_or_404(FrameTV, pk=pk)
    if request.method == "POST" and request.POST.get("action") == "pause":
        pause(tv.pk)
        return redirect("tv_list")
    rotation = getattr(tv, "rotation", None) or Rotation(tv=tv)
    form = RotationForm(request.POST if request.method == "POST" else None, instance=rotation)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            tv.refresh_from_db()
            if pending(tv):
                form.add_error(None, "Finish or review the pending transfer first.")
            elif rotation.enabled and not configuration(tv).is_valid():
                form.add_error(None, "Review TV settings before enabling rotation.")
            else:
                rotation.next_run = (timezone.now() + timedelta(minutes=rotation.minutes)
                                     if rotation.enabled else None)
                rotation.warning = ""
                rotation.save()
                return redirect("tv_list")
    return render(request, "surfer/schedule.html", {"form": form, "tv": tv})


@staff
@require_POST
def catalog_action(request: HttpRequest, pk: int) -> HttpResponse:
    """Remove local downloads directly or queue a TV-scoped operation."""
    with transaction.atomic():
        tv = get_object_or_404(FrameTV, pk=pk)
        action = request.POST.get("action")
        if action == "delete_local":
            photo = get_object_or_404(tv.photos, pk=request.POST.get("photo"),
                                      present=False, current=False, remote_id="")
            if not photo.image or request.POST.get("confirm") != "yes":
                raise Http404
            related = tv.jobs.filter(Q(photo=photo) | Q(target=photo))
            if related.filter(Q(active=True) | Q(stage__in=["review", "unconfirmed"])).exists():
                messages.error(request, "Finish or resolve the transfer for this photo before deleting it.")
                return redirect("downloaded_photos")
            storage, name = photo.image.storage, photo.image.name
            photo.delete()
            if not PhotoModel.objects.filter(image=name).exists():
                transaction.on_commit(lambda: storage.delete(name))
            messages.success(request, "Local download deleted.")
            return redirect("downloaded_photos")
        outstanding = pending(tv)
        if outstanding and outstanding.active:
            messages.error(request, "A transfer is already running for this TV.")
            return redirect("downloaded_photos")
        if not configuration(tv).is_valid():
            messages.error(request, "Review the TV settings first.")
            return redirect("downloaded_photos")
        photo = None
        if action != "import":
            photo = get_object_or_404(tv.photos, pk=request.POST.get("photo"))
            if action == "delete":
                unresolved = tv.jobs.filter(stage__in=["review", "unconfirmed"])
                if unresolved.filter(Q(photo=photo) | Q(target=photo) | Q(content_id=photo.remote_id)).exists():
                    messages.error(request, "Resolve the upload for this photo before deleting it.")
                    return redirect("downloaded_photos")
                if not photo.present or request.POST.get("confirm") != "yes":
                    raise Http404
            elif action == "select":
                if not photo.present and photo.image:
                    if outstanding:
                        if (outstanding.stage == "unconfirmed" and outstanding.content_id
                                and photo.pk in (outstanding.photo_id, outstanding.target_id)):
                            outstanding.active = True
                            outstanding.stage = "queued"
                            outstanding.attempts = 0
                            outstanding.scheduled = False
                            outstanding.error = ""
                            outstanding.save()
                            messages.info(request, "Rechecking the existing upload without sending another copy.")
                        else:
                            messages.error(request, "Resolve the pending upload on the TV page first.")
                        return redirect("downloaded_photos")
                    action = "resend"
                elif not photo.present:
                    raise Http404
            else:
                raise Http404
        Transfer.objects.create(tv=tv, action=action, target=photo)
    return redirect("downloaded_photos")
